"""Repositories: typed persistence for projects, source videos, artifacts.

Job persistence lives in :mod:`shorts_factory.jobs.queue` because state
transitions are validated there.
"""

from __future__ import annotations

import builtins
import json
import uuid
from dataclasses import asdict, dataclass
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
    keys = row.keys() if hasattr(row, "keys") else ()
    user_id = row["user_id"] if "user_id" in keys else None
    return Project(
        id=row["id"],
        user_id=user_id,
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
        self,
        name: str,
        storage_path: str,
        settings: dict[str, Any] | None = None,
        *,
        user_id: str | None = None,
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
                "INSERT INTO projects (id, user_id, name, status, storage_path,"
                " settings_json, created_at, updated_at)"
                " VALUES (?, ?, ?, 'active', ?, ?, ?, ?)",
                (
                    project_id,
                    user_id,
                    name,
                    storage_path,
                    json.dumps(settings or {}),
                    now,
                    now,
                ),
            )
        return Project(
            id=project_id,
            user_id=user_id,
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

    def list(self, *, user_id: str | None = None) -> list[Project]:
        with self._db.connect() as conn:
            if user_id is not None:
                rows = conn.execute(
                    "SELECT * FROM projects WHERE user_id = ?"
                    " ORDER BY updated_at DESC",
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM projects ORDER BY updated_at DESC"
                ).fetchall()
        return [_row_to_project(r) for r in rows]

    def list_sorted(
        self,
        *,
        sort: str = "updated",
        search: str | None = None,
        limit: int = 200,
        user_id: str | None = None,
    ) -> builtins.list[Project]:
        """Sorted and optionally filtered project list.

        sort: ``updated`` (default), ``created``, ``name``
        search: case-insensitive substring match on project name.
        """
        order = {
            "updated": "updated_at DESC",
            "created": "created_at DESC",
            "name": "name COLLATE NOCASE ASC",
        }.get(sort, "updated_at DESC")
        clauses: builtins.list[str] = []
        params_list: builtins.list[Any] = []
        if user_id is not None:
            clauses.append("user_id = ?")
            params_list.append(user_id)
        if search:
            clauses.append("name LIKE ?")
            params_list.append(f"%{search}%")
        where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        sql = f"SELECT * FROM projects {where}ORDER BY {order} LIMIT ?"
        params_list.append(limit)
        with self._db.connect() as conn:
            rows = conn.execute(sql, tuple(params_list)).fetchall()
        return [_row_to_project(r) for r in rows]

    def rename(self, project_id: str, new_name: str) -> Project:
        """Rename a project. Returns the updated project."""
        if not new_name or not new_name.strip():
            raise ValueError("project name must not be empty")
        new_name = new_name.strip()
        if len(new_name) > 200:
            raise ValueError("project name must be at most 200 characters")
        with self._db.connect() as conn:
            cur = conn.execute(
                "UPDATE projects SET name=?, updated_at=? WHERE id=?",
                (new_name, _utcnow_iso(), project_id),
            )
            if cur.rowcount != 1:
                raise ValueError(f"unknown project_id: {project_id}")
        proj = self.get(project_id)
        assert proj is not None
        return proj

    def delete(self, project_id: str) -> None:
        """Delete a project row and clean up associated child records."""
        with self._db.connect() as conn:
            conn.execute(
                "DELETE FROM youtube_schedule WHERE short_id IN"
                " (SELECT id FROM shorts WHERE project_id = ?)",
                (project_id,),
            )
            conn.execute(
                "DELETE FROM youtube_upload WHERE short_id IN"
                " (SELECT id FROM shorts WHERE project_id = ?)",
                (project_id,),
            )
            cur = conn.execute(
                "DELETE FROM projects WHERE id = ?", (project_id,)
            )
            if cur.rowcount != 1:
                raise ValueError(f"unknown project_id: {project_id}")

    def yt_published_count(self, project_id: str) -> int:
        """Count shorts with published YouTube videos in this project."""
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM shorts s"
                " JOIN youtube_upload u ON u.short_id = s.id"
                " WHERE s.project_id = ? AND u.status = 'uploaded'",
                (project_id,),
            ).fetchone()
        return int(row["c"]) if row else 0

    def yt_scheduled_count(self, project_id: str) -> int:
        """Count shorts with active YouTube schedules in this project."""
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM youtube_schedule ys"
                " JOIN shorts s ON s.id = ys.short_id"
                " WHERE s.project_id = ?"
                " AND ys.state IN"
                " ('scheduled','processing','retry_wait','awaiting_publish')",
                (project_id,),
            ).fetchone()
        return int(row["c"]) if row else 0

    def source_count(self, project_id: str) -> int:
        """Number of sources in this project."""
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM source_videos"
                " WHERE project_id = ? AND status != 'failed'",
                (project_id,),
            ).fetchone()
        return int(row["c"]) if row else 0

    def short_counts(self, project_id: str) -> dict[str, int]:
        """Short status counts for a project (for project-card stats)."""
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS c FROM shorts"
                " WHERE project_id = ? GROUP BY status",
                (project_id,),
            ).fetchall()
        counts: dict[str, int] = {}
        for r in rows:
            counts[str(r["status"])] = int(r["c"])
        return counts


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
        subtitle_selection=(
            json.loads(row["subtitle_selection_json"])
            if "subtitle_selection_json" in keys
            and row["subtitle_selection_json"] else {}),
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

    def find_in_project(self, sha256: str, project_id: str) -> SourceVideo | None:
        """Project-scoped duplicate detection: same SHA-256 within one project.

        Returns the existing source if the same content already exists in this
        project. This is the authoritative duplicate gate — cross-project reuse
        of the same physical file is intentional and allowed.
        """
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM source_videos WHERE project_id = ? AND sha256 = ?"
                " AND status != 'failed' ORDER BY created_at LIMIT 1",
                (project_id, sha256),
            ).fetchone()
        return _row_to_source(row) if row else None

    def find_by_sha256(self, sha256: str) -> SourceVideo | None:
        """Global content-identity lookup (used for informational/reporting only).

        For duplicate detection during import, use :meth:`find_in_project`
        instead — it respects project boundaries. This method may return a
        source from a different project when the same file is reused.
        """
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

    def set_subtitle_selection(
        self, source_id: str, selection: dict[str, Any]
    ) -> SourceVideo:
        """Persist the transcript-source choice for a source (see
        ``subtitles.detect.SubtitleSelection``). Reruns reuse it verbatim."""
        with self._db.connect() as conn:
            cur = conn.execute(
                "UPDATE source_videos SET subtitle_selection_json =?,"
                " updated_at=? WHERE id=?",
                (json.dumps(selection), _utcnow_iso(), source_id),
            )
            if cur.rowcount == 0:
                raise ValueError(f"unknown source_id: {source_id}")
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
    # ``directing`` is the Phase AI Director stage: the edit is planned before
    # any words are written. ``pending -> narrating`` stays legal because the
    # edit-script path pre-seeds a narration and starts at ``narrating``.
    "pending": {"directing", "narrating", "failed", "cancelled"},
    "directing": {"narrating", "failed", "cancelled"},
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

    def list_for_source(self, source_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM shorts WHERE source_id = ?"
                " ORDER BY created_at DESC",
                (source_id,),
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

    def delete(self, short_id: str) -> bool:
        """Delete a short row and clean up associated foreign key references."""
        with self._db.connect() as conn:
            conn.execute("DELETE FROM youtube_schedule WHERE short_id = ?", (short_id,))
            conn.execute("DELETE FROM youtube_upload WHERE short_id = ?", (short_id,))
            cursor = conn.execute("DELETE FROM shorts WHERE id = ?", (short_id,))
            return cursor.rowcount > 0


#: Upload lifecycle (Phase 8, ADR-020). ``uploaded`` is terminal; retry of a
#: ``failed`` upload goes back through ``pending`` (never straight to
#: ``uploading``) so every attempt passes the same gates. Crash recovery
#: moves ``uploading`` back to ``pending`` — the persisted resume state
#: (resumable_uri/bytes_sent) decides where the next attempt continues.
UPLOAD_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"uploading", "failed"},
    "uploading": {"uploaded", "failed", "pending"},
    "failed": {"pending"},
    "uploaded": {"failed"},
}

