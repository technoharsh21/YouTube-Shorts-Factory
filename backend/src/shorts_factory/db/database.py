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
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path


def _utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


#: Ordered migrations: version -> SQL. Never edit an applied migration;
#: append a new version instead.
def _build_migrations() -> dict[int, str]:
    return {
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
    3: """
    -- Phase 3: candidate engine (runs, candidates, AI evaluation provenance).

    CREATE TABLE candidate_runs (
        id                     TEXT PRIMARY KEY,
        project_id             TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        source_id              TEXT NOT NULL REFERENCES source_videos(id) ON DELETE CASCADE,
        source_sha256          TEXT NOT NULL,
        requirements_json      TEXT NOT NULL,
        requirements_fingerprint TEXT NOT NULL,
        status                 TEXT NOT NULL DEFAULT 'pending'
                               CHECK (status IN ('pending','generating',
                                                 'deduplicating','evaluating',
                                                 'scoring','ranking',
                                                 'completed','failed','cancelled')),
        counts_json            TEXT NOT NULL DEFAULT '{}',
        error                  TEXT,
        created_at             TEXT NOT NULL,
        updated_at             TEXT NOT NULL
    );
    CREATE INDEX ix_candidate_runs_source ON candidate_runs(source_id);
    CREATE INDEX ix_candidate_runs_project ON candidate_runs(project_id);

    CREATE TABLE candidates (
        id                            TEXT PRIMARY KEY,
        run_id                        TEXT NOT NULL REFERENCES candidate_runs(id) ON DELETE CASCADE,
        project_id                    TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        source_id                     TEXT NOT NULL REFERENCES source_videos(id) ON DELETE CASCADE,
        source_sha256                 TEXT NOT NULL,
        start_s                       REAL NOT NULL CHECK (start_s >= 0),
        end_s                         REAL NOT NULL CHECK (end_s > start_s),
        duration_s                    REAL NOT NULL CHECK (duration_s > 0),
        transcript_segment_ids_json   TEXT NOT NULL,
        scene_ids_json                TEXT NOT NULL DEFAULT '[]',
        text                          TEXT NOT NULL DEFAULT '',
        generation_method             TEXT NOT NULL DEFAULT 'transcript_window',
        generation_config_json        TEXT NOT NULL DEFAULT '{}',
        source_analysis_version_json  TEXT NOT NULL DEFAULT '{}',
        status                        TEXT NOT NULL
                                      CHECK (status IN ('proposed','duplicate',
                                                        'evaluated','scored',
                                                        'ranked','selected',
                                                        'rejected')),
        signals_json                  TEXT,
        ai_evaluation_json            TEXT,
        final_score                   REAL,
        score_breakdown_json          TEXT,
        rank                          INTEGER CHECK (rank IS NULL OR rank >= 1),
        rejection_reason              TEXT,
        created_at                    TEXT NOT NULL,
        -- never drop a candidate without recording why
        CHECK (status NOT IN ('duplicate','rejected')
               OR rejection_reason IS NOT NULL)
    );
    CREATE INDEX ix_candidates_run ON candidates(run_id);
    CREATE INDEX ix_candidates_source ON candidates(source_id);

    -- Provenance of every AI call (provider/model/prompt version), incl.
    -- failures — the evaluation half of the provenance chain.
    CREATE TABLE ai_jobs (
        id                 INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id             TEXT NOT NULL REFERENCES candidate_runs(id) ON DELETE CASCADE,
        provider           TEXT NOT NULL,
        model              TEXT NOT NULL,
        prompt_id          TEXT NOT NULL,
        prompt_version     INTEGER NOT NULL,
        candidate_ids_json TEXT NOT NULL,
        status             TEXT NOT NULL CHECK (status IN ('succeeded',
                                                           'partial','failed')),
        attempts           INTEGER NOT NULL CHECK (attempts >= 0),
        prompt_chars       INTEGER,
        error              TEXT,
        created_at         TEXT NOT NULL
    );
    CREATE INDEX ix_ai_jobs_run ON ai_jobs(run_id);
    """,
    4: """
    -- Phase 4: Shorts — one render job per selected candidate. The short
    -- REFERENCES the candidate (immutable input, RESTRICT prevents deleting
    -- a candidate a short was built from) and carries the narration provenance
    -- the candidate-scoped ai_jobs table cannot hold (see ADR-016).
    CREATE TABLE shorts (
        id                        TEXT PRIMARY KEY,
        project_id                TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        source_id                 TEXT NOT NULL REFERENCES source_videos(id) ON DELETE CASCADE,
        candidate_id              TEXT NOT NULL REFERENCES candidates(id) ON DELETE RESTRICT,
        run_id                    TEXT NOT NULL,
        status                    TEXT NOT NULL CHECK (status IN ('pending',
            'narrating', 'timing', 'tts', 'composing', 'rendering',
            'validating', 'completed', 'failed', 'cancelled')),
        error                     TEXT,
        requirements_json         TEXT NOT NULL,
        narration_json            TEXT,
        narration_fingerprint     TEXT,
        tts_fingerprint           TEXT,
        audio_fingerprint         TEXT,
        render_fingerprint        TEXT,
        output_path               TEXT,
        meta_json                 TEXT,
        created_at                TEXT NOT NULL,
        updated_at                TEXT NOT NULL
    );
    CREATE INDEX ix_shorts_project ON shorts(project_id);
    CREATE INDEX ix_shorts_source  ON shorts(source_id);
    CREATE INDEX ix_shorts_candidate ON shorts(candidate_id);
    """,
    5: """
    -- Phase 7: the optional ``visualize`` candidate stage (Phase 5) calls
    -- ``CandidateRunRepository.set_status(run_id, "visualizing")``, but the
    -- v3 CHECK never allowed that value, so the write silently failed (latent
    -- bug; see KNOWN_ISSUES). SQLite cannot ALTER a CHECK, so rebuild the
    -- table with the widened status set. Foreign keys are switched off for the
    -- rebuild so dropping the old parent table does NOT cascade-delete the
    -- ``candidates`` rows that reference it; the new table keeps the same name
    -- and ids, so every existing FK still resolves after the swap.
    PRAGMA foreign_keys=OFF;

    CREATE TABLE candidate_runs_v5 (
        id                     TEXT PRIMARY KEY,
        project_id             TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        source_id              TEXT NOT NULL REFERENCES source_videos(id) ON DELETE CASCADE,
        source_sha256          TEXT NOT NULL,
        requirements_json      TEXT NOT NULL,
        requirements_fingerprint TEXT NOT NULL,
        status                 TEXT NOT NULL DEFAULT 'pending'
                               CHECK (status IN ('pending','generating',
                                                 'deduplicating','evaluating',
                                                 'visualizing','scoring','ranking',
                                                 'completed','failed','cancelled')),
        counts_json            TEXT NOT NULL DEFAULT '{}',
        error                  TEXT,
        created_at             TEXT NOT NULL,
        updated_at             TEXT NOT NULL
    );

    INSERT INTO candidate_runs_v5 (
        id, project_id, source_id, source_sha256, requirements_json,
        requirements_fingerprint, status, counts_json, error,
        created_at, updated_at)
    SELECT
        id, project_id, source_id, source_sha256, requirements_json,
        requirements_fingerprint, status, counts_json, error,
        created_at, updated_at
    FROM candidate_runs;

    DROP TABLE candidate_runs;
    ALTER TABLE candidate_runs_v5 RENAME TO candidate_runs;

    CREATE INDEX ix_candidate_runs_source ON candidate_runs(source_id);
    CREATE INDEX ix_candidate_runs_project ON candidate_runs(project_id);

    PRAGMA foreign_keys=ON;
    """,
    6: """
    -- Phase 8: YouTube OAuth + upload.
    -- youtube_connection: singleton row (id=1) holding encrypted credentials.
    CREATE TABLE youtube_connection (
        id                       INTEGER PRIMARY KEY CHECK (id = 1),
        status                   TEXT NOT NULL DEFAULT 'disconnected'
                                  CHECK (status IN ('disconnected','connected')),
        channel_id               TEXT,
        channel_title            TEXT,
        channel_thumbnail_url    TEXT,
        scopes_json              TEXT NOT NULL DEFAULT '[]',
        -- Fernet-encrypted JSON: {"access_token","refresh_token","expires_at"}
        credential_blob          TEXT NOT NULL,
        -- 'env' if key came from SSF_YT_TOKEN_KEY, 'keyfile' if auto-generated
        key_source               TEXT NOT NULL DEFAULT 'keyfile',
        access_token_expires_at  TEXT,
        connected_at             TEXT,
        updated_at               TEXT,
        revoked_at               TEXT
    );

    -- OAuth state: sha256(raw) is stored so raw state never touches DB.
    -- Single-use + TTL prevents replay attacks.
    CREATE TABLE youtube_oauth_state (
        state_hash   TEXT PRIMARY KEY,   -- sha256(raw_state)
        created_at  TEXT NOT NULL,
        expires_at  TEXT NOT NULL,
        used_at     TEXT                -- NULL until consumed
    );

    -- youtube_upload: immutable-ish, token-free record of an upload attempt.
    CREATE TABLE youtube_upload (
        id                             TEXT PRIMARY KEY,
        short_id                       TEXT NOT NULL REFERENCES shorts(id),
        -- Fingerprint: sha256(short_id, version, checksum, title, description,
        -- tags_json, category_id, privacy_status, self_declared_made_for_kids).
        -- Access tokens excluded. Deterministic and immutable.
        fingerprint                    TEXT NOT NULL UNIQUE,
        status                         TEXT NOT NULL DEFAULT 'pending'
                                       CHECK (status IN ('pending','uploading',
                                                         'uploaded','failed')),
        youtube_video_id               TEXT,
        title                          TEXT NOT NULL,
        description                    TEXT NOT NULL,
        tags_json                      TEXT NOT NULL,
        category_id                    TEXT NOT NULL DEFAULT '22',
        privacy_status                 TEXT NOT NULL DEFAULT 'private',
        self_declared_made_for_kids   INTEGER,
        video_checksum_sha256          TEXT NOT NULL,
        -- Resumable upload state — survives worker crashes.
        resumable_uri                 TEXT,
        bytes_sent                    INTEGER NOT NULL DEFAULT 0,
        total_bytes                   INTEGER NOT NULL DEFAULT 0,
        failure_reason                TEXT,
        error_kind                    TEXT,
        thumbnail_status               TEXT NOT NULL DEFAULT 'none'
                                       CHECK (thumbnail_status IN
                                              ('none','pending','uploading',
                                               'uploaded','failed')),
        thumbnail_error               TEXT,
        thumbnail_completed_at        TEXT,
        created_at                    TEXT NOT NULL,
        updated_at                    TEXT NOT NULL,
        -- Safe subset of YouTube API response: no tokens, no secrets.
        youtube_response_json          TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX ix_youtube_uploads_short ON youtube_upload(short_id);
    """,
    7: """
    -- Phase 10: offline AI computer workflow (ADR-022).
    -- One row per offline AI job. Follows the external_job pattern:
    -- fingerprint UNIQUE, sanitized request/result JSON, validated state machine.
    -- NEVER stores: API keys, tokens, secrets, source video bytes.
    CREATE TABLE offline_job (
        id               TEXT PRIMARY KEY,
        project_id       TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        run_id           TEXT NOT NULL,
        source_sha256    TEXT NOT NULL,
        job_type         TEXT NOT NULL CHECK (job_type IN ('evaluate','narrate')),
        prompt_id        TEXT NOT NULL,
        prompt_version   INTEGER NOT NULL,
        provider         TEXT NOT NULL DEFAULT 'none',
        model            TEXT NOT NULL DEFAULT '',
        candidate_ids_json TEXT NOT NULL,
        status           TEXT NOT NULL DEFAULT 'created'
                         CHECK (status IN ('created','exported','processing',
                                           'result_ready','imported','failed')),
        request_summary_json TEXT NOT NULL DEFAULT '{}',
        -- Sanitized request summary: project/job ids, requirements fingerprint,
        -- candidate count. Never: credentials, absolute paths, video bytes.
        result_json       TEXT NOT NULL DEFAULT '{}',
        -- Evaluations JSON + selected moments + narration scripts (validated
        -- before import, never stored unvalidated).
        provenance_json   TEXT NOT NULL DEFAULT '{}',
        -- Offline provenance: package checksums, provider/model, prompt
        -- version, exported_at, imported_at, processing status. NEVER: API
        -- keys, OAuth tokens, Computer B absolute paths.
        package_path     TEXT,
        package_sha256   TEXT,
        result_package_path  TEXT,
        result_package_sha256 TEXT,
        failure_reason   TEXT,
        error_kind       TEXT,
        -- Deterministic fingerprint: sha256(project_id, run_id, source_sha256,
        -- job_type, prompt_id, prompt_version). Same inputs → same row,
        -- no duplicate exports.
        fingerprint      TEXT NOT NULL UNIQUE,
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL
    );
    CREATE INDEX ix_offline_job_project ON offline_job(project_id);
    CREATE INDEX ix_offline_job_run   ON offline_job(run_id);
    CREATE INDEX ix_offline_job_status ON offline_job(status);
    """,
    8: """
    -- Phase 11: batch optimization / multi-Short generation.
    -- One batch coordinates N Shorts from one source using existing candidates.
    -- Batches are NOT a separate queue — individual shorts use the existing queue.
    -- short_batch: batch metadata and selection provenance.
    CREATE TABLE short_batch (
        id                           TEXT PRIMARY KEY,
        project_id                  TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        source_id                   TEXT NOT NULL REFERENCES source_videos(id) ON DELETE CASCADE,
        run_id                      TEXT NOT NULL,
        -- Deterministic fingerprint over immutable inputs for idempotency.
        fingerprint                 TEXT NOT NULL UNIQUE,
        requested_count             INTEGER NOT NULL CHECK (requested_count > 0),
        requirements_json           TEXT NOT NULL DEFAULT '{}',
        -- Fingerprint of requirements (for reuse decisions).
        requirements_fingerprint     TEXT NOT NULL,
        -- JSON-serialised BatchSelectionConfig.
        selection_config_json       TEXT NOT NULL DEFAULT '{}',
        status                      TEXT NOT NULL DEFAULT 'created'
                                   CHECK (status IN ('created','selecting','generating',
                                                     'rendering','reviewing','completed',
                                                     'failed','cancelled','partial')),
        error                      TEXT,
        -- Provenance: selection algorithm, AI provider/model, reasons per candidate.
        provenance_json             TEXT NOT NULL DEFAULT '{}',
        created_at                 TEXT NOT NULL,
        updated_at                 TEXT NOT NULL,
        completed_at               TEXT
    );
    CREATE INDEX ix_short_batch_project  ON short_batch(project_id);
    CREATE INDEX ix_short_batch_source   ON short_batch(source_id);
    CREATE INDEX ix_short_batch_status   ON short_batch(status);

    -- short_batch_item: one row per candidate selected (or rejected) by the batch.
    -- short_id is NULL until a short row is created for this item.
    CREATE TABLE short_batch_item (
        id                       TEXT PRIMARY KEY,
        batch_id                TEXT NOT NULL REFERENCES short_batch(id) ON DELETE CASCADE,
        candidate_id            TEXT NOT NULL,
        short_id               TEXT,
        status                  TEXT NOT NULL DEFAULT 'pending'
                                 CHECK (status IN ('pending','selecting',
                                                   'narrating','timing','tts',
                                                   'composing','rendering','validating',
                                                   'completed','failed','cancelled')),
        error                  TEXT,
        -- Selection scores
        base_score              REAL,
        diversity_bonus         REAL NOT NULL DEFAULT 0,
        overlap_penalty         REAL NOT NULL DEFAULT 0,
        scene_penalty          REAL NOT NULL DEFAULT 0,
        selection_score         REAL NOT NULL DEFAULT 0,
        -- Human-readable selection reason (stored, not computed)
        selection_reason        TEXT NOT NULL DEFAULT '',
        rejection_reason        TEXT NOT NULL DEFAULT '',
        scene_ids_json         TEXT NOT NULL DEFAULT '[]',
        -- Temporal info (denormalised for overlap checks without JOIN)
        start_s                REAL NOT NULL DEFAULT 0,
        end_s                  REAL NOT NULL DEFAULT 0,
        duration_s             REAL NOT NULL DEFAULT 0,
        content_type_score     REAL,
        -- Full selection metadata as JSON (persists all fields)
        selection_meta_json     TEXT NOT NULL DEFAULT '{}',
        created_at             TEXT NOT NULL,
        updated_at             TEXT NOT NULL
    );
    CREATE INDEX ix_short_batch_item_batch   ON short_batch_item(batch_id);
    CREATE INDEX ix_short_batch_item_short   ON short_batch_item(short_id);
    CREATE INDEX ix_short_batch_item_status  ON short_batch_item(status);
    """,
    9: """
    -- Phase 9: YouTube scheduling + external (OpenShorts) jobs (ADR-021).

    -- youtube_schedule: a PUBLISH PLAN pinned to one exact approved short
    -- version. Deliberately separate from youtube_upload (upload lifecycle)
    -- — the schedule owns the PUBLICATION lifecycle and references an upload
    -- once one is bound. Version pinning (short_id + version_number +
    -- checksum) means a later version can never silently replace what was
    -- scheduled.
    CREATE TABLE youtube_schedule (
        id                 TEXT PRIMARY KEY,
        short_id           TEXT NOT NULL REFERENCES shorts(id),
        version_number     INTEGER NOT NULL CHECK (version_number >= 1),
        -- Bound upload record (created lazily when the schedule is worked).
        upload_id          TEXT REFERENCES youtube_upload(id),
        youtube_video_id   TEXT,
        -- Deterministic fingerprint over immutable inputs only:
        -- (short_id, version_number, video checksum, frozen metadata,
        --  scheduled_at_utc, desired privacy). Tokens structurally excluded.
        fingerprint        TEXT NOT NULL UNIQUE,
        -- Publication state machine (ADR-021 §Schedule state machine):
        -- scheduled → processing → awaiting_publish → published
        --           | (any pre-published state) → cancelled | failed
        --           processing → retry_wait → processing (retryable errors)
        state              TEXT NOT NULL DEFAULT 'scheduled'
                           CHECK (state IN ('scheduled','processing',
                                            'retry_wait','awaiting_publish',
                                            'published','cancelled','failed')),
        scheduled_at_utc   TEXT NOT NULL,           -- canonical UTC ISO-8601 Z
        timezone           TEXT NOT NULL,           -- IANA name the user chose
        privacy_status     TEXT NOT NULL DEFAULT 'public'
                           CHECK (privacy_status IN ('public','unlisted',
                                                     'private')),
        title              TEXT NOT NULL,
        description        TEXT NOT NULL,
        tags_json          TEXT NOT NULL DEFAULT '[]',
        category_id        TEXT NOT NULL DEFAULT '22',
        self_declared_made_for_kids INTEGER,
        video_checksum_sha256 TEXT NOT NULL,
        verify_attempts    INTEGER NOT NULL DEFAULT 0,
        failure_reason     TEXT,
        error_kind         TEXT,
        published_at       TEXT,   -- verified time YouTube reported public
        created_at         TEXT NOT NULL,
        updated_at         TEXT NOT NULL
    );
    CREATE INDEX ix_youtube_schedules_state
        ON youtube_schedule(state, scheduled_at_utc);
    CREATE INDEX ix_youtube_schedules_short ON youtube_schedule(short_id);
    -- At most one ACTIVE schedule per exact short version.
    CREATE UNIQUE INDEX ux_youtube_schedules_active_version
        ON youtube_schedule(short_id, version_number)
        WHERE state IN ('scheduled','processing','retry_wait',
                        'awaiting_publish');

    -- external_job: one row per externally-processed job (provider surface
    -- is an OPTIONAL source of clips; the local queue stays the ONLY queue).
    CREATE TABLE external_job (
        id               TEXT PRIMARY KEY,
        provider         TEXT NOT NULL CHECK (provider IN ('openshorts')),
        project_id       TEXT REFERENCES projects(id) ON DELETE SET NULL,
        external_job_id  TEXT,                    -- provider-side id
        -- sha256 over (provider, source checksum or normalized url,
        -- normalized options). Same request → same row → no duplicate
        -- external job.
        fingerprint      TEXT NOT NULL UNIQUE,
        status           TEXT NOT NULL DEFAULT 'pending'
                         CHECK (status IN ('pending','submitted','processing',
                                           'importing','completed','failed',
                                           'cancelled')),
        -- Sanitized request summary ONLY (source ref, options). Never an
        -- API key, never an Authorization value.
        request_json     TEXT NOT NULL DEFAULT '{}',
        result_json      TEXT NOT NULL DEFAULT '{}',   -- clip summaries
        imported_source_ids_json TEXT NOT NULL DEFAULT '[]',
        failure_reason   TEXT,
        error_kind       TEXT,
        created_at       TEXT NOT NULL,
        updated_at       TEXT NOT NULL,
        submitted_at     TEXT,
        completed_at     TEXT
    );
    CREATE INDEX ix_external_job_project ON external_job(project_id);
    CREATE INDEX ix_external_job_status ON external_job(status);
    """,
    10: """
    -- Phase 12: VLM semantic understanding (ADR-023).
    -- Phase 12: VLM semantic understanding (ADR-023).
    -- Persisted VLM analysis results for candidates. Not every candidate has
    -- VLM analysis (VLM is optional and may fail). Stores sanitized JSON only —
    -- no credentials, no source video bytes.
    CREATE TABLE vision_analysis (
        id                  TEXT PRIMARY KEY,
        candidate_id        TEXT NOT NULL,
        source_id          TEXT NOT NULL,
        -- Deterministic fingerprint: sha256(source, candidate, frames, prompt,
        -- provider, model). Same inputs → same row.
        fingerprint        TEXT NOT NULL UNIQUE,
        provider           TEXT NOT NULL,
        model              TEXT NOT NULL,
        prompt_id          TEXT NOT NULL,
        prompt_version     INTEGER NOT NULL,
        status             TEXT NOT NULL DEFAULT 'completed'
                           CHECK (status IN ('completed','failed')),
        -- Sanitized semantic JSON (validated before import, never unvalidated).
        result_json        TEXT NOT NULL DEFAULT '{}',
        -- Provenance: frame SHA-256s, sampling config, processing time,
        -- created_at. NEVER: API keys, tokens, source video bytes.
        provenance_json    TEXT NOT NULL DEFAULT '{}',
        frame_count       INTEGER NOT NULL DEFAULT 0,
        failure_reason    TEXT,
        created_at         TEXT NOT NULL,
        updated_at         TEXT NOT NULL
    );
    CREATE INDEX ix_vision_analysis_candidate ON vision_analysis(candidate_id);
    CREATE INDEX ix_vision_analysis_source  ON vision_analysis(source_id);
    CREATE INDEX ix_vision_analysis_fingerprint ON vision_analysis(fingerprint);
    """,
    11: """
    -- Phase AI Director: the short pipeline gained a ``direct`` stage that runs
    -- BEFORE narration, so shorts can legitimately sit in ``directing``.
    -- SQLite cannot ALTER a CHECK (see migration 5), so rebuild ``shorts`` with
    -- the widened status set. Foreign keys are off for the rebuild so dropping
    -- the old table does not cascade-delete the rows it references or is
    -- referenced by (``shorts`` is a leaf: nothing references it); the new
    -- table keeps the same name and ids.
    PRAGMA foreign_keys=OFF;

    CREATE TABLE shorts_v11 (
        id                        TEXT PRIMARY KEY,
        project_id                TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        source_id                 TEXT NOT NULL REFERENCES source_videos(id) ON DELETE CASCADE,
        candidate_id              TEXT NOT NULL REFERENCES candidates(id) ON DELETE RESTRICT,
        run_id                    TEXT NOT NULL,
        status                    TEXT NOT NULL CHECK (status IN ('pending',
            'directing', 'narrating', 'timing', 'tts', 'composing', 'rendering',
            'validating', 'completed', 'failed', 'cancelled')),
        error                     TEXT,
        requirements_json         TEXT NOT NULL,
        narration_json            TEXT,
        narration_fingerprint     TEXT,
        tts_fingerprint           TEXT,
        audio_fingerprint         TEXT,
        render_fingerprint        TEXT,
        output_path               TEXT,
        meta_json                 TEXT,
        created_at                TEXT NOT NULL,
        updated_at                TEXT NOT NULL
    );

    INSERT INTO shorts_v11 (
        id, project_id, source_id, candidate_id, run_id, status, error,
        requirements_json, narration_json, narration_fingerprint,
        tts_fingerprint, audio_fingerprint, render_fingerprint, output_path,
        meta_json, created_at, updated_at)
    SELECT
        id, project_id, source_id, candidate_id, run_id, status, error,
        requirements_json, narration_json, narration_fingerprint,
        tts_fingerprint, audio_fingerprint, render_fingerprint, output_path,
        meta_json, created_at, updated_at
    FROM shorts;

    DROP TABLE shorts;
    ALTER TABLE shorts_v11 RENAME TO shorts;

    CREATE INDEX ix_shorts_project ON shorts(project_id);
    CREATE INDEX ix_shorts_source  ON shorts(source_id);
    CREATE INDEX ix_shorts_candidate ON shorts(candidate_id);

    PRAGMA foreign_keys=ON;
    """,
    12: """
    -- Phase Project: project-scoped duplicate detection.
    -- Same SHA-256 is allowed in DIFFERENT projects (source reuse).
    -- Same SHA-256 in the SAME project is a duplicate (partial unique index).
    -- Rows with NULL sha256 (imports-in-progress) are excluded.
    -- Failed imports are excluded (they are not valid duplicates).
    CREATE UNIQUE INDEX IF NOT EXISTS ix_source_videos_project_sha256
        ON source_videos(project_id, sha256)
        WHERE sha256 IS NOT NULL AND status != 'failed';
    """,
    13: """
    -- Subtitle-first transcription: the user's transcript-source choice
    -- (subtitle track vs audio transcription) is PER SOURCE and persisted,
    -- so analysis reruns and every downstream Short use the same inputs.
    -- '{}' = no choice made yet (legacy rows behave exactly as before).
    ALTER TABLE source_videos
        ADD COLUMN subtitle_selection_json TEXT NOT NULL DEFAULT '{}';
    """,
    14: """
    -- Provider connectivity health (audit "Honest Signals" follow-up): the
    -- LAST EXPLICIT health-check result per configured provider, shared
    -- across processes (the API process never runs AI jobs, so its
    -- in-memory health tracker says nothing about real gateway reachability).
    -- Absence of a row = never checked = 'unknown' in every API surface.
    -- 'error' is a sanitized, credential-free summary (set only on failure).
    CREATE TABLE IF NOT EXISTS ai_health_check (
        provider    TEXT PRIMARY KEY,
        status      TEXT NOT NULL CHECK (status IN ('healthy', 'unhealthy')),
        latency_ms  INTEGER,
        error       TEXT,
        checked_at  TEXT NOT NULL
    );
    """,
    15: """
    -- Custom background frame templates
    CREATE TABLE IF NOT EXISTS background_templates (
        id               TEXT PRIMARY KEY,
        name             TEXT NOT NULL,
        media_type       TEXT NOT NULL CHECK (media_type IN ('image', 'gif', 'video')),
        filename         TEXT NOT NULL,
        storage_path     TEXT NOT NULL,
        width            INTEGER NOT NULL,
        height           INTEGER NOT NULL,
        has_alpha        INTEGER NOT NULL DEFAULT 0,
        window_x         INTEGER NOT NULL DEFAULT 0,
        window_y         INTEGER NOT NULL DEFAULT 656,
        window_w         INTEGER NOT NULL DEFAULT 1080,
        window_h         INTEGER NOT NULL DEFAULT 608,
        thumbnail_path   TEXT,
        file_size_bytes  INTEGER NOT NULL,
        created_at       TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS ix_bg_templates_created ON background_templates(created_at);
    """,
    16: """
    -- Pausable upload schedules: allow state 'paused'
    PRAGMA foreign_keys=OFF;

    CREATE TABLE youtube_schedule_v16 (
        id                 TEXT PRIMARY KEY,
        short_id           TEXT NOT NULL REFERENCES shorts(id),
        version_number     INTEGER NOT NULL CHECK (version_number >= 1),
        upload_id          TEXT REFERENCES youtube_upload(id),
        youtube_video_id   TEXT,
        fingerprint        TEXT NOT NULL UNIQUE,
        state              TEXT NOT NULL DEFAULT 'scheduled'
                           CHECK (state IN ('scheduled','paused','processing',
                                            'retry_wait','awaiting_publish',
                                            'published','cancelled','failed')),
        scheduled_at_utc   TEXT NOT NULL,
        timezone           TEXT NOT NULL,
        privacy_status     TEXT NOT NULL DEFAULT 'public'
                           CHECK (privacy_status IN ('public','unlisted','private')),
        title              TEXT NOT NULL,
        description        TEXT NOT NULL,
        tags_json          TEXT NOT NULL DEFAULT '[]',
        category_id        TEXT NOT NULL DEFAULT '22',
        self_declared_made_for_kids INTEGER,
        video_checksum_sha256 TEXT NOT NULL,
        verify_attempts    INTEGER NOT NULL DEFAULT 0,
        failure_reason     TEXT,
        error_kind         TEXT,
        published_at       TEXT,
        created_at         TEXT NOT NULL,
        updated_at         TEXT NOT NULL
    );

    INSERT INTO youtube_schedule_v16 (
        id, short_id, version_number, upload_id, youtube_video_id,
        fingerprint, state, scheduled_at_utc, timezone, privacy_status,
        title, description, tags_json, category_id, self_declared_made_for_kids,
        video_checksum_sha256, verify_attempts, failure_reason, error_kind,
        published_at, created_at, updated_at
    )
    SELECT
        id, short_id, version_number, upload_id, youtube_video_id,
        fingerprint, state, scheduled_at_utc, timezone, privacy_status,
        title, description, tags_json, category_id, self_declared_made_for_kids,
        video_checksum_sha256, verify_attempts, failure_reason, error_kind,
        published_at, created_at, updated_at
    FROM youtube_schedule;

    DROP TABLE youtube_schedule;
    ALTER TABLE youtube_schedule_v16 RENAME TO youtube_schedule;

    CREATE INDEX ix_youtube_schedules_state
        ON youtube_schedule(state, scheduled_at_utc);
    CREATE INDEX ix_youtube_schedules_short ON youtube_schedule(short_id);
    CREATE UNIQUE INDEX ux_youtube_schedules_active_version
        ON youtube_schedule(short_id, version_number)
        WHERE state IN ('scheduled','paused','processing','retry_wait',
                        'awaiting_publish');

    PRAGMA foreign_keys=ON;
    """,
    17: """
    -- Global creator-supplied transition overlay library.
    CREATE TABLE IF NOT EXISTS transition_assets (
        id               TEXT PRIMARY KEY,
        name             TEXT NOT NULL,
        category         TEXT NOT NULL CHECK (category IN ('action','soft','neutral')),
        filename         TEXT NOT NULL,
        storage_path     TEXT NOT NULL,
        width            INTEGER NOT NULL,
        height           INTEGER NOT NULL,
        duration_s       REAL NOT NULL,
        codec            TEXT NOT NULL,
        pix_fmt          TEXT NOT NULL,
        file_size_bytes  INTEGER NOT NULL,
        checksum_sha256  TEXT NOT NULL,
        created_at       TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS ix_transition_assets_created
        ON transition_assets(created_at);
    """,
    18: """
    CREATE TABLE core_compilations (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        source_ids_json TEXT NOT NULL,
        run_ids_json TEXT NOT NULL,
        moments_json TEXT NOT NULL DEFAULT '[]',
        label TEXT NOT NULL DEFAULT 'CORE :',
        status TEXT NOT NULL DEFAULT 'draft',
        short_id TEXT REFERENCES shorts(id) ON DELETE SET NULL,
        error TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX ix_core_compilations_project ON core_compilations(project_id);
    """,
    19: """
    ALTER TABLE core_compilations ADD COLUMN style_json TEXT NOT NULL DEFAULT '{}';
    """,
    20: """
    -- Runtime settings & encrypted API keys managed from the Settings UI.
    CREATE TABLE app_settings (
        key         TEXT PRIMARY KEY,
        value_json  TEXT NOT NULL,
        is_secret   INTEGER NOT NULL DEFAULT 0,
        updated_at  TEXT NOT NULL
    );
    """,
    21: """
    -- Drop unused historical tables with zero remaining code references.
    DROP TABLE IF EXISTS offline_job;
    DROP TABLE IF EXISTS external_job;
    """,
    22: """
    CREATE TABLE core_batches (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        source_ids_json TEXT NOT NULL,
        run_ids_json TEXT NOT NULL DEFAULT '[]',
        label TEXT NOT NULL DEFAULT 'CORE :',
        language TEXT NOT NULL DEFAULT 'hi',
        moments_per_short INTEGER NOT NULL DEFAULT 5,
        style_json TEXT NOT NULL DEFAULT '{}',
        timeline_cuts_json TEXT NOT NULL DEFAULT '{}',
        status TEXT NOT NULL DEFAULT 'running',
        error TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX ix_core_batches_project ON core_batches(project_id);

    CREATE TABLE core_batch_pool (
        id TEXT PRIMARY KEY,
        batch_id TEXT NOT NULL REFERENCES core_batches(id) ON DELETE CASCADE,
        candidate_id TEXT NOT NULL,
        source_id TEXT NOT NULL,
        run_id TEXT NOT NULL,
        start_s REAL NOT NULL,
        end_s REAL NOT NULL,
        score REAL NOT NULL,
        compilation_id TEXT REFERENCES core_compilations(id) ON DELETE SET NULL,
        created_at TEXT NOT NULL,
        UNIQUE(batch_id, candidate_id)
    );
    CREATE INDEX ix_core_batch_pool_unused ON core_batch_pool(batch_id, compilation_id);

    ALTER TABLE core_compilations ADD COLUMN batch_id TEXT REFERENCES core_batches(id) ON DELETE SET NULL;
    """,
    23: """
    CREATE TABLE users (
        id            TEXT PRIMARY KEY,
        username      TEXT NOT NULL UNIQUE COLLATE NOCASE
                      CHECK (length(username) BETWEEN 2 AND 64),
        display_name  TEXT NOT NULL DEFAULT '',
        password_hash TEXT NOT NULL,
        is_admin      INTEGER NOT NULL DEFAULT 0,
        created_at    TEXT NOT NULL,
        updated_at    TEXT NOT NULL
    );

    CREATE TABLE user_sessions (
        token_hash  TEXT PRIMARY KEY,
        user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at  TEXT NOT NULL,
        expires_at  TEXT NOT NULL
    );
    CREATE INDEX ix_user_sessions_user ON user_sessions(user_id);

    ALTER TABLE projects ADD COLUMN user_id TEXT REFERENCES users(id) ON DELETE CASCADE;
    CREATE INDEX ix_projects_user ON projects(user_id);
    """,
    }


MIGRATIONS: dict[int, str] = _build_migrations()
LATEST_SCHEMA_VERSION = 23  # User accounts, sessions, and per-user project ownership



@dataclass
class Database:
    """SQLite handle. Thread-safe: each operation opens its own connection."""

    path: Path
    _transaction_connection: ContextVar[sqlite3.Connection | None] = field(
        default_factory=lambda: ContextVar("transaction_connection", default=None),
        init=False, repr=False, compare=False,
    )

    def __post_init__(self) -> None:
        self.path = Path(self.path)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        active = self._transaction_connection.get()
        if active is not None:
            yield active
            return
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

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Share one atomic write boundary across repositories on this handle.

        Context-local state isolates concurrent API requests. Callers must let
        repository exceptions propagate so the outer connection rolls back.
        """
        if self._transaction_connection.get() is not None:
            raise RuntimeError("nested database transactions are not supported")
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            token = self._transaction_connection.set(conn)
            try:
                yield
            finally:
                self._transaction_connection.reset(token)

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
