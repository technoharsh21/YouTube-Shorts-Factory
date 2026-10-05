"""SQLite database access.

One short-lived connection per operation keeps this safe across FastAPI's
thread-pool and the standalone worker process. WAL mode allows the API and the
worker to share the database file concurrently.

Migrations are ordered, embedded SQL statements tracked in ``schema_version``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path


def _utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


#: Ordered migrations: version -> SQL. Never edit an applied migration;
#: append a new version instead.
MIGRATIONS: dict[int, str] = {
    1: """
    CREATE TABLE projects (
        id            TEXT PRIMARY KEY,
        name          TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
        status        TEXT NOT NULL DEFAULT 'active'
                      CHECK (status IN ('active', 'archived')),
        storage_path  TEXT NOT NULL,
        settings_json TEXT NOT NULL DEFAULT '{}',
        created_at    TEXT NOT NULL,
        updated_at    TEXT NOT NULL
    );

    CREATE TABLE source_videos (
        id              TEXT PRIMARY KEY,
        project_id      TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        filename        TEXT NOT NULL,
        storage_path    TEXT NOT NULL,
        sha256         TEXT,
        duration_s      REAL,
        media_info_json TEXT NOT NULL DEFAULT '{}',
        status          TEXT NOT NULL DEFAULT 'registered'
                        CHECK (status IN ('registered', 'validated', 'failed')),
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    );
    CREATE INDEX ix_source_videos_project ON source_videos(project_id);

    CREATE TABLE jobs (
        id               TEXT PRIMARY KEY,
        project_id       TEXT REFERENCES projects(id) ON DELETE SET NULL,
        type             TEXT NOT NULL,
        status           TEXT NOT NULL DEFAULT 'PENDING'
                         CHECK (status IN ('PENDING','RUNNING','COMPLETED',
                                           'FAILED','CANCELLED','RETRYING')),
        idempotency_key  TEXT,
        input_json       TEXT NOT NULL DEFAULT '{}',
        output_json      TEXT NOT NULL DEFAULT '{}',
        progress         REAL NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 1),
        attempt          INTEGER NOT NULL DEFAULT 0,
        max_attempts     INTEGER NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
        worker_id        TEXT,
        cancel_requested INTEGER NOT NULL DEFAULT 0,
        error            TEXT,
        created_at       TEXT NOT NULL,
        updated_at       TEXT NOT NULL,
        started_at       TEXT,
        finished_at      TEXT
    );
    CREATE INDEX ix_jobs_status ON jobs(status, created_at);
    CREATE INDEX ix_jobs_project ON jobs(project_id);
    -- At most one non-terminal job per idempotency key.
    CREATE UNIQUE INDEX ux_jobs_active_idempotency
        ON jobs(idempotency_key)
        WHERE idempotency_key IS NOT NULL
          AND status IN ('PENDING','RUNNING','RETRYING');

    CREATE TABLE job_attempts (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id      TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        attempt     INTEGER NOT NULL CHECK (attempt >= 1),
        worker_id   TEXT,
        status      TEXT NOT NULL
                    CHECK (status IN ('RUNNING','COMPLETED','FAILED',
                                      'CANCELLED','STALE')),
        error       TEXT,
        started_at  TEXT NOT NULL,
        finished_at TEXT,
        UNIQUE (job_id, attempt)
    );

    CREATE TABLE artifacts (
        id           TEXT PRIMARY KEY,
        project_id   TEXT REFERENCES projects(id) ON DELETE CASCADE,
        job_id       TEXT REFERENCES jobs(id) ON DELETE SET NULL,
        kind         TEXT NOT NULL,
        storage_path TEXT NOT NULL,
        checksum_sha256 TEXT,
        size_bytes   INTEGER,
        created_at   TEXT NOT NULL
    );
    CREATE INDEX ix_artifacts_project ON artifacts(project_id);
    CREATE INDEX ix_artifacts_job ON artifacts(job_id);
    """,
    2: """
    -- Phase 2: media intelligence.
    ALTER TABLE source_videos ADD COLUMN size_bytes INTEGER;

    -- Duplicate-source lookups by content hash.
    CREATE INDEX ix_source_videos_sha256 ON source_videos(sha256);

    -- Jobs know their source (pipeline stages, analysis status queries).
    ALTER TABLE jobs ADD COLUMN source_id TEXT
        REFERENCES source_videos(id) ON DELETE SET NULL;
    CREATE INDEX ix_jobs_source ON jobs(source_id);

    -- Artifacts know their source and carry stage metadata used for
    -- deterministic reuse checks (config fingerprint, stage parameters).
    ALTER TABLE artifacts ADD COLUMN source_id TEXT
        REFERENCES source_videos(id) ON DELETE SET NULL;
    ALTER TABLE artifacts ADD COLUMN meta_json TEXT NOT NULL DEFAULT '{}';
    CREATE INDEX ix_artifacts_source ON artifacts(source_id, kind);
    """,
}

LATEST_SCHEMA_VERSION = max(MIGRATIONS)


@dataclass
class Database:
    """SQLite handle. Thread-safe: each operation opens its own connection."""

    path: Path

    def __post_init__(self) -> None:
        self.path = Path(self.path)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def migrate(self) -> int:
        """Apply pending migrations. Returns the resulting schema version."""
        with self.connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_version ("
                " version INTEGER PRIMARY KEY,"
                " applied_at TEXT NOT NULL)"
            )
            row = conn.execute(
                "SELECT MAX(version) AS v FROM schema_version"
            ).fetchone()
            current = row["v"] if row and row["v"] is not None else 0
            for version in sorted(MIGRATIONS):
                if version <= current:
                    continue
                conn.executescript(MIGRATIONS[version])
                conn.execute(
                    "INSERT INTO schema_version(version, applied_at) VALUES (?, ?)",
                    (version, _utcnow_iso()),
                )
            result = conn.execute(
                "SELECT MAX(version) AS v FROM schema_version"
            ).fetchone()
            return int(result["v"])

    def schema_version(self) -> int:
        with self.connect() as conn:
            try:
                row = conn.execute(
                    "SELECT MAX(version) AS v FROM schema_version"
                ).fetchone()
            except sqlite3.OperationalError:
                return 0
            return int(row["v"]) if row and row["v"] is not None else 0

    def is_healthy(self) -> bool:
        try:
            with self.connect() as conn:
                conn.execute("SELECT 1").fetchone()
            return self.schema_version() == LATEST_SCHEMA_VERSION
        except sqlite3.Error:
            return False
