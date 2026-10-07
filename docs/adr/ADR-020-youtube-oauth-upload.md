# ADR-020 — YouTube OAuth + Upload (Phase 8)

Status: Accepted (Phase 8, 2026-10-07)

## Context

Phase 7 added a review/approval gate. Phase 8 must connect an approved Short
to a YouTube channel. This requires: OAuth 2.0 auth-code flow, encrypted
refresh-token storage, resumable upload, channel metadata, thumbnail upload,
idempotency, and a basic publishing UI.

Key constraints:
- Access/refresh tokens MUST NEVER appear in URLs, localStorage, logs,
  frontend responses, or upload records.
- The backend MUST call `review.service.is_publishable()` before uploading —
  the frontend approval flag is not trusted.
- No scheduling, no OpenShorts, no analytics, no multi-channel.

## Decision

### 1. OAuth 2.0 auth-code flow (backend-driven)

```
Browser → GET /youtube/connect → 302 → Google consent screen
Browser → GET /youtube/callback?code=…&state=… → backend exchanges → 302 to UI
```

- State: 32-byte random, base64url-encoded, stored in
  `youtube_oauth_state(state_hash, created_at, expires_at, used_at)` where
  `state_hash = sha256(raw_state)`. The DB row is single-use (marked `used_at`
  after verification). ~10-minute expiry prevents replay.
- Redirect URI: `http://127.0.0.1:8750/youtube/callback` — registered in
  Google Cloud Console. Backend validates `state` before touching `code`.
- No token in URL: `code` is exchanged server-side; the browser never sees
  tokens. The callback redirects to a relative path in the UI.
- CSRF protection: random state, single-use, validated before any token work.

Scopes (verified against `accounts.google.com/.well-known/openid-configuration`):
- `https://www.googleapis.com/auth/youtube.upload` — `videos.insert`
- `https://www.googleapis.com/auth/youtube.readonly` — `channels.list?mine=true`
- `https://www.googleapis.com/auth/youtube.force-ssl` — `thumbnails.set`
  (NOT satisfied by `youtube.upload`)

`access_type=offline` + `prompt=consent` → refresh token always issued.

### 2. Token storage

Tokens stored in `youtube_connection.credential_blob` as Fernet-encrypted JSON.
Encryption key sourced (in priority order):
1. `SSF_YT_TOKEN_KEY` env var (base64-encoded Fernet key) — for explicit
   operator config.
2. `storage/secrets/youtube.key` (auto-generated, mode 0600) — gitignored.
3. Falls back to (2) on first run.

Limitation: encryption protects against DB-dump/backup reading but NOT
filesystem compromise (the key lives alongside the DB). Document honestly.

Refresh logic: refresh 60 s before `expires_at` to avoid edge-case expiry
mid-request. Refresh failure → `YouTubeAuthError` with kind `token_refresh`.

### 3. Schema v6 (migration)

Three new tables:

`youtube_connection` (singleton, `id=1` CHECK):
```
id                           INTEGER PRIMARY KEY CHECK (id=1)
status                       TEXT NOT NULL CHECK (status IN ('disconnected','connected'))
channel_id                   TEXT
channel_title                TEXT
channel_thumbnail_url         TEXT
scopes_json                  TEXT NOT NULL DEFAULT '[]'
credential_blob              TEXT NOT NULL   ← Fernet-encrypted JSON
key_source                   TEXT NOT NULL   ← 'env' | 'keyfile'
access_token_expires_at      TEXT
connected_at                 TEXT
updated_at                   TEXT
revoked_at                   TEXT
```

`youtube_oauth_state`:
```
state_hash                   TEXT PRIMARY KEY   ← sha256(raw_state)
created_at                   TEXT NOT NULL
expires_at                   TEXT NOT NULL
used_at                      TEXT             ← NULL until consumed
```

`youtube_upload`:
```
id                           TEXT PRIMARY KEY
short_id                     TEXT NOT NULL REFERENCES shorts(id)
fingerprint                  TEXT NOT NULL UNIQUE
                               ← deterministic, immutable inputs only
status                       TEXT NOT NULL CHECK (status IN
                               ('pending','uploading','uploaded','failed'))
youtube_video_id              TEXT
title                        TEXT NOT NULL
description                  TEXT NOT NULL
tags_json                    TEXT NOT NULL
category_id                  TEXT NOT NULL DEFAULT '22'
privacy_status               TEXT NOT NULL DEFAULT 'private'
self_declared_made_for_kids  INTEGER
video_checksum_sha256         TEXT NOT NULL
resumable_uri                TEXT             ← persist for crash recovery
bytes_sent                   INTEGER NOT NULL DEFAULT 0
total_bytes                  INTEGER NOT NULL DEFAULT 0
failure_reason               TEXT
error_kind                   TEXT             ← YouTubeApiError.kind
thumbnail_status             TEXT NOT NULL DEFAULT 'none'
                               CHECK (thumbnail_status IN
                               ('none','pending','uploading','uploaded','failed'))
thumbnail_error              TEXT
thumbnail_completed_at       TEXT
created_at                   TEXT NOT NULL
updated_at                   TEXT NOT NULL
youtube_response_json         TEXT NOT NULL DEFAULT '{}'
                               ← safe subset of YouTube API response only
```
Index: `ix_youtube_uploads_short` on `short_id`.

### 4. YouTube HTTP client (no SDK)

