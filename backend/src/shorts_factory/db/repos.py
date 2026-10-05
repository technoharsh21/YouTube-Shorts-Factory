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
    return SourceVideo(
        id=row["id"],
        project_id=row["project_id"],
        filename=row["filename"],
        storage_path=row["storage_path"],
        sha256=row["sha256"],
        duration_s=row["duration_s"],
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


def _row_to_artifact(row: Any) -> Artifact:
    return Artifact(
        id=row["id"],
        project_id=row["project_id"],
        job_id=row["job_id"],
        kind=row["kind"],
        storage_path=row["storage_path"],
        checksum_sha256=row["checksum_sha256"],
        size_bytes=row["size_bytes"],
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
    ) -> Artifact:
        if not kind.strip():
            raise ValueError("artifact kind must not be empty")
        artifact_id = _new_id()
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO artifacts (id, project_id, job_id, kind, storage_path,"
                " checksum_sha256, size_bytes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (artifact_id, project_id, job_id, kind.strip(), storage_path,
                 checksum_sha256, size_bytes, now),
            )
        return Artifact(
            id=artifact_id,
            project_id=project_id,
            job_id=job_id,
            kind=kind.strip(),
            storage_path=storage_path,
            checksum_sha256=checksum_sha256,
            size_bytes=size_bytes,
            created_at=datetime.fromisoformat(now),
        )

    def list_for_job(self, job_id: str) -> list[Artifact]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM artifacts WHERE job_id = ? ORDER BY created_at", (job_id,)
            ).fetchall()
        return [_row_to_artifact(r) for r in rows]
