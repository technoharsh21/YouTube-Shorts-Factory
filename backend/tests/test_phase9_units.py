"""Phase 9 unit tests: schedule state machine, timezone math, fingerprint
determinism, due-queries, OpenShorts client confinement, external job model.

No network, no ffmpeg, no queue threads — pure logic."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from shorts_factory.external.client import (
    HttpOpenShortsClient,
    OpenShortsError,
    _validate_clip_path,
    make_openshorts_client,
)
from shorts_factory.external.model import (
    ExternalJobRepository,
    serialize_external_job,
    validate_external_transition,
)
from shorts_factory.youtube.model import UploadMetadata
from shorts_factory.youtube.schedule import (
    SCHEDULED_FINAL_PRIVACY,
    normalize_timezone,
    parse_utc,
    schedule_fingerprint,
    to_utc_iso,
    utc_iso,
    validate_schedule_time,
    validate_transition,
)

# ---------------------------------------------------------------------------
# Schedule state machine
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("current,nxt", [
    ("scheduled", "processing"),
    ("scheduled", "cancelled"),
    ("scheduled", "failed"),
    ("processing", "awaiting_publish"),
    ("processing", "retry_wait"),
    ("processing", "cancelled"),
    ("retry_wait", "processing"),
    ("awaiting_publish", "published"),
    ("awaiting_publish", "cancelled"),
    ("awaiting_publish", "awaiting_publish"),  # legal re-arm re-poll
])
def test_legal_transitions(current: str, nxt: str) -> None:
    validate_transition(current, nxt)  # must not raise


@pytest.mark.parametrize("current,nxt", [
    ("published", "cancelled"),      # terminal states are frozen
    ("cancelled", "scheduled"),
    ("failed", "processing"),
    ("scheduled", "published"),       # no skipping the pipeline
    ("scheduled", "awaiting_publish"),
    ("awaiting_publish", "processing"),
    ("bogus", "processing"),          # unknown current state
])
def test_illegal_transitions(current: str, nxt: str) -> None:
    with pytest.raises(ValueError):
        validate_transition(current, nxt)


# ---------------------------------------------------------------------------
# Timezone math — no silent conversion, DST-safe
# ---------------------------------------------------------------------------

def test_to_utc_iso_known_offsets() -> None:
    assert to_utc_iso(date_str="2025-06-15", time_str="12:00",
                      timezone="UTC") == "2025-06-15T12:00:00Z"
    # IST is UTC+5:30 year-round.
    assert to_utc_iso(date_str="2025-06-15", time_str="12:00",
                      timezone="Asia/Kolkata") == "2025-06-15T06:30:00Z"
    # America/New_York: EDT in June (UTC-4), EST in January (UTC-5).
    assert to_utc_iso(date_str="2025-06-15", time_str="12:00",
                      timezone="America/New_York") == "2025-06-15T16:00:00Z"
    assert to_utc_iso(date_str="2025-01-15", time_str="12:00",
                      timezone="America/New_York") == "2025-01-15T17:00:00Z"


def test_to_utc_iso_rejects_bad_inputs() -> None:
    with pytest.raises(ValueError):
        to_utc_iso(date_str="2025-06-15", time_str="12:00",
                   timezone="Mars/Olympus")
    with pytest.raises(ValueError):
        to_utc_iso(date_str="2025-13-45", time_str="12:00", timezone="UTC")
    with pytest.raises(ValueError):
        to_utc_iso(date_str="2025-06-15", time_str="25:99", timezone="UTC")
    with pytest.raises(ValueError):
        normalize_timezone("  ")


def test_utc_roundtrip() -> None:
    moment = dt.datetime(2025, 7, 4, 8, 30,
                         tzinfo=dt.timezone(dt.timedelta(hours=2)))
    iso = utc_iso(moment)
    assert iso == "2025-07-04T06:30:00Z"
    assert parse_utc(iso) == moment.astimezone(dt.UTC)


def test_validate_schedule_time_rejects_past() -> None:
    now = dt.datetime(2025, 6, 1, 12, 0, tzinfo=dt.UTC)
    with pytest.raises(ValueError):
        validate_schedule_time("2025-06-01T11:00:00Z",
                               min_advance_s=60, now=now)
    with pytest.raises(ValueError):  # inside the min-advance window
        validate_schedule_time("2025-06-01T12:00:30Z",
                               min_advance_s=60, now=now)
    ok = validate_schedule_time("2025-06-01T13:00:00Z",
                                min_advance_s=60, now=now)
    assert ok.year == 2025


# ---------------------------------------------------------------------------
# Fingerprint determinism — immutable inputs only, token-free by design
# ---------------------------------------------------------------------------

def _meta(title: str = "T") -> UploadMetadata:
    return UploadMetadata(title=title)


def test_schedule_fingerprint_deterministic_and_discriminating() -> None:
    base = dict(short_id="sh1", version_number=1,
                video_checksum_sha256="a" * 64, metadata=_meta(),
                scheduled_at_utc="2030-01-01T12:00:00Z")
    fp = schedule_fingerprint(**base)
    assert fp == schedule_fingerprint(**base)  # stable across calls
    assert schedule_fingerprint(
        **{**base, "version_number": 2}) != fp
    assert schedule_fingerprint(
        **{**base, "video_checksum_sha256": "b" * 64}) != fp
    assert schedule_fingerprint(
        **{**base, "metadata": _meta("other")}) != fp
    assert schedule_fingerprint(
        **{**base,
           "scheduled_at_utc": "2030-01-01T12:00:01Z"}) != fp


def test_scheduled_final_privacy_is_public() -> None:
    assert SCHEDULED_FINAL_PRIVACY == "public"


# ---------------------------------------------------------------------------
# OpenShorts client: path confinement + construction rules
# ---------------------------------------------------------------------------

def test_base_url_validation() -> None:
    HttpOpenShortsClient("http://localhost:8000")
    HttpOpenShortsClient("https://api.example.com/")
    for bad in ("ftp://x.com", "http://", "http://x.com/some/path",
                "not a url"):
        with pytest.raises(ValueError):
            HttpOpenShortsClient(bad)


@pytest.mark.parametrize("bad", [
    "https://evil.example/private/file",    # absolute → off-host fetch
    "http://attacker.tld/x",
    "/other/clip.mp4",                      # outside /videos/
    "/videos/../../etc/passwd",             # traversal
    "/videos/%2e%2e/etc",                   # traversal via encoding-free dot
    "/videos/a\\b.mp4",                     # backslash
])
def test_clip_path_rejects_hostile_urls(bad: str) -> None:
    with pytest.raises(OpenShortsError):
        _validate_clip_path(bad)


def test_clip_path_accepts_server_relative() -> None:
    _validate_clip_path("/videos/job-123/clip_0.mp4")


def test_status_refuses_path_shaped_job_ids() -> None:
    client = HttpOpenShortsClient("http://localhost:9")
    for bad in ("", "a/b", "..", "a\\b"):
        with pytest.raises(OpenShortsError):
            client.status(bad)


def test_make_client_none_when_disabled_or_unconfigured(
    tmp_path: Path,
) -> None:
    from shorts_factory.config import Settings

    off = Settings(_env_file=None, openshorts_enabled=False,
                   openshorts_base_url="http://x")
    assert make_openshorts_client(off) is None
    no_url = Settings(_env_file=None, openshorts_enabled=True,
                      openshorts_base_url="")
    assert make_openshorts_client(no_url) is None
    on = Settings(_env_file=None, openshorts_enabled=True,
                  openshorts_base_url="http://localhost:8000")
    assert make_openshorts_client(on) is not None


# ---------------------------------------------------------------------------
# External job model
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("current,nxt", [
    ("pending", "submitted"),
    ("submitted", "processing"),
    ("processing", "importing"),
    ("importing", "completed"),
])
def test_external_transitions_legal(current: str, nxt: str) -> None:
    validate_external_transition(current, nxt)


@pytest.mark.parametrize("current,nxt", [
    ("completed", "processing"),
    ("failed", "processing"),
    ("cancelled", "submitted"),
    ("pending", "completed"),
])
def test_external_transitions_illegal(current: str, nxt: str) -> None:
    with pytest.raises(ValueError):
        validate_external_transition(current, nxt)


def test_external_repo_roundtrip_and_rearm(tmp_path: Path) -> None:
    from shorts_factory.db.database import Database

    db = Database(tmp_path / "ext.db")
    db.migrate()
    _seed_project(db)
    repo = ExternalJobRepository(db)
    job = repo.create(provider="openshorts", project_id="p1",
                      fingerprint="fp1", request_summary={"a": 1})
    assert job["status"] == "pending"
    assert repo.get_by_fingerprint("fp1")["id"] == job["id"]

    repo.set_status(job["id"], "submitted", external_job_id="prov-1")
    row = repo.get(job["id"])
    assert row["external_job_id"] == "prov-1"
    assert row["submitted_at"]

    repo.set_status(job["id"], "failed", failure_reason="boom",
                    error_kind="provider")
    rearmed = repo.rearm(job["id"])
    assert rearmed["status"] == "pending"
    # Fresh submit intended: the stale provider id is cleared.
    assert rearmed["external_job_id"] is None
    # rearm only works from failed.
    repo.set_status(job["id"], "submitted", external_job_id="prov-2")
    repo.set_status(job["id"], "processing")
    repo.set_status(job["id"], "importing")
    repo.set_status(job["id"], "completed")
    with pytest.raises(ValueError):
        repo.rearm(job["id"])


def test_serialize_external_job_allowlist(tmp_path: Path) -> None:
    from shorts_factory.db.database import Database

    db = Database(tmp_path / "ext2.db")
    db.migrate()
    _seed_project(db)
    repo = ExternalJobRepository(db)
    job = repo.create(provider="openshorts", project_id="p1",
                      fingerprint="fp2", request_summary={"src": "s"})
    view = serialize_external_job(repo.get(job["id"]))
    assert set(view) <= {
        "id", "provider", "project_id", "external_job_id", "status",
        "request", "result", "imported_source_ids", "failure_reason",
        "error_kind", "created_at", "updated_at", "submitted_at",
        "completed_at"}
    assert view["status"] == "pending"
    assert "api_key" not in str(view)
    assert "authorization" not in str(view).lower()


def _seed_project(db) -> None:
    now = "2025-01-01T00:00:00+00:00"
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO projects (id, name, status, storage_path, "
            "settings_json, created_at, updated_at) VALUES "
            "('p1','t','active','/tmp/x','{}',?,?)", (now, now))


def test_recover_transient_failures(tmp_path: Path) -> None:
    import datetime

    from shorts_factory.db.database import Database
    from shorts_factory.youtube.schedule import ScheduleRepository

    db = Database(tmp_path / "sched.db")
    db.migrate()
    repo = ScheduleRepository(db)
    now = datetime.datetime.now(datetime.UTC)
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    # Insert a failed row due to transient network error
    with db.connect() as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(
            "INSERT INTO youtube_schedule (id, short_id, version_number, fingerprint, state,"
            " scheduled_at_utc, timezone, privacy_status, title, description, tags_json,"
            " category_id, video_checksum_sha256, failure_reason, error_kind,"
            " created_at, updated_at)"
            " VALUES ('s1', 'sh1', 1, 'fp1', 'failed', ?, 'UTC', 'public', 'T', 'D', '[]',"
            " '22', 'c1', 'token refresh failed: OAuth endpoint unreachable: URLError',"
            " 'token_refresh', ?, ?)",
            (now_iso, now_iso, now_iso),
        )

    recovered = repo.recover_transient_failures(now)
    assert recovered == 1
    row = repo.get("s1")
    assert row["state"] == "retry_wait"


def test_recover_transient_failures_with_connection_active(tmp_path: Path) -> None:
    import datetime

    from shorts_factory.db.database import Database
    from shorts_factory.youtube.schedule import ScheduleRepository

    db = Database(tmp_path / "sched2.db")
    db.migrate()
    repo = ScheduleRepository(db)
    now = datetime.datetime.now(datetime.UTC)
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    with db.connect() as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        # s1: failed without video_id -> should go to retry_wait
        conn.execute(
            "INSERT INTO youtube_schedule (id, short_id, version_number, fingerprint, state,"
            " scheduled_at_utc, timezone, privacy_status, title, description, tags_json,"
            " category_id, video_checksum_sha256, failure_reason, error_kind,"
            " created_at, updated_at)"
            " VALUES ('s1', 'sh1', 1, 'fp1', 'failed', ?, 'UTC', 'public', 'T', 'D', '[]',"
            " '22', 'c1', 'not connected', 'auth', ?, ?)",
            (now_iso, now_iso, now_iso),
        )
        # s2: failed with youtube_video_id -> should go to awaiting_publish
        conn.execute(
            "INSERT INTO youtube_schedule (id, short_id, version_number, youtube_video_id,"
            " fingerprint, state, scheduled_at_utc, timezone, privacy_status, title,"
            " description, tags_json, category_id, video_checksum_sha256, verify_attempts,"
            " failure_reason, error_kind, created_at, updated_at)"
            " VALUES ('s2', 'sh2', 1, 'vid123', 'fp2', 'failed', ?, 'UTC', 'public', 'T', 'D',"
            " '[]', '22', 'c2', 3, 'not connected', 'auth', ?, ?)",
            (now_iso, now_iso, now_iso),
        )
        # s3: failed but has active competitor s4 for same short_id/version -> should NOT recover
        conn.execute(
            "INSERT INTO youtube_schedule (id, short_id, version_number, fingerprint, state,"
            " scheduled_at_utc, timezone, privacy_status, title, description, tags_json,"
            " category_id, video_checksum_sha256, failure_reason, error_kind,"
            " created_at, updated_at)"
            " VALUES ('s3', 'sh3', 1, 'fp3', 'failed', ?, 'UTC', 'public', 'T', 'D', '[]',"
            " '22', 'c3', 'not connected', 'auth', ?, ?)",
            (now_iso, now_iso, now_iso),
        )
        conn.execute(
            "INSERT INTO youtube_schedule (id, short_id, version_number, fingerprint, state,"
            " scheduled_at_utc, timezone, privacy_status, title, description, tags_json,"
            " category_id, video_checksum_sha256, created_at, updated_at)"
            " VALUES ('s4', 'sh3', 1, 'fp4', 'scheduled', ?, 'UTC', 'public', 'T', 'D', '[]',"
            " '22', 'c4', ?, ?)",
            (now_iso, now_iso, now_iso),
        )

    recovered = repo.recover_transient_failures(now, connection_active=True)
    assert recovered == 2

    s1 = repo.get("s1")
    assert s1["state"] == "retry_wait"

    s2 = repo.get("s2")
    assert s2["state"] == "awaiting_publish"
    assert s2["verify_attempts"] == 0

    s3 = repo.get("s3")
    assert s3["state"] == "failed"  # left alone due to active s4


def test_reset_exhausted_overdue_verifications(tmp_path: Path) -> None:
    import datetime

    from shorts_factory.db.database import Database
    from shorts_factory.youtube.schedule import ScheduleRepository

    db = Database(tmp_path / "sched3.db")
    db.migrate()
    repo = ScheduleRepository(db)
    now = datetime.datetime.now(datetime.UTC)
    past_iso = (now - datetime.timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")

    with db.connect() as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(
            "INSERT INTO youtube_schedule (id, short_id, version_number, youtube_video_id,"
            " fingerprint, state, scheduled_at_utc, timezone, privacy_status, title,"
            " description, tags_json, category_id, video_checksum_sha256, verify_attempts,"
            " created_at, updated_at)"
            " VALUES ('s1', 'sh1', 1, 'vid123', 'fp1', 'awaiting_publish', ?, 'UTC', 'public',"
            " 'T', 'D', '[]', '22', 'c1', 5, ?, ?)",
            (past_iso, past_iso, past_iso),
        )

    reset_count = repo.reset_exhausted_overdue_verifications(now, max_attempts=5)
    assert reset_count == 1
    s1 = repo.get("s1")
    assert s1["verify_attempts"] == 0


def test_youtube_upload_list_pending_stale(tmp_path: Path) -> None:
    import datetime

    from shorts_factory.db.database import Database
    from shorts_factory.db.repos import YouTubeUploadRepository

    db = Database(tmp_path / "upload.db")
    db.migrate()
    repo = YouTubeUploadRepository(db)
    now_iso = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    with db.connect() as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(
            "INSERT INTO youtube_upload (id, short_id, fingerprint, status, title, description,"
            " tags_json, category_id, privacy_status, video_checksum_sha256,"
            " created_at, updated_at)"
            " VALUES ('u1', 'sh1', 'fp1', 'pending', 'T1', 'D1', '[]', '22', 'public',"
            " 'c1', ?, ?)",
            (now_iso, now_iso),
        )
        conn.execute(
            "INSERT INTO youtube_upload (id, short_id, fingerprint, status, title, description,"
            " tags_json, category_id, privacy_status, video_checksum_sha256,"
            " created_at, updated_at)"
            " VALUES ('u2', 'sh2', 'fp2', 'pending', 'T2', 'D2', '[]', '22', 'public',"
            " 'c2', ?, ?)",
            (now_iso, now_iso),
        )
        # u2 has an active job in jobs table
        conn.execute(
            "INSERT INTO jobs (id, type, status, idempotency_key, input_json, output_json,"
            " progress, attempt, max_attempts, cancel_requested, created_at, updated_at)"
            " VALUES ('j2', 'youtube.upload', 'RUNNING', 'youtube:upload:u2', '{}', '{}',"
            " 0, 1, 3, 0, ?, ?)",
            (now_iso, now_iso),
        )

    stale = repo.list_pending_stale()
    assert len(stale) == 1
    assert stale[0]["id"] == "u1"

