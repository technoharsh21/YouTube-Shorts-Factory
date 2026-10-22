"""Phase 9 schema v7 + Phase 10 schema v8: schedule + external + offline jobs.

Proves:
* a fresh DB lands on v8 with all tables + constraints;
* a v6 DB migrates to v8 additively — existing rows preserved;
* state CHECKs, fingerprint UNIQUE, and the partial
  "one active schedule per short version" index behave;
* v7→v8 migration (offline_job table) is additive.
"""

from __future__ import annotations

import sqlite3

import pytest

from shorts_factory.db.database import (
    LATEST_SCHEMA_VERSION,
    MIGRATIONS,
    Database,
)

_NOW = "2025-01-01T00:00:00+00:00"


def _apply_upto(db: Database, upto: int) -> None:
    with db.connect() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_version ("
            " version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        for version in sorted(MIGRATIONS):
            if version > upto:
                break
            conn.executescript(MIGRATIONS[version])
            conn.execute(
                "INSERT INTO schema_version(version, applied_at) "
                "VALUES (?, ?)", (version, _NOW))


def _seed_short(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO projects (id, name, status, storage_path, "
        "settings_json, created_at, updated_at) VALUES "
        "('p1','t','active','/tmp/x','{}',?,?)", (_NOW, _NOW))
    conn.execute(
        "INSERT INTO source_videos (id, project_id, filename, "
        "storage_path, media_info_json, status, created_at, "
        "updated_at) VALUES "
        "('s1','p1','v.mp4','/tmp/v.mp4','{}','validated',?,?)",
        (_NOW, _NOW))
    conn.execute(
        "INSERT INTO candidate_runs (id, project_id, source_id, "
        "source_sha256, requirements_json, requirements_fingerprint, "
        "status, counts_json, created_at, updated_at) VALUES "
        "('r1','p1','s1',?,'{}','fp','ranking','{}',?,?)",
        ("a" * 64, _NOW, _NOW))
    conn.execute(
        "INSERT INTO candidates (id, run_id, project_id, source_id, "
        "source_sha256, start_s, end_s, duration_s, "
        "transcript_segment_ids_json, status, created_at) VALUES "
        "('c1','r1','p1','s1',?,0,6,6,'[\"s1\"]','selected',?)",
        ("a" * 64, _NOW))
    conn.execute(
        "INSERT INTO shorts (id, project_id, source_id, candidate_id, "
        "run_id, status, requirements_json, created_at, updated_at) "
        "VALUES ('sh1','p1','s1','c1','r1','completed','{}',?,?)",
        (_NOW, _NOW))


def _insert_schedule(conn: sqlite3.Connection, schedule_id: str,
                     state: str, fingerprint: str,
                     version_number: int = 1) -> None:
    conn.execute(
        "INSERT INTO youtube_schedule (id, short_id, version_number, "
        "fingerprint, state, scheduled_at_utc, timezone, "
        "title, description, created_at, updated_at, "
        "video_checksum_sha256) VALUES "
        "(?, 'sh1', ?, ?, ?, '2030-01-01T12:00:00Z', 'UTC', "
        "'T', '', ?, ?, ?)",
        (schedule_id, version_number, fingerprint, state,
         _NOW, _NOW, "c" * 64))


def _table_names(db: Database) -> set[str]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {r["name"] for r in rows}


def test_fresh_db_is_v7(tmp_path) -> None:
    db = Database(tmp_path / "db" / "fresh.db")
    assert db.migrate() == LATEST_SCHEMA_VERSION
    # v8 (offline_job) is additive — the v7 rebuild behaviour is unchanged.
    # v9 (batch tables) is additive — the v7 rebuild behaviour is unchanged.
    # v10 (vision_analysis) is additive — the v7 rebuild behaviour is unchanged.
    # v11 (shorts 'directing' status) rebuilds shorts only — untouched here.
    assert LATEST_SCHEMA_VERSION == 16
    assert db.is_healthy()
    tables = _table_names(db)
    assert {"youtube_schedule", "external_job"} <= tables


def test_v6_to_v7_preserves_rows(tmp_path) -> None:
    """v7 is additive: v6 rows survive untouched."""
    db = Database(tmp_path / "db" / "v6.db")
    _apply_upto(db, 6)
    assert db.schema_version() == 6
    with db.connect() as conn:
        _seed_short(conn)
    assert db.migrate() == LATEST_SCHEMA_VERSION
    with db.connect() as conn:
        short = conn.execute(
            "SELECT id FROM shorts WHERE id='sh1'").fetchone()
    assert short is not None


def test_v7_to_v8_preserves_rows(tmp_path) -> None:
    """v8 is additive: v7 rows survive untouched."""
    db = Database(tmp_path / "db" / "v7.db")
    _apply_upto(db, 7)
    assert db.schema_version() == 7
    with db.connect() as conn:
        _seed_short(conn)
    assert db.migrate() == LATEST_SCHEMA_VERSION
    with db.connect() as conn:
        short = conn.execute(
            "SELECT id FROM shorts WHERE id='sh1'").fetchone()
    assert short is not None
    # offline_job table exists
    with db.connect() as conn2:
        tables = {r[0] for r in conn2.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "offline_job" in tables


def test_schedule_state_check(tmp_path) -> None:
    db = Database(tmp_path / "db" / "chk.db")
    db.migrate()
    with db.connect() as conn:
        _seed_short(conn)
        _insert_schedule(conn, "sc1", "scheduled", "fp1")
    with pytest.raises(sqlite3.IntegrityError), db.connect() as conn:
        conn.execute(
            "UPDATE youtube_schedule SET state='bogus' WHERE id='sc1'")


def test_schedule_fingerprint_unique(tmp_path) -> None:
    db = Database(tmp_path / "db" / "fp.db")
    db.migrate()
    with db.connect() as conn:
        _seed_short(conn)
        _insert_schedule(conn, "sc1", "scheduled", "fp-dup")
    with pytest.raises(sqlite3.IntegrityError), db.connect() as conn:
        _insert_schedule(conn, "sc2", "scheduled", "fp-dup")


def test_one_active_schedule_per_version(tmp_path) -> None:
    """Partial UNIQUE: two ACTIVE schedules for the same (short, version)
    collide; a terminal one frees the slot; a different version does not."""
    db = Database(tmp_path / "db" / "act.db")
    db.migrate()
    with db.connect() as conn:
        _seed_short(conn)
        _insert_schedule(conn, "sc1", "scheduled", "fp1")
    with pytest.raises(sqlite3.IntegrityError), db.connect() as conn:
        _insert_schedule(conn, "sc2", "processing", "fp2")
    # Terminal state releases the slot.
    with db.connect() as conn:
        conn.execute(
            "UPDATE youtube_schedule SET state='cancelled' WHERE id='sc1'")
        _insert_schedule(conn, "sc3", "scheduled", "fp3")
    # Different version coexists with an active schedule.
    with db.connect() as conn:
        _insert_schedule(conn, "sc4", "scheduled", "fp4",
                         version_number=2)


def test_external_job_checks(tmp_path) -> None:
    db = Database(tmp_path / "db" / "ext.db")
    db.migrate()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO projects (id, name, status, storage_path, "
            "settings_json, created_at, updated_at) VALUES "
            "('p1','t','active','/tmp/x','{}',?,?)", (_NOW, _NOW))
        conn.execute(
            "INSERT INTO external_job (id, provider, project_id, "
            "fingerprint, status, created_at, updated_at) VALUES "
            "('e1','openshorts','p1','fp1','pending',?,?)",
            (_NOW, _NOW))
    with pytest.raises(sqlite3.IntegrityError), db.connect() as conn:
        conn.execute(
            "UPDATE external_job SET status='bogus' WHERE id='e1'")
    with pytest.raises(sqlite3.IntegrityError), db.connect() as conn:
        conn.execute(
            "UPDATE external_job SET provider='other' WHERE id='e1'")
    with pytest.raises(sqlite3.IntegrityError), db.connect() as conn:
        conn.execute(
            "INSERT INTO external_job (id, provider, project_id, "
            "fingerprint, status, created_at, updated_at) VALUES "
            "('e2','openshorts','p1','fp1','pending',?,?)",
            (_NOW, _NOW))