#: Thumbnail lifecycle — independent of the video status (a thumbnail
#: failure never reverts an ``uploaded`` video, same discipline as the
#: Phase 6 thumbnail job: the sidecar can fail, the core result stands).
THUMBNAIL_TRANSITIONS: dict[str, set[str]] = {
    "none": {"pending"},
    "pending": {"uploading", "failed"},
    "uploading": {"uploaded", "failed"},
    "failed": {"pending"},
    "uploaded": set(),
}


class YouTubeConnectionRepository:
    """Singleton (id=1) row holding the OAuth connection.

    ``credential_blob`` is opaque here on purpose: only the youtube
    keystore encrypts/decrypts it. This repository never interprets tokens.
    """

    def __init__(self, db: Database) -> None:
        self._db = db

    def ensure_singleton(self) -> None:
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO youtube_connection"
                " (id, status, credential_blob, key_source, updated_at)"
                " VALUES (1, 'disconnected', '', 'keyfile', ?)"
                " ON CONFLICT(id) DO NOTHING",
                (_utcnow_iso(),),
            )

    def get(self) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM youtube_connection WHERE id = 1").fetchone()
        if row is None:
            return None
        return {
            "status": row["status"],
            "channel_id": row["channel_id"],
            "channel_title": row["channel_title"],
            "channel_thumbnail_url": row["channel_thumbnail_url"],
            "scopes": json.loads(row["scopes_json"]),
            "credential_blob": row["credential_blob"],
            "key_source": row["key_source"],
            "access_token_expires_at": row["access_token_expires_at"],
            "connected_at": row["connected_at"],
            "updated_at": row["updated_at"],
            "revoked_at": row["revoked_at"],
        }

    def set_connected(
        self,
        *,
        credential_blob: str,
        key_source: str,
        scopes: list[str],
        access_token_expires_at: str | None,
        channel_id: str | None,
        channel_title: str | None,
        channel_thumbnail_url: str | None,
    ) -> dict[str, Any]:
        self.ensure_singleton()
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE youtube_connection SET status = 'connected',"
                " channel_id = ?, channel_title = ?,"
                " channel_thumbnail_url = ?, scopes_json = ?,"
                " credential_blob = ?, key_source = ?,"
                " access_token_expires_at = ?, connected_at = ?,"
                " updated_at = ?, revoked_at = NULL WHERE id = 1",
                (channel_id, channel_title, channel_thumbnail_url,
                 json.dumps(scopes), credential_blob, key_source,
                 access_token_expires_at, now, now),
            )
        conn_row = self.get()
        assert conn_row is not None
        return conn_row

    def set_credential(
        self,
        *,
        credential_blob: str,
        access_token_expires_at: str | None,
    ) -> None:
        """Token refresh persistence — replaces ONLY the encrypted blob and
        its expiry. Channel fields and status are untouched."""
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE youtube_connection SET credential_blob = ?,"
                " access_token_expires_at = ?, updated_at = ? WHERE id = 1",
                (credential_blob, access_token_expires_at, _utcnow_iso()),
            )

    def set_disconnected(self) -> None:
        """Wipe every credential byte; keep the row for a future reconnect."""
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE youtube_connection SET status = 'disconnected',"
                " channel_id = NULL, channel_title = NULL,"
                " channel_thumbnail_url = NULL, scopes_json = '[]',"
                " credential_blob = '', key_source = 'keyfile',"
                " access_token_expires_at = NULL, connected_at = NULL,"
                " revoked_at = ?, updated_at = ? WHERE id = 1",
                (now, now),
            )


