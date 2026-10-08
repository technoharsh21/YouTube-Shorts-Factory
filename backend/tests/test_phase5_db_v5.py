"""Phase 7 schema migration v5: widen ``candidate_runs.status`` for 'visualizing'.

The Phase 5 ``visualize`` stage wrote ``status="visualizing"`` but the v3 CHECK
silently rejected it (latent bug). v5 rebuilds ``candidate_runs`` with the
widened status set. These tests prove:

* a fresh DB lands on v5 and now ACCEPTS status="visualizing";
* an existing v4 DB migrates to v5 with its candidate_runs rows PRESERVED
  (no cascade loss of the referencing candidates), and then accepts the write.
"""

from __future__ import annotations

import sqlite3

import pytest

from shorts_factory.db.database import (
    LATEST_SCHEMA_VERSION,
    MIGRATIONS,
    Database,
)


def _apply_upto(db: Database, upto: int) -> None:
    """Manually apply migrations 1..upto and record them, so we can stand up a
    DB that is *at* a given version and then let ``migrate()`` do the rest."""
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
                "INSERT INTO schema_version(version, applied_at) VALUES (?, ?)",
                (version, "2025-01-01T00:00:00+00:00"),
            )


def _seed_parent(conn: sqlite3.Connection, run_id: str, status: str) -> None:
    """Insert a project → source → candidate_run so FKs resolve. Returns a run
    row with an explicit status (used to prove preservation across the rebuild)."""
    now = "2025-01-01T00:00:00+00:00"
    conn.execute(
        "INSERT INTO projects (id, name, status, storage_path, settings_json,"
        " created_at, updated_at) VALUES"
        " ('p1','t','active','/tmp/x','{}',?,?)", (now, now))
    conn.execute(
        "INSERT INTO source_videos (id, project_id, filename, storage_path,"
        " media_info_json, status, created_at, updated_at) VALUES"
        " ('s1','p1','v.mp4','/tmp/v.mp4','{}','validated',?,?)", (now, now))
    conn.execute(
        "INSERT INTO candidate_runs (id, project_id, source_id, source_sha256,"
        " requirements_json, requirements_fingerprint, status, counts_json,"
        " created_at, updated_at) VALUES"
        " (?, 'p1','s1',?, '{}','fp',?,'{}',?,?)",
        (run_id, "a" * 64, status, now, now))


def test_fresh_db_is_v5(tmp_path) -> None:
    db = Database(tmp_path / "db" / "fresh.db")
    assert db.migrate() == LATEST_SCHEMA_VERSION
    # v6 (YouTube tables) is additive — the v5 rebuild behaviour is unchanged.
    # v7 (open_shorts_job) is additive — the v5 rebuild behaviour is unchanged.
    # v8 (offline_job) is additive — the v5 rebuild behaviour is unchanged.
    # v9 (batch tables) is additive — the v5 rebuild behaviour is unchanged.
    # v10 (vision_analysis) is additive — the v5 rebuild behaviour is unchanged.
    # v11 (shorts 'directing' status) rebuilds shorts only — untouched here.
    assert LATEST_SCHEMA_VERSION == 12
    assert db.is_healthy()


def test_fresh_v5_accepts_visualizing(tmp_path) -> None:
    """After a fresh migrate, status='visualizing' is legal."""
    db = Database(tmp_path / "db" / "fresh2.db")
    db.migrate()
    with db.connect() as conn:
        _seed_parent(conn, "r1", "evaluating")
        conn.execute(
            "UPDATE candidate_runs SET status='visualizing' WHERE id='r1'")
        row = conn.execute(
            "SELECT status FROM candidate_runs WHERE id='r1'").fetchone()
    assert row["status"] == "visualizing"


def test_v5_rejects_unknown_status(tmp_path) -> None:
    """The widened CHECK is still a CHECK — a bogus status is rejected."""
    db = Database(tmp_path / "db" / "fresh3.db")
    db.migrate()
    with db.connect() as conn:
        _seed_parent(conn, "r1", "evaluating")
    with pytest.raises(sqlite3.IntegrityError), db.connect() as conn:
        conn.execute(
            "UPDATE candidate_runs SET status='bogus' WHERE id='r1'")


def test_v4_to_v5_preserves_rows(tmp_path) -> None:
    """Existing v4 candidate_runs rows survive the rebuild unchanged, and the
    referencing candidates are NOT cascade-deleted."""
    db = Database(tmp_path / "db" / "v4.db")
    _apply_upto(db, 4)
    assert db.schema_version() == 4
    # Stand up a v4 row (a legal-at-v4 status) plus a child candidate.
    with db.connect() as conn:
        _seed_parent(conn, "r_keep", "scoring")
        now = "2025-01-01T00:00:00+00:00"
        conn.execute(
            "INSERT INTO candidates (id, run_id, project_id, source_id,"
            " source_sha256, start_s, end_s, duration_s,"
            " transcript_segment_ids_json, status, created_at) VALUES"
            " ('c1','r_keep','p1','s1',?,0,6,6,'[\"s1\"]','selected',?)",
            ("a" * 64, now))

    # Migrate the rest of the way (v5 then v6, additive YouTube tables).
    # v7 (external_job) and v8 (offline_job) and v9 (batch tables) are additive.
    # v10 (vision_analysis) is additive.
    assert db.migrate() == LATEST_SCHEMA_VERSION
    assert LATEST_SCHEMA_VERSION == 12

    with db.connect() as conn:
        run = conn.execute(
            "SELECT id, status FROM candidate_runs WHERE id='r_keep'").fetchone()
        assert run is not None
        assert run["status"] == "scoring"
        # The child candidate survived the parent-table swap (no cascade).
        cand = conn.execute(
            "SELECT id FROM candidates WHERE id='c1'").fetchone()
        assert cand is not None
        # The rebuilt table now accepts the previously-rejected value.
        conn.execute(
            "UPDATE candidate_runs SET status='visualizing' WHERE id='r_keep'")
        after = conn.execute(
            "SELECT status FROM candidate_runs WHERE id='r_keep'").fetchone()
    assert after["status"] == "visualizing"


def test_indexes_recreated_after_v5(tmp_path) -> None:
    """The v5 rebuild recreates candidate_runs' two indexes."""
    db = Database(tmp_path / "db" / "idx.db")
    db.migrate()
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'"
            " AND tbl_name='candidate_runs'").fetchall()
    names = {r["name"] for r in rows}
    assert {"ix_candidate_runs_source", "ix_candidate_runs_project"} <= names
