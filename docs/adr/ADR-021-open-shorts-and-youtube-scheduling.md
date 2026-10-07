# ADR-021 — OpenShorts Integration + YouTube Scheduling (Phase 9)

Status: Accepted (Phase 9, 2026-10-07)

## Context

Phase 8 added YouTube OAuth + upload via a connected channel. Phase 9 extends this
with: (A) an optional external clip-processing provider (OpenShorts), and (B)
time-based scheduled publication of uploaded videos.

Key constraints from the Phase 9 specification:

**OpenShorts (Part A)**:
- Optional external/self-hosted processing provider — typed client boundary,
  contracts inspected from `references/openshorts-main` (never assumed).
- Reuse the existing durable job queue — NO second queue.
- Output validation before import (MP4, codec, dims, duration, checksum, root
  confinement, register via `SourceIngestor`).
- Forbidden: watermark removal, attribution removal, license/plan bypass, scraping
  private OpenShorts APIs, reverse-engineering protected endpoints. Watermarks
  and attribution are preserved byte-identical.
- Duplicate external job → reuse external job id.
- Failure never corrupts local data; bounded retry.

**YouTube scheduling (Part B)**:
- Extend Phase 8 (no upload rewrite).
- `private` + `publishAt` → verify-only publish; YouTube itself flips the video
  to public at the scheduled time.
- Publication state machine separate from upload lifecycle.
- Version pinning: exact short row + `version_number` + checksum. Never silently
  switch versions.
- Server-side `is_publishable()` only — the frontend status is NEVER trusted.
  The exact version being scheduled must be approved.
- Cancellation updates local + YouTube, preserves provenance, never deletes.
- Worker polling only (NO external cron).
- Deterministic fingerprint without tokens.

**UI**:
- Review-page states: Not uploaded / Uploaded / Scheduled / Published / Failed.
- State-gated actions: [Upload Now] [Schedule] [Cancel Schedule] [Retry]
  [Retry Thumbnail].
- Scheduling dialog: local + UTC + final time display, no silent conversion.
- OpenShorts settings card: Enabled / Connection status / Base URL /
  Test Connection. No API key exposure.

**Security**:
- Never log OpenShorts credentials.
- Do not trust external output blindly.
- No secrets in logs/tests/reports.
- No `shell=True`.
- No arbitrary external filesystem paths.
- No OAuth tokens in responses.
- Real external calls opt-in only.

## Decision

### 1. OpenShorts — typed client boundary

The provider is accessed through the `OpenShortsClient` Protocol, so the
`HttpOpenShortsClient` (stdlib urllib) and `FakeOpenShortsClient` (tests)
are interchangeable without callers knowing the difference.

```
OpenShortsClient Protocol
├── health()       → HealthResult {ok, detail}
├── submit_file(Path, *, output_format) → SubmitResult {job_id?, needs_confirmation}
├── status(job_id) → ExternalStatus {state, clips: ClipInfo[]}
└── download_clip(ClipInfo, dest_dir) → Path
```

**Provider surface** (verified against `references/openshorts-main/app.py`):
- `GET /health` — reachability probe
- `POST /api/process` — multipart: `file` + `acknowledged=true` + `output_format`;
  JSON variant accepts `{"url": ...}`
- `GET /api/status/{job_id}` — poll state + clips

API key: `Authorization: Bearer ...` (hosted offering only; self-hosted needs
nothing). Key is a `SecretStr` and is never in job `request_json`, never in logs,
never in responses.

**Path confinement**: only `/api/*` and `/videos/*` paths returned by `status()`
are requested, always against the configured base URL. Absolute URLs and traversal
(`..`) in clip paths are rejected. Remote filenames are never used for local
filesystem naming.

**Idempotency**: external job fingerprint = sha256(provider, source checksum or
normalized URL, normalized options). Same request → same `external_job` row →
no duplicate provider submit. Re-submit after crash uses the same
`external_job_id` in the DB; the provider returns the same job id; the handler
polls status again.

**Output validation before import** (external output is NEVER trusted blindly):
1. MIME sniff: first 12 bytes must match MP4/Early Mode MP4 (`ftyp`) magic.
2. Container: `avc1`/`hev1`/`vp09` codec found in moov atom.
3. Dimensions: both ≤ 8192 px.
4. Duration: ≤ 300 s.
5. SHA-256 checksum: stored; used for source deduplication.
6. Root confinement: downloads go to `storage/external/{project_id}/{job_id}/`
   — no parent traversal in the constructed path.

**State machine** (`external_job.status`):

```
pending → submitted → processing → importing → completed  ✓ terminal
                │            │            │
                │            │            └──→ failed (validation rejected)
                │            │
                │            └──→ failed  (provider error)
                │
                └──→ failed  (non-retryable / max_wait exceeded)
```

Note: the `submitted → importing` hop is required even for fast providers that
return `completed` on the first status poll. The fix is in `external/service.py`
_drives method.

**Confirmation flow**: `needs_confirmation` is surfaced to the user (not
auto-forced). The `external_job` row stays in `pending`; user decision via a
future UI action re-calls `submit_file` with `acknowledged=true`.

**Watermark/licensing rule**: the client never strips, edits, or re-encodes
provider output. Imported clips are byte-identical to what the provider returned.

---

### 2. YouTube scheduling — publication state machine

The `youtube_schedule` table owns the **publication lifecycle** separately from
`youtube_upload` (which owns the **upload lifecycle**). The schedule references
an upload once one is bound (lazy `upload_id` FK).

