"""Repositories: typed persistence for projects, source videos, artifacts.

Job persistence lives in :mod:`shorts_factory.jobs.queue` because state
transitions are validated there.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from ..candidates.model import Candidate
from ..models import Artifact, Project, SourceVideo
from .database import Database


def _utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


def _new_id() -> str:
    return uuid.uuid4().hex


def _row_to_project(row: Any) -> Project:
    return Project(
        id=row["id"],
        name=row["name"],
        status=row["status"],
        storage_path=row["storage_path"],
        settings=json.loads(row["settings_json"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


class ProjectRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create(
        self, name: str, storage_path: str, settings: dict[str, Any] | None = None
    ) -> Project:
        if not name or not name.strip():
            raise ValueError("project name must not be empty")
        name = name.strip()
        if len(name) > 200:
            raise ValueError("project name must be at most 200 characters")
        project_id = _new_id()
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO projects (id, name, status, storage_path, settings_json,"
                " created_at, updated_at) VALUES (?, ?, 'active', ?, ?, ?, ?)",
                (project_id, name, storage_path, json.dumps(settings or {}), now, now),
            )
        return Project(
            id=project_id,
            name=name,
            storage_path=storage_path,
            settings=settings or {},
            created_at=datetime.fromisoformat(now),
            updated_at=datetime.fromisoformat(now),
        )

    def get(self, project_id: str) -> Project | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
        return _row_to_project(row) if row else None

    def list(self) -> list[Project]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM projects ORDER BY created_at DESC"
            ).fetchall()
        return [_row_to_project(r) for r in rows]


def _row_to_source(row: Any) -> SourceVideo:
    keys = row.keys()
    return SourceVideo(
        id=row["id"],
        project_id=row["project_id"],
        filename=row["filename"],
        storage_path=row["storage_path"],
        sha256=row["sha256"],
        duration_s=row["duration_s"],
        size_bytes=row["size_bytes"] if "size_bytes" in keys else None,
        media_info=json.loads(row["media_info_json"]),
        status=row["status"],
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


class SourceVideoRepository:
    """Persistence for registered source videos (registration only in Phase 1;
    hashing/validation arrive with Phase 2)."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def register(
        self,
        project_id: str,
        filename: str,
        storage_path: str,
        media_info: dict[str, Any] | None = None,
    ) -> SourceVideo:
        if not filename.strip():
            raise ValueError("filename must not be empty")
        source_id = _new_id()
        now = _utcnow_iso()
        with self._db.connect() as conn:
            project = conn.execute(
                "SELECT id FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if project is None:
                raise ValueError(f"unknown project_id: {project_id}")
            conn.execute(
                "INSERT INTO source_videos (id, project_id, filename, storage_path,"
                " media_info_json, status, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, 'registered', ?, ?)",
                (source_id, project_id, filename.strip(), storage_path,
                 json.dumps(media_info or {}), now, now),
            )
        return SourceVideo(
            id=source_id,
            project_id=project_id,
            filename=filename.strip(),
            storage_path=storage_path,
            media_info=media_info or {},
            created_at=datetime.fromisoformat(now),
            updated_at=datetime.fromisoformat(now),
        )

    def list_for_project(self, project_id: str) -> list[SourceVideo]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM source_videos WHERE project_id = ? ORDER BY created_at",
                (project_id,),
            ).fetchall()
        return [_row_to_source(r) for r in rows]

    def get(self, source_id: str) -> SourceVideo | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM source_videos WHERE id = ?", (source_id,)
            ).fetchone()
        return _row_to_source(row) if row else None

    def find_by_sha256(self, sha256: str) -> SourceVideo | None:
        """Content-identity lookup (duplicate detection). Failed sources do
        not count as duplicates of a future good import."""
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM source_videos WHERE sha256 = ? AND status != 'failed'"
                " ORDER BY created_at LIMIT 1",
                (sha256,),
            ).fetchone()
        return _row_to_source(row) if row else None

    def finalize_import(
        self, source_id: str, *, sha256: str, size_bytes: int, storage_path: str
    ) -> SourceVideo:
        now = _utcnow_iso()
        with self._db.connect() as conn:
            cur = conn.execute(
                "UPDATE source_videos SET sha256=?, size_bytes=?, storage_path=?,"
                " updated_at=? WHERE id=?",
                (sha256, size_bytes, storage_path, now, source_id),
            )
            if cur.rowcount != 1:
                raise ValueError(f"unknown source_id: {source_id}")
        src = self.get(source_id)
        assert src is not None
        return src

    def delete(self, source_id: str) -> None:
        """Remove a source row (used to roll back a failed import)."""
        with self._db.connect() as conn:
            conn.execute("DELETE FROM source_videos WHERE id = ?", (source_id,))

    def update_media_info(
        self,
        source_id: str,
        *,
        media_info: dict[str, Any],
        duration_s: float | None,
        size_bytes: int | None,
    ) -> SourceVideo:
        now = _utcnow_iso()
        with self._db.connect() as conn:
            cur = conn.execute(
                "UPDATE source_videos SET media_info_json=?, duration_s=?,"
                " size_bytes=COALESCE(?, size_bytes), updated_at=? WHERE id=?",
                (json.dumps(media_info), duration_s, size_bytes, now, source_id),
            )
            if cur.rowcount != 1:
                raise ValueError(f"unknown source_id: {source_id}")
        src = self.get(source_id)
        assert src is not None
        return src

    #: Explicit validated source status transitions.
    _SOURCE_STATUS_TRANSITIONS: dict[str, set[str]] = {
        "registered": {"validated", "failed"},
        "validated": {"validated"},  # re-validation allowed
        "failed": {"validated", "failed"},  # revalidation after fix
    }

    def set_status(self, source_id: str, status: str) -> SourceVideo:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT status FROM source_videos WHERE id = ?", (source_id,)
            ).fetchone()
            if row is None:
                raise ValueError(f"unknown source_id: {source_id}")
            current = str(row["status"])
            allowed = self._SOURCE_STATUS_TRANSITIONS.get(current, set())
            if status not in allowed:
                raise ValueError(
                    f"source status transition not allowed: {current} -> {status}"
                )
            conn.execute(
                "UPDATE source_videos SET status=?, updated_at=? WHERE id=?",
                (status, _utcnow_iso(), source_id),
            )
        src = self.get(source_id)
        assert src is not None
        return src


