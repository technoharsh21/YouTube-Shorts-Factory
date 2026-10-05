"""Database init, migration and clean-recreation tests."""

from __future__ import annotations

import sqlite3

import pytest

from shorts_factory.db.database import LATEST_SCHEMA_VERSION, Database

EXPECTED_TABLES = {
    "projects",
    "source_videos",
    "jobs",
    "job_attempts",
    "artifacts",
    "schema_version",
}


def test_migrate_creates_schema(db: Database) -> None:
    assert db.schema_version() == LATEST_SCHEMA_VERSION
    assert db.is_healthy()
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    names = {r["name"] for r in rows}
    assert names >= EXPECTED_TABLES


def test_migrate_idempotent(db: Database) -> None:
    assert db.migrate() == LATEST_SCHEMA_VERSION
    assert db.migrate() == LATEST_SCHEMA_VERSION
    assert db.schema_version() == LATEST_SCHEMA_VERSION


def test_clean_environment_recreates_db(settings) -> None:
    """Deleting the file and migrating again yields the same schema."""
    first = Database(settings.resolved_db_path())
    first.migrate()
    settings.resolved_db_path().unlink()
    assert not settings.resolved_db_path().exists()

    second = Database(settings.resolved_db_path())
    assert second.migrate() == LATEST_SCHEMA_VERSION
    assert second.is_healthy()


def test_wal_mode_enabled(db: Database) -> None:
    with db.connect() as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert mode.lower() == "wal"


def test_foreign_keys_enforced(db: Database) -> None:

    with pytest.raises(sqlite3.IntegrityError), db.connect() as conn:
        conn.execute(
            "INSERT INTO jobs (id, project_id, type, status, input_json,"
            " output_json, progress, attempt, max_attempts, cancel_requested,"
            " created_at, updated_at)"
            " VALUES ('j1','nope','t','PENDING','{}','{}',0,0,3,0,"
            "'2025-01-01T00:00:00+00:00','2025-01-01T00:00:00+00:00')"
        )