class YouTubeUploadRepository:
    """Upload records (Phase 8). Token-free by schema: there is no column
    that could hold one, so a record can never leak one."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def create(
        self,
        *,
        short_id: str,
        fingerprint: str,
        title: str,
        description: str,
        tags: list[str],
        category_id: str,
        privacy_status: str,
        self_declared_made_for_kids: bool | None,
        video_checksum_sha256: str,
    ) -> dict[str, Any]:
        upload_id = _new_id()
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO youtube_upload (id, short_id, fingerprint,"
                " status, title, description, tags_json, category_id,"
                " privacy_status, self_declared_made_for_kids,"
                " video_checksum_sha256, created_at, updated_at)"
                " VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (upload_id, short_id, fingerprint, title, description,
                 json.dumps(tags), category_id, privacy_status,
                 (None if self_declared_made_for_kids is None
                  else int(self_declared_made_for_kids)),
                 video_checksum_sha256, now, now),
            )
        upload = self.get(upload_id)
        assert upload is not None
        return upload

    def get(self, upload_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM youtube_upload WHERE id = ?", (upload_id,)
            ).fetchone()
        if row is None:
            return None
        return {
            "id": row["id"],
            "short_id": row["short_id"],
            "fingerprint": row["fingerprint"],
            "status": row["status"],
            "youtube_video_id": row["youtube_video_id"],
            "title": row["title"],
            "description": row["description"],
            "tags": json.loads(row["tags_json"]),
            "category_id": row["category_id"],
            "privacy_status": row["privacy_status"],
            "self_declared_made_for_kids": (
                None if row["self_declared_made_for_kids"] is None
                else bool(row["self_declared_made_for_kids"])),
            "video_checksum_sha256": row["video_checksum_sha256"],
            "resumable_uri": row["resumable_uri"],
            "bytes_sent": row["bytes_sent"],
            "total_bytes": row["total_bytes"],
            "failure_reason": row["failure_reason"],
            "error_kind": row["error_kind"],
            "thumbnail_status": row["thumbnail_status"],
            "thumbnail_error": row["thumbnail_error"],
            "thumbnail_completed_at": row["thumbnail_completed_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "youtube_response": json.loads(row["youtube_response_json"]),
        }

    def get_by_fingerprint(self, fingerprint: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT id FROM youtube_upload WHERE fingerprint = ?",
                (fingerprint,),
            ).fetchone()
        return self.get(row["id"]) if row else None

    def list_for_short(self, short_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM youtube_upload WHERE short_id = ?"
                " ORDER BY created_at, id",
                (short_id,),
            ).fetchall()
        return [u for r in rows if (u := self.get(r["id"])) is not None]

    def list_pending_stale(self, *, limit: int = 20) -> list[dict[str, Any]]:
        """Find uploads in 'pending' or 'uploading' that do not have an active job in the queue."""
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT u.id FROM youtube_upload u"
                " WHERE u.status IN ('pending', 'uploading')"
                "   AND NOT EXISTS ("
                "       SELECT 1 FROM jobs j"
                "       WHERE j.idempotency_key = 'youtube:upload:' || u.id"
                "         AND j.status IN ('PENDING', 'RUNNING', 'RETRYING')"
                "   )"
                " ORDER BY u.created_at ASC LIMIT ?",
                (limit,),
            ).fetchall()
        return [u for r in rows if (u := self.get(r["id"])) is not None]

    def set_status(
        self,
        upload_id: str,
        status: str,
        *,
        failure_reason: str | None = None,
        error_kind: str | None = None,
    ) -> dict[str, Any]:
        upload = self.get(upload_id)
        if upload is None:
            raise KeyError(f"youtube upload {upload_id} not found")
        allowed = UPLOAD_TRANSITIONS.get(upload["status"], set())
        if status not in allowed:
            raise ValueError(
                f"invalid upload transition {upload['status']!r}"
                f" -> {status!r}")
        with self._db.connect() as conn:
            # A fresh attempt clears the previous failure so a retried
            # upload never shows a stale reason.
            conn.execute(
                "UPDATE youtube_upload SET status = ?, failure_reason = ?,"
                " error_kind = ?, updated_at = ? WHERE id = ?",
                (status, failure_reason, error_kind, _utcnow_iso(), upload_id),
            )
        updated = self.get(upload_id)
        assert updated is not None
        return updated

    def set_resumable(
        self, upload_id: str, *, resumable_uri: str, total_bytes: int
    ) -> None:
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE youtube_upload SET resumable_uri = ?, total_bytes = ?,"
                " updated_at = ? WHERE id = ?",
                (resumable_uri, total_bytes, _utcnow_iso(), upload_id),
            )

    def set_bytes_sent(self, upload_id: str, bytes_sent: int) -> None:
        """Durably record chunk progress — this is what makes an interrupted
        upload resumable instead of restarted."""
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE youtube_upload SET bytes_sent = ?, updated_at = ?"
                " WHERE id = ?",
                (bytes_sent, _utcnow_iso(), upload_id),
            )

    def set_uploaded(
        self, upload_id: str, *, youtube_video_id: str,
        youtube_response: dict[str, Any],
    ) -> dict[str, Any]:
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE youtube_upload SET status = 'uploaded',"
                " youtube_video_id = ?, youtube_response_json = ?,"
                " failure_reason = NULL, error_kind = NULL, updated_at = ?"
                " WHERE id = ?",
                (youtube_video_id, json.dumps(youtube_response), now,
                 upload_id),
            )
        updated = self.get(upload_id)
        assert updated is not None
        return updated

    def set_thumbnail_status(
        self,
        upload_id: str,
        thumbnail_status: str,
        *,
        thumbnail_error: str | None = None,
    ) -> dict[str, Any]:
        upload = self.get(upload_id)
        if upload is None:
            raise KeyError(f"youtube upload {upload_id} not found")
        allowed = THUMBNAIL_TRANSITIONS.get(upload["thumbnail_status"], set())
        if thumbnail_status not in allowed:
            raise ValueError(
                f"invalid thumbnail transition"
                f" {upload['thumbnail_status']!r} -> {thumbnail_status!r}")
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE youtube_upload SET thumbnail_status = ?,"
                " thumbnail_error = ?, thumbnail_completed_at = ?,"
                " updated_at = ? WHERE id = ?",
                (thumbnail_status, thumbnail_error,
                 _utcnow_iso() if thumbnail_status in ("uploaded", "failed")
                 else None, _utcnow_iso(), upload_id),
            )
        updated = self.get(upload_id)
        assert updated is not None
        return updated


# ---------------------------------------------------------------------------
# Phase 12: VLM semantic analysis persistence
# ---------------------------------------------------------------------------


class VisionAnalysisRepository:
    """Persistence for VLM analysis results (schema v10)."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def upsert(
        self,
        *,
        candidate_id: str,
        source_id: str,
        fingerprint: str,
        provider: str,
        model: str,
        prompt_id: str,
        prompt_version: int,
        status: str,
        result_json: dict[str, Any],
        provenance_json: dict[str, Any],
        frame_count: int,
        failure_reason: str | None = None,
    ) -> dict[str, Any]:
        """Insert or update a vision_analysis row. Idempotent by fingerprint."""
        now = _utcnow_iso()
        row_id = _new_id()
        with self._db.connect() as conn:
            conn.execute(
                """
                INSERT INTO vision_analysis
                  (id, candidate_id, source_id, fingerprint, provider, model,
                   prompt_id, prompt_version, status, result_json, provenance_json,
                   frame_count, failure_reason, created_at, updated_at)
                VALUES
                  (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(fingerprint) DO UPDATE SET
                  status = excluded.status,
                  result_json = excluded.result_json,
                  provenance_json = excluded.provenance_json,
                  frame_count = excluded.frame_count,
                  failure_reason = excluded.failure_reason,
                  updated_at = excluded.updated_at
                """,
                (row_id, candidate_id, source_id, fingerprint,
                 provider, model, prompt_id, prompt_version,
                 status, json.dumps(result_json), json.dumps(provenance_json),
                 frame_count, failure_reason, now, now),
            )
        record = (self.get_by_fingerprint(fingerprint)
                    or self.get_by_candidate(candidate_id))
        if record is None:  # pragma: no cover — row was just written
            raise RuntimeError(
                'vision_analysis upsert lost its row — database integrity')
        return record

    def get_by_candidate(self, candidate_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM vision_analysis WHERE candidate_id = ?"
                " ORDER BY created_at DESC LIMIT 1",
                (candidate_id,),
            ).fetchone()
        return _row_to_vision_analysis(row) if row else None

    def get_by_fingerprint(self, fingerprint: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM vision_analysis WHERE fingerprint = ?",
                (fingerprint,),
            ).fetchone()
        return _row_to_vision_analysis(row) if row else None

    def list_for_source(self, source_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM vision_analysis WHERE source_id = ?"
                " ORDER BY created_at DESC",
                (source_id,),
            ).fetchall()
        return [_row_to_vision_analysis(r) for r in rows]

    def list_for_candidates(
        self, candidate_ids: list[str]
    ) -> list[dict[str, Any]]:
        if not candidate_ids:
            return []
        placeholders = ", ".join("?" * len(candidate_ids))
        with self._db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM vision_analysis WHERE candidate_id IN ({placeholders})"
                f" AND status = 'completed'"
                f" ORDER BY created_at DESC",
                candidate_ids,
            ).fetchall()
        return [_row_to_vision_analysis(r) for r in rows]