def _row_to_artifact(row: Any) -> Artifact:
    keys = row.keys()
    return Artifact(
        id=row["id"],
        project_id=row["project_id"],
        job_id=row["job_id"],
        source_id=row["source_id"] if "source_id" in keys else None,
        kind=row["kind"],
        storage_path=row["storage_path"],
        checksum_sha256=row["checksum_sha256"],
        size_bytes=row["size_bytes"],
        meta=json.loads(row["meta_json"]) if "meta_json" in keys else {},
        created_at=datetime.fromisoformat(row["created_at"]),
    )


class ArtifactRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def record(
        self,
        kind: str,
        storage_path: str,
        project_id: str | None = None,
        job_id: str | None = None,
        checksum_sha256: str | None = None,
        size_bytes: int | None = None,
        source_id: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> Artifact:
        if not kind.strip():
            raise ValueError("artifact kind must not be empty")
        artifact_id = _new_id()
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO artifacts (id, project_id, job_id, source_id, kind,"
                " storage_path, checksum_sha256, size_bytes, meta_json, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (artifact_id, project_id, job_id, source_id, kind.strip(),
                 storage_path, checksum_sha256, size_bytes,
                 json.dumps(meta or {}), now),
            )
        return Artifact(
            id=artifact_id,
            project_id=project_id,
            job_id=job_id,
            source_id=source_id,
            kind=kind.strip(),
            storage_path=storage_path,
            checksum_sha256=checksum_sha256,
            size_bytes=size_bytes,
            meta=meta or {},
            created_at=datetime.fromisoformat(now),
        )

    def latest_for_source(self, source_id: str, kind: str) -> Artifact | None:
        """Most recent artifact of a kind for one source (reuse checks walk
        newest-first and fall back to recomputation on any mismatch)."""
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM artifacts WHERE source_id = ? AND kind = ?"
                " ORDER BY created_at DESC, id LIMIT 1",
                (source_id, kind),
            ).fetchone()
        return _row_to_artifact(row) if row else None

    def list_for_source(
        self, source_id: str, kind: str | None = None
    ) -> list[Artifact]:
        sql = "SELECT * FROM artifacts WHERE source_id=?"
        params: list[Any] = [source_id]
        if kind is not None:
            sql += " AND kind=?"
            params.append(kind)
        sql += " ORDER BY created_at"
        with self._db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_row_to_artifact(r) for r in rows]

    def list_for_job(self, job_id: str) -> list[Artifact]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM artifacts WHERE job_id = ? ORDER BY created_at", (job_id,)
            ).fetchall()
        return [_row_to_artifact(r) for r in rows]


