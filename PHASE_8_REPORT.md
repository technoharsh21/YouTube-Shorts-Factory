# Phase 8 Report — YouTube OAuth + Upload

**Status**: COMPLETE
**Date**: 2026-10-07
**Commit**: pending verification

## Official API Sources

- Google OAuth 2.0: `https://developers.google.com/identity/protocols/oauth2`
- YouTube Data API v3: `https://developers.google.com/youtube/v3/docs`
- Resumable uploads: `https://developers.google.com/youtube/v3/upload-docs-reference`
- OAuth 2.0 well-known config: `https://accounts.google.com/.well-known/openid-configuration`
- `accounts.google.com` token endpoint for code exchange and refresh.

## OAuth Architecture

Backend-driven auth-code flow. Browser never sees tokens.

```
Browser → GET /youtube/connect → 302 → Google consent
Browser → GET /youtube/callback?code=…&state=… → backend exchanges → 302 to UI
```

- State: 32-byte `os.urandom`, base64url-encoded. Stored as sha256 hash in
  `youtube_oauth_state` (single-use, 10-min TTL, atomic consume).
- Redirect URI: `http://127.0.0.1:8750/youtube/callback` (registered in Google
  Cloud Console).
- No tokens in URL, logs, localStorage, or API responses.
- CSRF protected by single-use state + state validation before code use.

Scopes:
- `https://www.googleapis.com/auth/youtube.upload` — videos.insert
- `https://www.googleapis.com/auth/youtube.readonly` — channels.list?mine=true
- `https://www.googleapis.com/auth/youtube.force-ssl` — thumbnails.set (NOT
  covered by youtube.upload)

`access_type=offline` + `prompt=consent` → Google always issues a refresh token.

## Token Storage

Fernet (AES-128-CBC + HMAC-SHA256) encryption of refresh tokens at rest.

Key source (priority order):
1. `SSF_YT_TOKEN_KEY` env var (base64-encoded 32-byte key).
2. `<db parent>/secrets/youtube.key` (auto-generated, mode 0600, gitignored).
3. Falls back to (2) on first run.

**Honest limitation**: the key file lives alongside the DB. A filesystem
compromise reads both. This protects against accidental DB-dump/backup reading
but NOT against an attacker with filesystem access. Documented in
`keystore.py` docstring and `§Token storage` below.

Access token proactively refreshed 60 s before `expires_at` (configurable via
`SSF_YT_TOKEN_REFRESH_SKEW_S`). Refresh failure raises `YouTubeAuthError`
with `kind=token_refresh`.

## Scopes

| Scope | Purpose |
|---|---|
| `youtube.upload` | videos.insert, resumable upload |
| `youtube.readonly` | channels.list (mine=true) |
| `youtube.force-ssl` | thumbnails.set (separate scope, not in upload scope) |

## Database Schema v6

Migration `v6_youtube_oauth_upload` (additive, zero data loss):
- `youtube_connection` (singleton, `CHECK(id=1)`): connection state,
  channel metadata, encrypted credential blob, key source.
- `youtube_oauth_state`: sha256-hashed OAuth state, expiry, single-use mark.
- `youtube_upload` (SINGULAR): upload records with fingerprint UNIQUE constraint.
  Index on `short_id`.

All tables use TEXT for timestamps (ISO 8601 UTC). No token columns.

## Upload State Machine

| current | event | next |
|---|---|---|
| `pending` | worker picks up | `uploading` |
| `uploading` | 201 from YouTube | `uploaded` |
| `uploading` | retryable error | `pending` (keeps resumable_uri) |
| `uploading` | non-retryable error | `failed` |
| `failed` | retry | `pending` |
| `uploaded` | — | — (terminal) |

Illegal transitions raise `ValueError`. Thumbnail is independent:
`none → pending → uploading → uploaded | failed`; thumbnail failure does NOT
revert video status.

## Resumable Upload Strategy

1. `start_resumable_upload` → POST to `uploadType=resumable` endpoint with
   video metadata. Google returns `Location:` session URI.
2. Persist `resumable_uri` + `bytes_sent` + `total_bytes` in `youtube_upload`.
3. Upload chunks (default 8 MiB, must be multiple of 256 KiB per API).
4. After each chunk: update `bytes_sent` in DB.
5. On chunk failure: query `query_resumable` → resume from
   `max(local_bytes_sent, server_position)`.
6. On 201: extract `id`, persist `youtube_video_id`.

Fake client enforces strict byte-offset: a wrong offset raises
`upload_interrupted`. Proven by `test_fail_next_chunks` where failed PUTs do
NOT advance the server position, forcing retry at the same offset.

## Idempotency

Upload fingerprint = sha256 of (short_id, version_number, video checksum,
title, description, tags_json, category_id, privacy_status,
self_declared_made_for_kids). Access tokens NOT included.

On upload request:
1. Check fingerprint UNIQUE constraint in `youtube_upload`.
2. `status='uploaded'` → return existing `youtube_video_id` (no duplicate).
3. `status='failed'` → allow retry (pending transition).
4. Not exists → insert pending, enqueue `youtube.upload` job (max_attempts=2).

Idempotency key on JobQueue: `youtube:{upload_id}:video`.

## Thumbnail Independence

Custom thumbnail uploaded after video via `thumbnails.set`
(`youtube.force-ssl` scope). Separate `youtube.thumbnail` job type with own
idempotency key `youtube:{upload_id}:thumbnail`. Video stays `uploaded` if
thumbnail fails; user retries via `POST /youtube/uploads/{id}/retry-thumbnail`.