`YouTubeClient` Protocol (mirrors `LLMProvider` mock pattern):
```python
get_channel(channel_id: str) -> YouTubeChannel
start_resumable_upload(video_meta, total_bytes) -> str  # session URI
upload_chunk(session_uri, data) -> int                 # bytes written
query_resumable(session_uri) -> ResumableStatus
set_thumbnail(video_id, image_bytes) -> str           # thumbnail URL
revoke() -> None
refresh_access_token() -> None
```

`YouTubeApiError`: `kind` enum (`auth | token_refresh | permission | quota |
invalid_metadata | upload_interrupted | network | youtube_server |
thumbnail | unknown`) + sanitized `message`.

`FakeYouTubeClient`: in-package, selected via `SSF_YT_CLIENT=fake`. Scriptable
failure injection for tests. Selected by `SSF_YT_CLIENT=fake` or
`pytest --yt-client=fake`.

### 5. Upload state machine

| current     | event            | next        |
|-------------|------------------|-------------|
| `pending`   | worker picks up  | `uploading` |
| `uploading` | session done, 201 | `uploaded`  |
| `uploading` | chunk, resume    | `uploading` |
| `uploading` | non-retryable err| `failed`    |
| `uploading` | retryable err    | `pending`   |
| `uploading` | crash/recovery   | `pending`   |
| `failed`    | retry            | `pending`   |
| `uploaded`  | —               | — (terminal) |

Illegal transitions raise `ValueError`. Thumbnail is independent:
`none → pending → uploading → uploaded | failed`; thumbnail failure does not
revert video status.

### 6. Idempotency

Upload fingerprint = sha256 of (short_id, version, video checksum,
title, description, tags_json, category_id, privacy_status,
self_declared_made_for_kids). Access tokens NOT included.

On upload request:
1. Check `youtube_upload.fingerprint` UNIQUE constraint.
2. If exists + `status='uploaded'`: return existing `youtube_video_id`.
3. If exists + `status='failed'`: allow retry (pending transition).
4. If not exists: insert pending row, enqueue `youtube.upload` job.

### 7. Resumable upload strategy

1. `start_resumable_upload` → POST `https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable`
   with video metadata. Google returns `Location:` session URI.
2. Persist `resumable_uri` + `bytes_sent` + `total_bytes` in `youtube_upload`
   after start.
3. Upload chunks (multiples of 256 KiB, default 8 MiB chunk).
4. On each chunk completion: update `bytes_sent` in DB (crash-resilient).
5. On chunk failure: query `query_resumable` to get current server position,
   resume from `bytes_sent` or server position.
6. On 201 → extract `id` and `snippet.thumbnails.default.url`, store.

### 8. Thumbnail upload

After video upload completes:
1. Extract local thumbnail path from short's `meta.thumbnail.thumbnail_path`.
2. Enqueue `youtube.thumbnail` job (separate from `youtube.upload`).
3. Upload via `thumbnails.set` endpoint (requires `youtube.force-ssl` scope).
4. Store `thumbnail_status` independently.
5. Video stays `uploaded` if thumbnail fails; user can retry via
   `POST /youtube/uploads/{id}/retry-thumbnail`.

Note: custom thumbnails require a phone-verified channel. If the account is
not phone-verified, thumbnail upload will fail. This is recorded and surfaced
to the user.

### 9. Job types

- `youtube.upload` — `short_id` in input_data. Idempotency key
  `youtube:{upload_id}:video`. Registers UploadDeps in CompositeRunner.
- `youtube.thumbnail` — `upload_id` in input_data. Idempotency key
  `youtube:{upload_id}:thumbnail`.

### 10. API endpoints

| Method | Path | Notes |
|--------|------|-------|
| GET | `/youtube/status` | connection status, channel info, scopes |
| GET | `/youtube/connect` | 302 to Google (CSRF state in DB) |
| GET | `/youtube/callback` | exchange code, redirect to UI |
| POST | `/youtube/disconnect` | revoke tokens, wipe blob, mark disconnected |
| GET | `/youtube/channel` | channel metadata from YouTube API |
| POST | `/shorts/{id}/youtube/upload` | gated by `is_publishable()`; 409 if not publishable |
| GET | `/shorts/{id}/youtube/uploads` | all uploads for a short |
| GET | `/youtube/uploads/{id}` | single upload detail |
| POST | `/youtube/uploads/{id}/retry-thumbnail` | independent thumbnail retry |

No token, credential_blob, or access token anywhere in responses.

### 11. Frontend

- Settings page: YouTube card showing connected state, channel title + thumbnail,
  connect/disconnect button.
- Review page: Upload to YouTube button gated on backend `publishable` check
  (no duplicated frontend approval logic).
- After upload: YouTube video ID, Open-on-YouTube link, thumbnail status badge.

## Consequences

- `SSF_YT_CLIENT_ID`, `SSF_YT_CLIENT_SECRET`, `SSF_YT_REDIRECT_URI` added to
  settings; `SSF_YT_TOKEN_KEY` optional; `SSF_YT_CLIENT` (google|fake).
- Schema v6 migration: works on fresh DB and existing v5 schema.
- `youtube/` package: model, keystore, oauth, client, fake, service.
- `YouTubeConnectionRepository`, `YouTubeUploadRepository` in repos.
- `UploadRunner` + `youtube.upload` / `youtube.thumbnail` in CompositeRunner.
- 9 API routes + Pydantic schemas.
- `phase8_scenarios.py` E2E (real SQLite + migrations + FFmpeg artifacts,
  `FakeYouTubeClient`, labelled FAKE parts).
- No new `ShortStatus`; `completed` stays terminal.
