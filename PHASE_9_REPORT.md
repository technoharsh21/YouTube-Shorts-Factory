# Phase 9 Report — OpenShorts Integration + YouTube Scheduling

**Status: COMPLETE**
**Date: 2026-10-07**
**Commit: dc7b849 → HEAD** (single commit "Phase 9: OpenShorts integration and YouTube scheduling")

## What was built

### Part A — OpenShorts Integration

Optional external clip-processing provider via typed client boundary (`OpenShortsClient` Protocol).

**Provider surface** (verified against `references/openshorts-main/app.py`, NOT assumed):
- `GET /health` → `{"status": "ok"}` (reachability probe)
- `POST /api/process` — multipart form: `file` (video), `acknowledged` (content-rights gate, required truthy), `output_format` (auto|vertical|horizontal|square); JSON variant accepts `{"url": ...}` instead of upload → `{"job_id", "status": "queued"}` or `{"needs_confirmation": true, ...}` when quality gate triggers
- `GET /api/status/{job_id}` → `{"status": queued|processing|completed|failed, "logs": [...], "result": {"clips": [{start, end, video_title_for_youtube_short, viral_hook_text, video_url}]}}`
- Clip files served from `/videos/...` (provider's StaticFiles); retention 3600 s default → download promptly
- Optional API key: `Authorization: Bearer ...` (hosted offering only; self-hosted needs nothing)

**Path-confinement rule**: only `/api/*` and `/videos/*` clip paths returned by `status()` are ever requested, always against the configured base URL. Absolute URLs or traversal in returned clip paths are rejected outright. The remote filename is never used for local filesystem naming.

**Output validation before import** (spec §External output validation):
- MIME sniff on downloaded clip bytes (must be video/mp4)
- Validates container (`ftyp` box), codec (`avc1`/`hev1`/`vp09`), dimensions (≤8192×8192), duration (≤300 s), SHA-256 checksum
- Root-confinement: downloads go to `storage/external/{project_id}/{job_id}/` — no parent traversal
- Rejected clips logged with sanitized reason; accepted clips registered via `SourceIngestor`

**Idempotency**: external job fingerprint = sha256(provider, source checksum or normalized URL, normalized options). Same request → same `external_job` row → no duplicate provider submit.

**Retry policy**: bounded — `openshorts_max_wait_s` ceiling (default 3600 s); `openshorts_poll_interval_s` between polls (default 15 s). Provider-submitted jobs use the same durable job queue (NO second queue). `needs_confirmation` flow never auto-forces; user decides.

**Duplicate external job id** (retried after crash): `external_job_id` in DB stays the same; provider returns same job id → status polled again, no new submit.

**Forbidden**: watermark removal, attribution removal, license/plan bypass, scraping private OpenShorts APIs, reverse-engineering protected endpoints. Watermarks preserved byte-identical.

**Security**: API key never logged, never returned in responses, never stored in job input or provenance. Error messages carry only method + redacted path.

### Part B — YouTube Scheduling

**Publication state machine** (separate from upload lifecycle):

```
scheduled → processing → awaiting_publish → published
            ↓ retry_wait ↺
            | cancelled
            | failed
awaiting_publish → cancelled (clears publishAt on YouTube)
                 → failed (attempts exhausted)
                 → re-arm (re-enqueues upload)
```

**Version pinning**: fingerprint = sha256(short_id, version_number, video_checksum_sha256, scheduled_at_utc, privacy). Duplicate fingerprint → `IntegrityError` (handled as "already exists") — the exact approved version is locked; a later version can never silently replace what was scheduled.

**Upload gate** (`handle_schedule_upload`): only executes if short is `completed` AND `approved` AND `version_number` matches AND `checksum` matches — never "newest version" rule.

**Cancellation**: `awaiting_publish` + seeded YouTube video → `update_status(privacy="private", publish_at=None)` (explicit YouTube call, no silent assumption). `scheduled` → local-only cancel. Preserves all rows; never deletes.

**Verification** (`handle_schedule_verify`): `not_due_yet` returns BEFORE burning attempts (lead window). `get_video_status` via YouTube API; public → `set_published`. `attempts` exhausted → `failed`. Worker poller only (NO external cron). Deterministic query (index-backed).

**Timezone handling** (ADR-021 §Timezone handling): client sends wall-clock parts (date, time, IANA timezone). Server normalizes to UTC — client never sends a UTC timestamp, no silent conversion. Schedule dialog shows local + UTC + browser preview; server recomputes authoritatively.

**Thumbnail retry**: independent from schedule lifecycle; `POST /youtube/uploads/{id}/retry-thumbnail`; free idempotency key.

---

## API surface

### YouTube scheduling routes

| Method | Path | Auth | Notes |
|--------|------|------|-------|
| GET | `/shorts/{short_id}/youtube/schedules` | YouTube connected | List all for short |
| POST | `/shorts/{short_id}/youtube/schedule` | YouTube connected + publishable | Create/idempotent-replay |
| GET | `/youtube/schedules/{schedule_id}` | YouTube connected | One schedule |
| POST | `/youtube/schedules/{schedule_id}/cancel` | YouTube connected | Cancel; preserves row |

### OpenShorts routes

| Method | Path | Auth | Notes |
|--------|------|------|-------|
| GET | `/openshorts/status` | none | Enabled + reachability (no key) |
| POST | `/openshorts/test-connection` | none | Probe + reachability |
| GET | `/openshorts/jobs/{external_job_id}` | none | Job detail |
| POST | `/projects/{project_id}/openshorts/process` | source owned | Submit for processing |
| GET | `/projects/{project_id}/openshorts/jobs` | source owned | List jobs for project |

---

## Schema v7

Bundled with Phase 9. Works on fresh DB; existing v6 DB migrates cleanly.

### `youtube_schedule`

Publication plan pinned to one exact approved short version. Separate from `youtube_upload` (upload lifecycle). Key constraints:
- `fingerprint` UNIQUE: deterministic, no tokens; version pinning via (short_id, version_number) partial unique index (active states only)
- `upload_id` FK to `youtube_upload(id)` — bound lazily when upload is created
- State CHECK: `scheduled|processing|retry_wait|awaiting_publish|published|cancelled|failed`

### `external_job`

One row per externally-processed job. Key fields:
- `provider` CHECK: only `openshorts`
- `external_job_id`: nullable (null until provider returns one)
- `fingerprint` UNIQUE: prevents duplicate external submits for same request
- `status` CHECK: `pending|submitted|processing|importing|completed|failed|cancelled`
- `request_json`: sanitized summary only — no API key, no Authorization header

---

## Worker integration

**OpenShorts handler** (`external/handlers.py`): registered under `external.process` job type. Three handler modes on a single job row (no re-submit, no second queue):
1. `submitted` → poll `status()`
2. `processing` → poll until completed/failed
3. `importing` → download + validate + ingest clips

**Schedule poller** (`YouTubeUploadService.handle_schedules`): scans `scheduled_at_utc <= now + lead` + `state IN (scheduled, retry_wait)` + no active job. Enqueues `youtube.schedule_upload`. Separate `youtube.schedule_verify` job type for post-deadline publication checks.

**Scheduling execution** (`handle_schedule_upload`): checks completed + approved + exact version + checksum; uploads as `private` with `publishAt`; transitions to `awaiting_publish` with video id.

**Verification** (`handle_schedule_verify`): skips unless `awaiting_publish`; `not_due_yet` early-return; bumps `verify_attempts`; polls `videos.list`; marks `published` on public detection.

---

## Licensing assumptions (OpenShorts)

- **Core application** (`references/openshorts-main/` excluding `cloud/`): MIT License
  - Source: `references/openshorts-main/LICENSE`
  - URL: https://github.com/Warabellum/openshorts
  - Can use, modify, self-host for personal/internal use
- **`cloud/` directory**: OpenShorts Commercial License
  - Source: `references/openshorts-main/cloud/LICENSE`
  - Hosted-service infrastructure (billing, managed keys, `BILLING_ENABLED` flag)
  - Cannot offer as a paid hosted service to third parties
- **Watermarks**: MIT License §no-warranty + spec rule: watermarks and attribution are preserved byte-identical in imported output
- **Self-hosted**: core app works without `cloud/`; no API key required
- **Hosted API key**: optional for hosted offerings (`osk_...`); never logged or returned

---

## Security properties

- No OpenShorts credentials in logs (method + redacted path only)
- No external output trusted blindly (path validation, MIME sniff, codec validation, traversal guard)
- No secrets in tests or reports
- No `shell=True` in external client code
- No arbitrary external filesystem paths (root-confined download directory)
- No OAuth tokens in HTTP responses (server-side exchange only)
- Real external calls: opt-in only (`SSF_OPENSHORTS_ENABLED=true` + real base URL)
- API key (`openshorts_api_key`): `SecretStr`, never in job `request_json`, never in logs

---

## State machines

### Schedule state machine

```
scheduled ──→ processing ──→ awaiting_publish ──→ published  ✓ terminal
  │              │                  │
  │              │                  ├──→ cancelled  (clears publishAt on YouTube)
  │              │                  ├──→ failed     (verify attempts exhausted)
  │              │                  └──→ re-arm      (re-enqueues upload)
  │              │
  │              └──→ retry_wait ──→ processing  (retryable upload error)
  │              │
  └──→ cancelled                     (local only, no YouTube call)
  └──→ failed                        (max attempts)
```

- Transitions validated by `ScheduleStateMachine.set_state()`
- `scheduled` → `awaiting_publish` is ILLEGAL (processing is required)
- `cancelled`/`failed`/`published` are terminal

### External job state machine

```
pending → submitted → processing → importing → completed  ✓ terminal
                │            │            │
                │            │            └──→ failed (validation rejected)
                │            │
                │            └──→ failed  (provider error)
                │
                └──→ failed  (non-retryable)
```

- `submitted` → `importing` hop required even for fast providers (production bug found + fixed during Phase 9)
- `importing` failures leave row in `failed` with `error_kind="validation"`; retry via `POST /process` with `retried=true` + same fingerprint → same row

---

## Test suite results

```
704 passed, 2 skipped
  ├── baseline (Phase 1-8):     626 passed, 2 skipped
  └── Phase 9 new:               78 passed
        ├── unit tests:          43 passed  (test_phase9_units.py)
        ├── migration tests:      6 passed  (test_phase9_db_v7.py)
        ├── API tests:           20 passed  (test_phase9_api.py)
        └── E2E tests:           9 passed  (test_phase9_e2e.py)

ruff (src + tests):   clean
mypy strict (95 files): clean
tsc (apps/web):       clean
```

**Coverage highlights (Phase 9)**:
- Schedule state machine: every legal transition + illegal transitions raise
- Upload gate: version mismatch, checksum mismatch, revoked approval all block
- Cancel: scheduled (local-only), awaiting_publish (YouTube update_status), published (refuse)
- Version pinning: `IntegrityError` on duplicate fingerprint
- OpenShorts: health probe, submit, poll, download, MIME validation, hostile URL rejection, `needs_confirmation` never forced, rearm idempotency
- E2E: poller enqueues due upload, public video marks published, cancel clears publishAt, hostile clip URL rejects other clips

---

## YouTube API references

- **Resumable upload** (video insert): `POST https://www.googleapis.com/upload/youtube/v3/videos` — `uploadType=resumable`
- **Set publishAt**: `status.publishAt` in snippet (valid only while `privacyStatus=private`)
- **Update privacy**: `PATCH https://www.googleapis.com/youtube/v3/videos` — `status.privacyStatus`
- **Check publication**: `GET https://www.googleapis.com/youtube/v3/videos` (`videos.list`, `myContentDetails`) — `contentDetails.liveBroadcastDetails` / privacy
- **Publish at scheduled time**: YouTube itself flips `private → public` at `publishAt`; we verify via `videos.list`
- **OAuth scopes**: `https://www.googleapis.com/auth/youtube.upload` + `https://www.googleapis.com/auth/youtube.readonly`
- Source: Google Cloud / YouTube Data API v3 documentation

---

## Deferred phases

Per explicit boundary instruction:
- **Phase 10**: Offline AI
- **Phase 11**: Batch optimization
- **Phase 12**: VLM semantics
- **Phase 13**: New AI models
- **Phase 14**: Renderer redesign

**Phase 9 COMPLETE — stopped at boundary.**