# ---------------------------------------------------------------------------
# Phase 3: candidate engine persistence
# ---------------------------------------------------------------------------

def _row_to_candidate(row: Any) -> Candidate:
    return Candidate(
        candidate_id=row["id"],
        run_id=row["run_id"],
        project_id=row["project_id"],
        source_id=row["source_id"],
        source_sha256=row["source_sha256"],
        start_s=row["start_s"],
        end_s=row["end_s"],
        duration_s=row["duration_s"],
        transcript_segment_ids=json.loads(row["transcript_segment_ids_json"]),
        scene_ids=json.loads(row["scene_ids_json"]),
        text=row["text"],
        generation_method=row["generation_method"],
        generation_config=json.loads(row["generation_config_json"]),
        source_analysis_version=json.loads(row["source_analysis_version_json"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        status=row["status"],
        signals=(
            json.loads(row["signals_json"]) if row["signals_json"] else None),
        ai_evaluation=(
            json.loads(row["ai_evaluation_json"])
            if row["ai_evaluation_json"] else None),
        final_score=row["final_score"],
        score_breakdown=(
            json.loads(row["score_breakdown_json"])
            if row["score_breakdown_json"] else None),
        rank=row["rank"],
        rejection_reason=row["rejection_reason"],
    )


def _candidate_to_row_fields(c: Candidate) -> tuple[Any, ...]:
    return (
        c.candidate_id, c.run_id, c.project_id, c.source_id, c.source_sha256,
        c.start_s, c.end_s, c.duration_s,
        json.dumps(c.transcript_segment_ids),
        json.dumps(c.scene_ids),
        c.text,
        c.generation_method,
        json.dumps(c.generation_config),
        json.dumps(c.source_analysis_version),
        c.status,
        json.dumps(c.signals.model_dump()) if c.signals else None,
        json.dumps(c.ai_evaluation) if c.ai_evaluation else None,
        c.final_score,
        json.dumps(c.score_breakdown) if c.score_breakdown else None,
        c.rank,
        c.rejection_reason,
        c.created_at.isoformat(),
    )


_CANDIDATE_UPDATABLE = (
    "status", "signals_json", "ai_evaluation_json", "final_score",
    "score_breakdown_json", "rank", "rejection_reason", "text",
)


class CandidateRunRepository:
    """Runs tie one requirements spec + one source together."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def create(
        self,
        *,
        project_id: str,
        source_id: str,
        source_sha256: str,
        requirements: dict[str, Any],
        requirements_fingerprint: str,
    ) -> dict[str, Any]:
        run_id = _new_id()
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO candidate_runs (id, project_id, source_id,"
                " source_sha256, requirements_json, requirements_fingerprint,"
                " status, counts_json, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, 'pending', '{}', ?, ?)",
                (run_id, project_id, source_id, source_sha256,
                 json.dumps(requirements), requirements_fingerprint,
                 now, now),
            )
        run = self.get(run_id)
        assert run is not None
        return run

    def get(self, run_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM candidate_runs WHERE id = ?", (run_id,)
            ).fetchone()
        if row is None:
            return None
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "source_id": row["source_id"],
            "source_sha256": row["source_sha256"],
            "requirements": json.loads(row["requirements_json"]),
            "requirements_fingerprint": row["requirements_fingerprint"],
            "status": row["status"],
            "counts": json.loads(row["counts_json"]),
            "error": row["error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_for_source(self, source_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM candidate_runs WHERE source_id = ?"
                " ORDER BY created_at DESC",
                (source_id,),
            ).fetchall()
        return [
            {
                "id": r["id"], "project_id": r["project_id"],
                "source_id": r["source_id"],
                "source_sha256": r["source_sha256"],
                "requirements": json.loads(r["requirements_json"]),
                "requirements_fingerprint": r["requirements_fingerprint"],
                "status": r["status"], "counts": json.loads(r["counts_json"]),
                "error": r["error"], "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def set_status(
        self, run_id: str, status: str, error: str | None = None
    ) -> None:
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE candidate_runs SET status = ?, error = ?,"
                " updated_at = ? WHERE id = ?",
                (status, error, _utcnow_iso(), run_id),
            )

    def set_counts(self, run_id: str, counts: dict[str, Any]) -> None:
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE candidate_runs SET counts_json = ?, updated_at = ?"
                " WHERE id = ?",
                (json.dumps(counts), _utcnow_iso(), run_id),
            )


class CandidateRepository:
    """Typed persistence for candidates. The model validates on read AND
    write — a row that cannot round-trip through Candidate is a bug caught
    at the repository boundary."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def insert_many(self, candidates: list[Candidate]) -> int:
        if not candidates:
            return 0
        placeholders = ", ".join("?" * 22)
        with self._db.connect() as conn:
            conn.executemany(
                "INSERT INTO candidates (id, run_id, project_id, source_id,"
                " source_sha256, start_s, end_s, duration_s,"
                " transcript_segment_ids_json, scene_ids_json, text,"
                " generation_method, generation_config_json,"
                " source_analysis_version_json, status, signals_json,"
                " ai_evaluation_json, final_score, score_breakdown_json,"
                " rank, rejection_reason, created_at)"
                f" VALUES ({placeholders})",
                [_candidate_to_row_fields(c) for c in candidates],
            )
        return len(candidates)

    def get(self, candidate_id: str) -> Candidate | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM candidates WHERE id = ?", (candidate_id,)
            ).fetchone()
        return _row_to_candidate(row) if row else None

    def list_for_run(
        self, run_id: str, statuses: tuple[str, ...] | None = None
    ) -> list[Candidate]:
        query = "SELECT * FROM candidates WHERE run_id = ?"
        params: list[Any] = [run_id]
        if statuses:
            query += " AND status IN (" + ", ".join("?" * len(statuses)) + ")"
            params.extend(statuses)
        query += " ORDER BY start_s, id"
        with self._db.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [_row_to_candidate(r) for r in rows]

    def update(self, c: Candidate) -> None:
        sets = ["status = ?"]
        params: list[Any] = [c.status]
        if "signals_json" in _CANDIDATE_UPDATABLE:
            sets.append("signals_json = ?")
            params.append(
                json.dumps(c.signals.model_dump()) if c.signals else None)
        sets.append("ai_evaluation_json = ?")
        params.append(json.dumps(c.ai_evaluation) if c.ai_evaluation else None)
        sets.append("final_score = ?")
        params.append(c.final_score)
        sets.append("score_breakdown_json = ?")
        params.append(
            json.dumps(c.score_breakdown) if c.score_breakdown else None)
        sets.append("rank = ?")
        params.append(c.rank)
        sets.append("rejection_reason = ?")
        params.append(c.rejection_reason)
        params.append(c.candidate_id)
        with self._db.connect() as conn:
            conn.execute(
                f"UPDATE candidates SET {', '.join(sets)} WHERE id = ?",
                params,
            )
        # Round-trip validation: reading back must reconstruct a valid model.
        assert self.get(c.candidate_id) is not None

    def delete_for_run(self, run_id: str) -> int:
        with self._db.connect() as conn:
            cur = conn.execute(
                "DELETE FROM candidates WHERE run_id = ?", (run_id,))
        return cur.rowcount


class AiJobRepository:
    """Provenance for every AI evaluation call (success or failure)."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def record(
        self,
        *,
        run_id: str,
        provider: str,
        model: str,
        prompt_id: str,
        prompt_version: int,
        candidate_ids: list[str],
        status: str,
        attempts: int,
        prompt_chars: int | None = None,
        error: str | None = None,
    ) -> int:
        now = _utcnow_iso()
        with self._db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO ai_jobs (run_id, provider, model, prompt_id,"
                " prompt_version, candidate_ids_json, status, attempts,"
                " prompt_chars, error, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, provider, model, prompt_id, prompt_version,
                 json.dumps(candidate_ids), status, attempts, prompt_chars,
                 error, now),
            )
        return int(cur.lastrowid or 0)

    def list_for_run(self, run_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ai_jobs WHERE run_id = ? ORDER BY id",
                (run_id,),
            ).fetchall()
        return [
            {
                "id": r["id"], "run_id": r["run_id"],
                "provider": r["provider"], "model": r["model"],
                "prompt_id": r["prompt_id"],
                "prompt_version": r["prompt_version"],
                "candidate_ids": json.loads(r["candidate_ids_json"]),
                "status": r["status"], "attempts": r["attempts"],
                "prompt_chars": r["prompt_chars"], "error": r["error"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]


#: Allowed shorts status transitions (Phase 4). Every stage advances one
#: step; failure/cancellation may occur from any in-flight status.
SHORT_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"narrating", "failed", "cancelled"},
    "narrating": {"timing", "failed", "cancelled"},
    "timing": {"tts", "failed", "cancelled"},
    "tts": {"composing", "failed", "cancelled"},
    "composing": {"rendering", "failed", "cancelled"},
    "rendering": {"validating", "failed", "cancelled"},
    "validating": {"completed", "failed", "cancelled"},
    "completed": set(),
    "failed": {"pending"},  # explicit retry re-enters the pipeline
    "cancelled": {"pending"},
}


class ShortRepository:
    """One row per requested short (Phase 4 render pipeline root)."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def create(
        self,
        *,
        project_id: str,
        source_id: str,
        candidate_id: str,
        run_id: str,
        requirements: dict[str, Any],
    ) -> dict[str, Any]:
        short_id = _new_id()
        now = _utcnow_iso()
        # Every short is version 1 of its own lineage until a versioned
        # edit/regenerate creates a successor row (see create_version).
        seed_meta: dict[str, Any] = {
            "version": {
                "version_number": 1,
                "parent_short_id": None,
                "lineage": [],
            }
        }
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO shorts (id, project_id, source_id, candidate_id,"
                " run_id, status, requirements_json, meta_json,"
                " created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)",
                (short_id, project_id, source_id, candidate_id, run_id,
                 json.dumps(requirements), json.dumps(seed_meta), now, now),
            )
        short = self.get(short_id)
        assert short is not None
        return short

    def get(self, short_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM shorts WHERE id = ?", (short_id,)
            ).fetchone()
        if row is None:
            return None
        return {
            "id": row["id"],
            "project_id": row["project_id"],
            "source_id": row["source_id"],
            "candidate_id": row["candidate_id"],
            "run_id": row["run_id"],
            "status": row["status"],
            "error": row["error"],
            "requirements": json.loads(row["requirements_json"]),
            "narration": (
                json.loads(row["narration_json"])
                if row["narration_json"] else None),
            "narration_fingerprint": row["narration_fingerprint"],
            "tts_fingerprint": row["tts_fingerprint"],
            "audio_fingerprint": row["audio_fingerprint"],
            "render_fingerprint": row["render_fingerprint"],
            "output_path": row["output_path"],
            "meta": json.loads(row["meta_json"] or "{}"),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_for_project(self, project_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM shorts WHERE project_id = ?"
                " ORDER BY created_at DESC",
                (project_id,),
            ).fetchall()
        return [s for r in rows if (s := self.get(r["id"])) is not None]

    def list_for_candidate(self, candidate_id: str) -> list[dict[str, Any]]:
        """Every short built from one candidate, oldest→newest (the version
        history). Versions share a ``candidate_id``; the newest is active."""
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM shorts WHERE candidate_id = ?"
                " ORDER BY created_at, id",
                (candidate_id,),
            ).fetchall()
        return [s for r in rows if (s := self.get(r["id"])) is not None]

    def create_version(
        self,
        parent: dict[str, Any],
        *,
        requirements: dict[str, Any] | None = None,
        narration: dict[str, Any] | None = None,
        narration_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        """Create the next version of a short as a NEW row.

        A ``completed`` short's stage idempotency keys are already COMPLETED,
        so the only clean way to re-run any stage is a fresh short id (whose
        ``short:{id}:{stage}`` keys are all unused). Versioning therefore
        mirrors the pipeline exactly: same project/source/candidate/run, a new
        id, and lineage recorded in ``meta.version``.

        ``requirements`` overrides the parent's (regenerate injects reviewer
        feedback into ``custom_instruction``). ``narration`` pre-seeds a script
        and starts the row at ``narrating`` so the edit-script path skips the
        narrate stage and begins at ``time`` (downstream-only invalidation).
        """
        parent_version = (parent.get("meta") or {}).get("version") or {}
        lineage = list(parent_version.get("lineage", []))
        lineage.append(parent["id"])
        version_meta = {
            "version": {
                "version_number": int(parent_version.get("version_number", 1)) + 1,
                "parent_short_id": parent["id"],
                "lineage": lineage,
            }
        }
        short_id = _new_id()
        now = _utcnow_iso()
        reqs = requirements if requirements is not None else parent["requirements"]
        status = "narrating" if narration is not None else "pending"
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO shorts (id, project_id, source_id, candidate_id,"
                " run_id, status, requirements_json, narration_json,"
                " narration_fingerprint, meta_json, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (short_id, parent["project_id"], parent["source_id"],
                 parent["candidate_id"], parent["run_id"], status,
                 json.dumps(reqs),
                 json.dumps(narration) if narration is not None else None,
                 narration_fingerprint, json.dumps(version_meta), now, now),
            )
        # created_at must be strictly newer than the parent so the newest-row
        # publishability gate orders versions deterministically.
        short = self.get(short_id)
        assert short is not None
        return short

    def set_status(
        self, short_id: str, status: str, error: str | None = None
    ) -> dict[str, Any]:
        short = self.get(short_id)
        if short is None:
            raise KeyError(f"short {short_id} not found")
        current = short["status"]
        allowed = SHORT_TRANSITIONS.get(current, set())
        if status not in allowed:
            raise ValueError(
                f"invalid short transition {current!r} -> {status!r}")
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE shorts SET status = ?, error = ?, updated_at = ?"
                " WHERE id = ?",
                (status, error, _utcnow_iso(), short_id),
            )
        updated = self.get(short_id)
        assert updated is not None
        return updated

    def set_stage_output(
        self,
        short_id: str,
        *,
        narration: dict[str, Any] | None = None,
        narration_fingerprint: str | None = None,
        tts_fingerprint: str | None = None,
        audio_fingerprint: str | None = None,
        render_fingerprint: str | None = None,
        output_path: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> None:
        """Persist stage products incrementally (each stage adds its own)."""
        sets: list[str] = []
        args: list[Any] = []
        if narration is not None:
            sets.append("narration_json = ?")
            args.append(json.dumps(narration))
        fingerprints = {
            "narration_fingerprint": narration_fingerprint,
            "tts_fingerprint": tts_fingerprint,
            "audio_fingerprint": audio_fingerprint,
            "render_fingerprint": render_fingerprint,
        }
        for field, value in fingerprints.items():
            if value is not None:
                sets.append(f"{field} = ?")
                args.append(value)
        if output_path is not None:
            sets.append("output_path = ?")
            args.append(output_path)
        if meta is not None:
            cur = self.get(short_id)
            merged = {**(cur["meta"] if cur else {}), **meta}
            sets.append("meta_json = ?")
            args.append(json.dumps(merged))
        if not sets:
            return
        sets.append("updated_at = ?")
        args.append(_utcnow_iso())
        args.append(short_id)
        with self._db.connect() as conn:
            conn.execute(
                f"UPDATE shorts SET {', '.join(sets)} WHERE id = ?", args)