def _row_to_vision_analysis(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    return {
        "id": row["id"],
        "candidate_id": row["candidate_id"],
        "source_id": row["source_id"],
        "fingerprint": row["fingerprint"],
        "provider": row["provider"],
        "model": row["model"],
        "prompt_id": row["prompt_id"],
        "prompt_version": row["prompt_version"],
        "status": row["status"],
        "result": json.loads(row["result_json"]) if row["result_json"] else {},
        "provenance": json.loads(row["provenance_json"]) if row["provenance_json"] else {},
        "frame_count": row["frame_count"],
        "failure_reason": row["failure_reason"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


class AiHealthCheckRepository:
    """Last explicit provider connectivity health-check result, per provider.

    Shared across processes (SQLite) on purpose: the API process never runs
    AI jobs, so its in-memory health tracker proves nothing about gateway
    reachability, and worker-side job outcomes must be readable by the API
    UI. Absence of a row = never checked = 'unknown' (never faked).
    """

    def __init__(self, db: Database) -> None:
        self._db = db

    def record(self, *, provider: str, status: str,
               latency_ms: int | None, error: str | None) -> dict[str, Any]:
        """Upsert the latest check result for one provider."""
        if status not in ("healthy", "unhealthy"):
            raise ValueError(f"invalid health status {status!r}")
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO ai_health_check"
                " (provider, status, latency_ms, error, checked_at)"
                " VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT(provider) DO UPDATE SET"
                "  status=excluded.status, latency_ms=excluded.latency_ms,"
                "  error=excluded.error, checked_at=excluded.checked_at",
                (provider, status, latency_ms, error, now),
            )
        return {"provider": provider, "status": status,
                "latency_ms": latency_ms, "error": error, "checked_at": now}

    def latest(self, provider: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM ai_health_check WHERE provider = ?",
                (provider,)).fetchone()
        return _row_to_health_check(row) if row else None

    def latest_map(self) -> dict[str, dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ai_health_check").fetchall()
        return {r["provider"]: _row_to_health_check(r) for r in rows}

    def clear(self, provider: str) -> None:
        with self._db.connect() as conn:
            conn.execute(
                "DELETE FROM ai_health_check WHERE provider = ?",
                (provider,))


def _row_to_health_check(row: Any) -> dict[str, Any]:
    return {
        "provider": row["provider"],
        "status": row["status"],
        "latency_ms": row["latency_ms"],
        "error": row["error"],
        "checked_at": row["checked_at"],
    }


@dataclass(frozen=True)
class BackgroundTemplate:
    id: str
    name: str
    media_type: str  # "image", "gif", "video"
    filename: str
    storage_path: str
    width: int
    height: int
    has_alpha: bool
    window_x: int
    window_y: int
    window_w: int
    window_h: int
    thumbnail_path: str | None
    file_size_bytes: int
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "media_type": self.media_type,
            "filename": self.filename,
            "storage_path": self.storage_path,
            "width": self.width,
            "height": self.height,
            "has_alpha": self.has_alpha,
            "default_window": {
                "x": self.window_x,
                "y": self.window_y,
                "w": self.window_w,
                "h": self.window_h,
            },
            "thumbnail_path": self.thumbnail_path,
            "file_size_bytes": self.file_size_bytes,
            "created_at": self.created_at,
        }


def _row_to_template(row: Any) -> BackgroundTemplate:
    return BackgroundTemplate(
        id=row["id"],
        name=row["name"],
        media_type=row["media_type"],
        filename=row["filename"],
        storage_path=row["storage_path"],
        width=row["width"],
        height=row["height"],
        has_alpha=bool(row["has_alpha"]),
        window_x=row["window_x"],
        window_y=row["window_y"],
        window_w=row["window_w"],
        window_h=row["window_h"],
        thumbnail_path=row["thumbnail_path"],
        file_size_bytes=row["file_size_bytes"],
        created_at=row["created_at"],
    )


class BackgroundTemplateRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create(
        self,
        *,
        template_id: str,
        name: str,
        media_type: str,
        filename: str,
        storage_path: str,
        width: int,
        height: int,
        has_alpha: bool = False,
        window_x: int = 0,
        window_y: int = 656,
        window_w: int = 1080,
        window_h: int = 608,
        thumbnail_path: str | None = None,
        file_size_bytes: int = 0,
    ) -> BackgroundTemplate:
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO background_templates ("
                " id, name, media_type, filename, storage_path, width, height,"
                " has_alpha, window_x, window_y, window_w, window_h,"
                " thumbnail_path, file_size_bytes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    template_id, name, media_type, filename, storage_path,
                    width, height, 1 if has_alpha else 0,
                    window_x, window_y, window_w, window_h,
                    thumbnail_path, file_size_bytes, now,
                ),
            )
        template = self.get(template_id)
        if template is None:
            raise RuntimeError(f"failed to read created template {template_id}")
        return template

    def get(self, template_id: str) -> BackgroundTemplate | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM background_templates WHERE id = ?",
                (template_id,),
            ).fetchone()
        return _row_to_template(row) if row else None

    def list(self) -> list[BackgroundTemplate]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM background_templates ORDER BY created_at DESC"
            ).fetchall()
        return [_row_to_template(r) for r in rows]

    def delete(self, template_id: str) -> bool:
        with self._db.connect() as conn:
            cur = conn.execute(
                "DELETE FROM background_templates WHERE id = ?",
                (template_id,),
            )
            return cur.rowcount > 0


