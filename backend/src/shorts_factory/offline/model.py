"""Offline job persistence (Phase 10, schema v8).

One row per offline AI job. Follows the external_job pattern from ADR-021:
fingerprint UNIQUE, sanitized request/result JSON, validated state machine.
No credentials ever touch these rows.

State machine::

    created → exported → (processing → result_ready → imported)
                            ↘ failed

User manually moves packages between computers. The application records
exported (Computer A) and imported (Computer A) independently. Computer B
reports processing/result_ready independently.

CRUD on Computer A via the API; processing is done by the standalone
ssf-ai-worker CLI on Computer B (separate process, separate DB).
"""

from __future__ import annotations

import datetime
import json
import uuid
from typing import Any, Literal

from ..db.database import Database

OfflineJobStatus = Literal[
    "created", "exported", "processing", "result_ready", "imported", "failed"
]

OFFLINE_JOB_TRANSITIONS: dict[str, frozenset[str]] = {
    "created": frozenset({"exported", "failed"}),
    "exported": frozenset({"processing", "failed"}),
    "processing": frozenset({"result_ready", "failed"}),
    "result_ready": frozenset({"imported", "failed"}),
    "imported": frozenset(),
    "failed": frozenset(),
}

TERMINAL_OFFLINE_STATUSES: frozenset[str] = frozenset({"imported", "failed"})


def validate_offline_transition(current: str, nxt: str) -> None:
    if nxt not in OFFLINE_JOB_TRANSITIONS.get(current, frozenset()):
        raise ValueError(
            f"illegal offline job transition: {current!r} → {nxt!r}")


def _utcnow_iso() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_id() -> str:
    return uuid.uuid4().hex