**Note**: YouTube requires phone-verified channel for custom thumbnails.
Failure is recorded and surfaced to the user (not silently ignored).

## Retry Policy

`max_attempts=2` per YouTube upload job. Retryable kinds: `network`,
`youtube_server`, `upload_interrupted`. Non-retryable: `auth`,
`token_refresh`, `permission`, `quota`, `invalid_metadata`. Chunk-level
retryable errors keep the session pending (URI preserved) and return the job
to `pending` state. Thumbnail job also has `max_attempts=2`.

## API

| Method | Path | Notes |
|---|---|---|
| GET | `/youtube/status` | connection status, channel info, scopes |
| GET | `/youtube/connect` | 302 to Google (CSRF state in DB) |
| GET | `/youtube/callback` | exchange code, redirect to UI |
| POST | `/youtube/disconnect` | revoke tokens, wipe blob, mark disconnected |
| GET | `/youtube/channel` | channel metadata from YouTube API |
| POST | `/shorts/{id}/youtube/upload` | gated by `is_publishable()`; 409 if not publishable |
| GET | `/shorts/{id}/youtube/uploads` | all uploads for a short |
| GET | `/youtube/uploads/{id}` | single upload detail |
| POST | `/youtube/uploads/{id}/retry-thumbnail` | independent thumbnail retry |

No token, credential_blob, or access token appears in any response body,
redirect location, or log.

## UI

- **Settings page**: YouTube card showing connected/disconnected state,
  channel title + thumbnail, Connect/Disconnect button.
- **Review page**: Upload to YouTube button. Backend publishability check only
  (`is_publishable()`); no duplicated frontend approval logic.
- **After upload**: YouTube video ID, Open-on-YouTube link, thumbnail status
  badge (none/pending/uploaded/failed).

## Security

- Access/refresh tokens never in: URL, localStorage, logs, API responses,
  DB metadata, upload records.
- OAuth state: 32-byte random, sha256-hashed, single-use, 10-min TTL.
- Token at rest: Fernet-encrypted; honest limitation documented (key-file
  alongside DB).
- `is_publishable()` gate enforced server-side in `handle_upload()`.
- No arbitrary redirect URLs; path traversal protected.
- Explicit secret-leak tests: response bodies, redirect locations, raw DB
  file bytes, credential_blob non-parseable JSON.
- No shell=True; no arbitrary command injection.

## Tests

### Automated (no real YouTube traffic)

| Suite | Count | Notes |
|---|---|---|
| Unit tests | 77 | OAuthStateRepo, TokenKeyStore, UploadMetadata, state machine, error classification |
| API tests | 24 | All endpoints, OAuth flow, upload gating, serialization |
| Pipeline tests | 8 | Happy path, resume, idempotency, crash recovery, checksum mismatch, thumbnail fail/retry, approval gate |
| **Subtotal** | **109** | |

### Smoke test (opt-in, DISABLED by default)

`test_real_private_upload_roundtrip`: real `GoogleYouTubeClient`, interactive
consent URL, real private upload, prints video ID. Enable with:
```
SSF_REAL_YT_SMOKE=1 SSF_YT_CLIENT=google \
SSF_YT_CLIENT_ID=... SSF_YT_CLIENT_SECRET=... SSF_YT_TOKEN_KEY=... \
../.venv/bin/python -m pytest tests/test_phase8_real_smoke.py -v -s
```

### E2E scenarios (real SQLite + migrations + FFmpeg, FakeYouTubeClient)

| Scenario | Label | Steps | Covered spec items |
|---|---|---|---|
| `connect_flow` | FAKE | 7/7 | OAuth state, consume, replay, exchange, channel fetch, revoke |
| `upload_flow` | FAKE | 16/16 | Pipeline→review→approve→publishable→upload→resumable→complete→idempotent→failure→retry→recovery→per-short video ID |
| `thumbnail_flow` | FAKE | 5/5 | Video uploaded→thumbnail fails→video stays→thumbnail retry succeeds→video stays |
| **Total** | | **28/28** | All 15 spec §22 items |

Report: `/tmp/phase8_scenarios/phase8_scenarios_report.json`

### Full suite
- pytest: **626 passed, 2 skipped** (1 smoke opt-in + 1 pre-existing)
- ruff: clean (src + tests)
- mypy --strict: clean (87 source files)
- tsc (frontend): clean
- Migration tests: fresh + v5→v6

## Provenance

Upload provenance recorded per `youtube_upload` row:
- `id`, `short_id`, `version_number`, `video_checksum_sha256`,
  `fingerprint`, `youtube_video_id`, `created_at`, `updated_at`,
  `privacy_status`, `thumbnail_status`.

NEVER included: access token, refresh token, client secret.

## Limitations

- Token storage: key file alongside DB is a documented honest limitation — not
  full HSM but protects against accidental backup reading.
- Custom thumbnails: require a phone-verified YouTube channel; failure is
  recorded and surfaced, not silently ignored.
- Single-channel: one YouTube connection per local database.
- No scheduling (Phase 9); no OpenShorts; no analytics; no multi-channel.
- `selfDeclaredMadeForKids` is status-only in the API body — YouTube rejects
  unknown fields in the snippet portion of the request.

## Deferred Phases

- Phase 9 — OpenShorts integration + scheduling
- Phase 10 — Offline AI computer workflow
- Phase 11 — Batch optimization
- Phase 12 — VLM semantics
- Phase 13 — New AI models
- Phase 14 — Renderer redesign

Do not start without explicit instruction.
