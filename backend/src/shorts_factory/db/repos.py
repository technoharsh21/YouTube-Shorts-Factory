"""Repositories: typed persistence for projects, source videos, artifacts.

Job persistence lives in :mod:`shorts_factory.jobs.queue` because state
transitions are validated there.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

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

    def list_for_source(self, source_id: str) -> list[Artifact]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM artifacts WHERE source_id=? ORDER BY created_at",
                (source_id,),
            ).fetchall()
        return [_row_to_artifact(r) for r in rows]

    def list_for_job(self, job_id: str) -> list[Artifact]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM artifacts WHERE job_id = ? ORDER BY created_at", (job_id,)
            ).fetchall()
        return [_row_to_artifact(r) for r in rows]
