"""``external_job`` persistence (Phase 9 Part A, schema v7).

One row per externally-processed request. The row — not an in-memory
structure — is the durable record of the provider's job id, so a worker
crash resumes by polling the SAME external job (never a duplicate submit;
spec §Failure semantics). ``request_json`` holds a sanitized summary
only: source reference + normalized options, never an API key.
"""

from __future__ import annotations

import datetime
import json
import uuid
from typing import Any, Literal

from ..db.database import Database

ExternalJobStatus = Literal[
    "pending", "submitted", "processing", "importing",
    "completed", "failed", "cancelled"]

#: Allowed (current → next) status edges. Import only happens from
#: processing; nothing leaves a terminal state.
EXTERNAL_JOB_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"submitted", "failed", "cancelled"}),
    "submitted": frozenset({"processing", "failed", "cancelled"}),
    "processing": frozenset({"importing", "failed", "cancelled"}),
    "importing": frozenset({"completed", "failed"}),
    "completed": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
}

TERMINAL_EXTERNAL_STATUSES: frozenset[str] = frozenset(
    {"completed", "failed", "cancelled"})


def validate_external_transition(current: str, nxt: str) -> None:
    if nxt not in EXTERNAL_JOB_TRANSITIONS.get(current, frozenset()):
        raise ValueError(
            f"illegal external-job transition: {current!r} → {nxt!r}")


def _utcnow_iso() -> str:
    return datetime.datetime.now(datetime.UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _new_id() -> str:
    return uuid.uuid4().hex


class ExternalJobRepository:
    """Persistence + state machine for ``external_job`` rows."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def create(
        self,
        *,
        provider: str,
        project_id: str,
        fingerprint: str,
        request_summary: dict[str, Any],
    ) -> dict[str, Any]:
        job_id = _new_id()
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO external_job (id, provider, project_id,"
                " fingerprint, status, request_json, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)",
                (job_id, provider, project_id, fingerprint,
                 json.dumps(request_summary, sort_keys=True), now, now))
        row = self.get(job_id)
        assert row is not None
        return row

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM external_job WHERE id = ?", (job_id,)
            ).fetchone()
        if row is None:
            return None
        return {
            "id": row["id"],
            "provider": row["provider"],
            "project_id": row["project_id"],
            "external_job_id": row["external_job_id"],
            "fingerprint": row["fingerprint"],
            "status": row["status"],
            "request": json.loads(row["request_json"]),
            "result": json.loads(row["result_json"]),
            "imported_source_ids": json.loads(
                row["imported_source_ids_json"]),
            "failure_reason": row["failure_reason"],
            "error_kind": row["error_kind"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "submitted_at": row["submitted_at"],
            "completed_at": row["completed_at"],
        }

    def get_by_fingerprint(
        self, fingerprint: str
    ) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT id FROM external_job WHERE fingerprint = ?",
                (fingerprint,),
            ).fetchone()
        return self.get(row["id"]) if row else None

    def list_for_project(self, project_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM external_job WHERE project_id = ?"
                " ORDER BY created_at, id",
                (project_id,),
            ).fetchall()
        return [j for r in rows if (j := self.get(r["id"])) is not None]

    def set_status(
        self,
        job_id: str,
        status: str,
        *,
        external_job_id: str | None = None,
        failure_reason: str | None = None,
        error_kind: str | None = None,
    ) -> dict[str, Any]:
        current = self.get(job_id)
        if current is None:
            raise KeyError(f"external_job {job_id} not found")
        validate_external_transition(current["status"], status)
        now = _utcnow_iso()
        sets = ["status = ?", "failure_reason = ?", "error_kind = ?",
                "updated_at = ?"]
        args: list[Any] = [status, failure_reason, error_kind, now]
        if external_job_id is not None:
            sets.append("external_job_id = ?")
            args.append(external_job_id)
            if status == "submitted":
                sets.append("submitted_at = ?")
                args.append(now)
        if status in TERMINAL_EXTERNAL_STATUSES:
            sets.append("completed_at = ?")
            args.append(now)
        args.append(job_id)
        with self._db.connect() as conn:
            conn.execute(
                f"UPDATE external_job SET {', '.join(sets)} WHERE id = ?",
                tuple(args))
        updated = self.get(job_id)
        assert updated is not None
        return updated

    def rearm(self, job_id: str) -> dict[str, Any]:
        """USER-initiated retry of a failed external job (the only way out
        of ``failed``). Kept separate from ``set_status`` so the worker's
        state machine stays terminal-on-failure; provenance (row history,
        request summary, provenance) is preserved, and the fingerprint
        uniqueness that would block a fresh row is sidestepped. The stale
        provider job id is cleared — a rearm performs a FRESH submit and
        receives a new provider job."""
        current = self.get(job_id)
        if current is None:
            raise KeyError(f"external_job {job_id} not found")
        if current["status"] != "failed":
            raise ValueError(
                f"only failed external jobs can be rearmed"
                f" (current: {current['status']!r})")
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE external_job SET status = 'pending',"
                " failure_reason = NULL, error_kind = NULL,"
                " external_job_id = NULL, submitted_at = NULL,"
                " updated_at = ? WHERE id = ?",
                (_utcnow_iso(), job_id))
        updated = self.get(job_id)
        assert updated is not None
        return updated

    def set_result(
        self,
        job_id: str,
        *,
        result: dict[str, Any],
        imported_source_ids: list[str],
    ) -> dict[str, Any]:
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE external_job SET result_json = ?,"
                " imported_source_ids_json = ?, updated_at = ?"
                " WHERE id = ?",
                (json.dumps(result, sort_keys=True),
                 json.dumps(sorted(imported_source_ids)),
                 _utcnow_iso(), job_id))
        updated = self.get(job_id)
        assert updated is not None
        return updated


def serialize_external_job(row: dict[str, Any]) -> dict[str, Any]:
    """API-safe view (explicit allow-list). ``request`` is already a
    sanitized summary by construction; nothing credential-shaped exists
    on these rows at all."""
    return {
        "id": row["id"],
        "provider": row["provider"],
        "project_id": row["project_id"],
        "external_job_id": row.get("external_job_id"),
        "status": row["status"],
        "request": row.get("request"),
        "result": row.get("result"),
        "imported_source_ids": row.get("imported_source_ids", []),
        "failure_reason": row.get("failure_reason"),
        "error_kind": row.get("error_kind"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "submitted_at": row.get("submitted_at"),
        "completed_at": row.get("completed_at"),
    }