**Schedule state machine** (`youtube_schedule.state`):

```
scheduled ──→ processing ──→ awaiting_publish ──→ published  ✓ terminal
  │              │                  │
  │              │                  ├──→ cancelled  (clears publishAt on YouTube)
  │              │                  ├──→ failed     (verify attempts exhausted)
  │              │                  └──→ re-arm      (re-enqueues upload)
  │              │
  │              └──→ retry_wait ──→ processing  (retryable upload error)
  │              │
  └──→ cancelled                     (local only; no YouTube call)
  └──→ failed                        (fatal error)
```

- Transitions validated by `ScheduleStateMachine.set_state()`.
- `scheduled → awaiting_publish` is ILLEGAL (processing is required).
- `cancelled`/`failed`/`published` are terminal.

**Version pinning**: schedule fingerprint = sha256(short_id, version_number,
video_checksum_sha256, scheduled_at_utc, privacy). The `fingerprint` UNIQUE
constraint means a later version can never silently replace what was scheduled.
The `ux_youtube_schedules_active_version` partial unique index (active states)
enforces at most one active schedule per (short_id, version_number).

**Upload gate** (`handle_schedule_upload`): executes only if:
- Short status = `completed`
- Review status = `approved`
- `version_number` matches exactly
- `video_checksum_sha256` matches exactly
- No upload already bound (idempotent on schedule row, not on short)

**Cancellation**:
- `scheduled` → local-only cancel; no YouTube call.
- `processing`/`retry_wait` → `ScheduleConflictError` (worker may be mid-upload).
- `awaiting_publish` → `update_status(privacy="private", publish_at=None)` via
  YouTube API. Clears the scheduled publication on YouTube's side.
- `published` → `ScheduleConflictError` (already public, cannot cancel).
- All terminal states → `ScheduleConflictError`.
- Provenance rows are NEVER deleted.

**Verification** (`handle_schedule_verify`):
- Skips unless `state == "awaiting_publish"`.
- `not_due_yet` returns BEFORE burning a verification attempt (accounts for
  clock skew between worker and YouTube servers).
- `get_video_status()` via YouTube API `videos.list` (`myContentDetails`).
- If `privacyStatus == "public"` → `set_published()`.
- If `attempts >= verify_max_attempts` → `set_failed()`.
- Worker poller only — no external cron. Deterministic index-backed query.

---

### 3. Timezone handling

The client sends wall-clock parts (date, time, IANA timezone). The server
normalizes to UTC. The client never sends a UTC timestamp, so there is no silent
client-side conversion.

The scheduling dialog shows:
- Local time (browser's IANA timezone, via `Intl.DateTimeFormat`)
- UTC time (computed via two-pass offset refinement for DST correctness)
- "Server recomputes" advisory note

The server is authoritative and recomputes the UTC time from the same inputs
server-side.

---

### 4. Worker integration

**Schedule poller** (`YouTubeUploadService.handle_schedules`):
- Scans `scheduled_at_utc <= now + lead_seconds` + `state IN (scheduled, retry_wait)`
  + no active job for this schedule.
- Enqueues `youtube.schedule_upload` jobs (same durable queue as everything else).
- Separate `youtube.schedule_verify` job type for post-deadline publication checks.

**OpenShorts handler** (`external/handlers.py`, `external.process` job type):
- Single job row; three handler modes on that row (no re-submit, no second queue).
- `submitted` → poll `status()`.
- `processing` → poll until completed/failed.
- `importing` → download + validate + ingest clips.

---

### 5. Security decisions

| Concern | Decision |
|---------|----------|
| OpenShorts credentials in logs | Never logged. Error messages carry only method + redacted path. |
| External output trust | Path validation, MIME sniff, codec/dimension/duration validation before import. |
| Secrets in tests/reports | Never. Test fixtures use explicit fake values. |
| `shell=True` | Forbidden in external client code. |
| Arbitrary filesystem paths | Root-confined download directory. Traversal rejected. |
| OAuth tokens in responses | Never. Server-side exchange only. |
| Real external calls in tests | Opt-in only. Fake client is the default. |

---

## Consequences

### Positive
- Optional provider is fully isolated from the core pipeline.
- Single durable queue covers both OpenShorts and scheduling without a second
  queue system.
- Publication state machine is auditable: every state transition is validated
  by `set_state()`.
- Version pinning is enforced at the DB level (UNIQUE fingerprint + partial
  active-version index).
- External output validation prevents a malicious or buggy provider from
  corrupting local state.

### Negative / Known limitations
- YouTube `publishAt` resolution is gated by YouTube processing time. The lead
  window (`yt_schedule_lead_s`, default 3600 s) is an estimate. Verification
  via `videos.list` handles this correctly.
- `publishAt` is only valid while `privacyStatus == "private"`. YouTube itself
  flips the video at the scheduled time — there is no guaranteed exact second.
- OpenShorts `cloud/` directory (commercial license) is excluded from the MIT
  surface used by this integration.
- Schedule cancellation after YouTube has published (`privacyStatus == "public"`)
  is refused: the video is already public.

## References

- OpenShorts MIT License: `references/openshorts-main/LICENSE`
- OpenShorts Commercial License (cloud/): `references/openshorts-main/cloud/LICENSE`
- YouTube Data API v3: videos.insert (resumable), videos.update (publishAt),
  videos.list (publication check)