@dataclass(frozen=True)
class TransitionAsset:
    id: str
    name: str
    category: str
    filename: str
    storage_path: str
    width: int
    height: int
    duration_s: float
    codec: str
    pix_fmt: str
    file_size_bytes: int
    checksum_sha256: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _row_to_transition_asset(row: Any) -> TransitionAsset:
    return TransitionAsset(**dict(row))


class TransitionAssetRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create(self, **values: Any) -> TransitionAsset:
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO transition_assets ("
                "id,name,category,filename,storage_path,width,height,duration_s,"
                "codec,pix_fmt,file_size_bytes,checksum_sha256,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    values["id"], values["name"], values["category"], values["filename"],
                    values["storage_path"], values["width"], values["height"],
                    values["duration_s"], values["codec"], values["pix_fmt"],
                    values["file_size_bytes"], values["checksum_sha256"], now,
                ),
            )
        asset = self.get(str(values["id"]))
        if asset is None:
            raise RuntimeError("failed to read created transition asset")
        return asset

    def get(self, asset_id: str) -> TransitionAsset | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM transition_assets WHERE id = ?", (asset_id,),
            ).fetchone()
        return _row_to_transition_asset(row) if row else None

    def list(self) -> list[TransitionAsset]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM transition_assets ORDER BY created_at DESC, id"
            ).fetchall()
        return [_row_to_transition_asset(row) for row in rows]

    def delete(self, asset_id: str) -> bool:
        with self._db.connect() as conn:
            result = conn.execute("DELETE FROM transition_assets WHERE id = ?", (asset_id,))
            return result.rowcount > 0