class OfflineJobRepository:
    """Persistence + state machine for ``offline_job`` rows (schema v8)."""

    def __init__(self, db: Database) -> None:
        self._db = db

    # ------------------------------------------------------------------
    # Create
    # ------------------------------------------------------------------
    def create(
        self,
        *,
        project_id: str,
        run_id: str,
        source_sha256: str,
        job_type: str,            # "evaluate" | "narrate"
        prompt_id: str,
        prompt_version: int,
        provider: str,
        model: str,
        candidate_ids: list[str],
        request_summary: dict[str, Any],
    ) -> dict[str, Any]:
        job_id = _new_id()
        now = _utcnow_iso()
        fingerprint = _build_fingerprint(
            project_id=project_id,
            run_id=run_id,
            source_sha256=source_sha256,
            job_type=job_type,
            prompt_id=prompt_id,
            prompt_version=prompt_version,
        )
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO offline_job (id, project_id, run_id, source_sha256,"
                " job_type, prompt_id, prompt_version, provider, model,"
                " candidate_ids_json, status, request_summary_json,"
                " result_json, fingerprint, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'created', '{}', '{}',"
                " '{}', ?, ?)",
                (job_id, project_id, run_id, source_sha256,
                 job_type, prompt_id, prompt_version, provider, model,
                 json.dumps(candidate_ids, sort_keys=True),
                 json.dumps(request_summary, sort_keys=True),
                 json.dumps({"fingerprint": fingerprint}),
                 fingerprint, now, now),
            )
        row = self.get(job_id)
        assert row is not None
        return row

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------
    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM offline_job WHERE id = ?", (job_id,)
            ).fetchone()
        if row is None:
            return None
        return _row_to_dict(row)

    def get_by_fingerprint(self, fingerprint: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT id FROM offline_job WHERE fingerprint = ?",
                (fingerprint,),
            ).fetchone()
        return self.get(row["id"]) if row else None

    def list_for_project(self, project_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM offline_job WHERE project_id = ?"
                " ORDER BY created_at DESC",
                (project_id,),
            ).fetchall()
        return [j for r in rows if (j := self.get(r["id"])) is not None]

    def list_for_run(self, run_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM offline_job WHERE run_id = ?"
                " ORDER BY created_at DESC",
                (run_id,),
            ).fetchall()
        return [j for r in rows if (j := self.get(r["id"])) is not None]

    # ------------------------------------------------------------------
    # State transitions
    # ------------------------------------------------------------------
    def set_status(
        self,
        job_id: str,
        status: str,
        *,
        package_path: str | None = None,
        package_sha256: str | None = None,
        result_package_path: str | None = None,
        result_package_sha256: str | None = None,
        failure_reason: str | None = None,
        error_kind: str | None = None,
    ) -> dict[str, Any]:
        current = self.get(job_id)
        if current is None:
            raise KeyError(f"offline_job {job_id} not found")
        validate_offline_transition(current["status"], status)
        now = _utcnow_iso()
        sets = ["status = ?", "updated_at = ?"]
        args: list[Any] = [status, now]

        if package_path is not None:
            sets.append("package_path = ?")
            args.append(package_path)
        if package_sha256 is not None:
            sets.append("package_sha256 = ?")
            args.append(package_sha256)
        if result_package_path is not None:
            sets.append("result_package_path = ?")
            args.append(result_package_path)
        if result_package_sha256 is not None:
            sets.append("result_package_sha256 = ?")
            args.append(result_package_sha256)
        if failure_reason is not None:
            sets.append("failure_reason = ?")
            args.append(failure_reason)
        if error_kind is not None:
            sets.append("error_kind = ?")
            args.append(error_kind)

        args.append(job_id)
        with self._db.connect() as conn:
            conn.execute(
                f"UPDATE offline_job SET {', '.join(sets)} WHERE id = ?",
                tuple(args),
            )
        updated = self.get(job_id)
        assert updated is not None
        return updated

    # ------------------------------------------------------------------
    # Result write (Computer A import)
    # ------------------------------------------------------------------
    def set_result(
        self,
        job_id: str,
        *,
        result: dict[str, Any],
        provenance: dict[str, Any],
    ) -> dict[str, Any]:
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE offline_job SET result_json = ?,"
                " provenance_json = ?, updated_at = ?"
                " WHERE id = ?",
                (json.dumps(result, sort_keys=True),
                 json.dumps(provenance, sort_keys=True),
                 _utcnow_iso(), job_id),
            )
        updated = self.get(job_id)
        assert updated is not None
        return updated

    # ------------------------------------------------------------------
    # Idempotent import guard
    # ------------------------------------------------------------------
    def get_imported(self, result_fingerprint: str) -> dict[str, Any] | None:
        """Check if a result with this fingerprint was already imported."""
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT id FROM offline_job WHERE provenance_json LIKE ?"
                " AND status = 'imported' LIMIT 1",
                (f"%{result_fingerprint[:16]}%",),
            ).fetchone()
        return self.get(row["id"]) if row else None


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "run_id": row["run_id"],
        "source_sha256": row["source_sha256"],
        "job_type": row["job_type"],
        "prompt_id": row["prompt_id"],
        "prompt_version": row["prompt_version"],
        "provider": row["provider"],
        "model": row["model"],
        "candidate_ids": json.loads(row["candidate_ids_json"]),
        "status": row["status"],
        "request_summary": json.loads(row["request_summary_json"]),
        "result": json.loads(row["result_json"]),
        "provenance": json.loads(row["provenance_json"]),
        "package_path": row["package_path"],
        "package_sha256": row["package_sha256"],
        "result_package_path": row["result_package_path"],
        "result_package_sha256": row["result_package_sha256"],
        "failure_reason": row["failure_reason"],
        "error_kind": row["error_kind"],
        "fingerprint": row["fingerprint"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _build_fingerprint(
    *,
    project_id: str,
    run_id: str,
    source_sha256: str,
    job_type: str,
    prompt_id: str,
    prompt_version: int,
) -> str:
    """Stable fingerprint for deduplication of export requests."""
    from ..media.hashing import stable_fingerprint
    return stable_fingerprint({
        "project_id": project_id,
        "run_id": run_id,
        "source_sha256": source_sha256,
        "job_type": job_type,
        "prompt_id": prompt_id,
        "prompt_version": prompt_version,
    })


def serialize_offline_job(row: dict[str, Any]) -> dict[str, Any]:
    """API-safe view: explicit allow-list, no credentials."""
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "run_id": row["run_id"],
        "source_sha256": row["source_sha256"],
        "job_type": row["job_type"],
        "prompt_id": row["prompt_id"],
        "prompt_version": row["prompt_version"],
        "provider": row["provider"],
        "model": row["model"],
        "candidate_ids": row.get("candidate_ids", []),
        "status": row["status"],
        "request_summary": row.get("request_summary", {}),
        "result": row.get("result"),
        "provenance": row.get("provenance"),
        "package_path": row.get("package_path"),
        "package_sha256": row.get("package_sha256"),
        "result_package_path": row.get("result_package_path"),
        "result_package_sha256": row.get("result_package_sha256"),
        "failure_reason": row.get("failure_reason"),
        "error_kind": row.get("error_kind"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }
