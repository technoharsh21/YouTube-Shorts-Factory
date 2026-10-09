# Phase Report — AI Metadata & Real YouTube Publishing (2026-10-09)

Audit follow-up M3 (no AI-generated publishing metadata) and M4 (fake-only
YouTube path not honestly surfaced). Constraints honored: Qwen + Piper +
FFmpeg pipeline untouched, no Gemini runtime provider, no new AI provider,
no unrelated refactoring.

## 1. AI-generated metadata (new)

- **Prompt**: `ai/prompts/youtube-metadata/generate-v1.md` (id
  `youtube-metadata-generate` v1). Hard rules: describe ONLY the short's
  own narration + transcript; never invent plot, people, or claims.
- **Generator** (`ai/metadata.py`): consumes `NarrationScript.full_text` +
  the candidate transcript excerpt via the existing `make_provider()`
  abstraction (same Qwen gateway as narration). Output JSON is
  schema-validated (`MetadataDraftModel`), length-clamped to YouTube's
  real limits (title 100, description 5000, ≤15 tags ≤30 chars, cleaned
  lowercase), and carries provenance (provider/model/prompt id+version).
  A provider failure or unparseable answer is a **failed job with the
  reason stored** — never a fabricated placeholder. Empty narration →
  explicit refusal ("refusing to invent it") before any provider call.
- **Job type `metadata`** (`pipeline/shorts.py::_h_metadata`): a sidecar —
  never touches the short's status machine. Runs **only after approval**
  (server-side review check), stores result in `short.meta` keys
  `title`/`description`/`tags` — exactly what the existing upload/schedule
  routes already read as defaults — plus `meta.metadata` provenance
  (state: queued/generated/manual/error).
- **API** (`api/routes.py`):
  - `GET /shorts/{id}/metadata` — stored text + state + job_state.
  - `POST /shorts/{id}/metadata/generate` — 202 + job id; 409 if not
    approved, 409 if no AI provider configured, 409 on duplicate while a
    generation is active (queue idempotency key `metadata:{short_id}`).
  - `PUT /shorts/{id}/metadata` — human review/edit; mirrors YouTube's
    limits server-side (422 otherwise); flips state to `manual`.
  - **Approval hook**: a successful `review/approve` auto-queues one
    generation (skipped when AI provider unset or human text exists;
    never fails the approval).
- **UI** (`shorts/[id]/client.tsx`): "YouTube metadata" card in the
  Publish panel — AI draft prefilled (polls while queued), editable
  title/description/tags, Save = human-approved text the uploader uses,
  provenance line (`AI draft (provider / model) — review before
  publishing` vs `Edited here — publishing uses this text`).

## 2. Real YouTube publishing (verified, honest)

Inspection result: the real implementation already existed and is complete
(`youtube/client.py` GoogleYouTubeClient — official OAuth endpoints with
`access_type=offline&prompt=consent`, resumable uploads, thumbnails,
`videos.update` scheduling, `videos.list` verification; encrypted token
keystore; privacy defaults to **private**; opt-in real smoke test). No
rebuild needed. What was missing and is now added:

- **`client_mode` in `GET /youtube/status`** — every consumer can now tell
  `fake` (in-package simulator, nothing reaches YouTube) from `google`
  (real Data API) instead of trusting a bare "connected".
- **UI badges** — `/youtube` shows `Real YouTube API` vs
  `Fake simulator (nothing uploads)`; the short page shows an explicit
  simulator-mode warning under the Publish panel.
- **OAuth error hardening** (`youtube/oauth.py`): an HTTP error from the
  token endpoint could echo submitted values; every credential-shaped form
  field value (≥8 chars) is now scrubbed from the error message before it
  can reach a log, redirect URL, or API response. Existing guarantees kept:
  tokens never in responses, `_safe_reason` URL sanitization, redirect
  errors percent-encoded ≤100 chars.
- **Scheduling**: implementation supports it (`publish_at` via
  `videos.update`, verified locally against the fake client incl.
  conflict/cancel/publish-verification paths, Phase 9 suite). NOT proven
  against the real API in this session — no credentials configured. Do not
  claim real-world scheduling until the opt-in smoke run is done with real
  `SSF_YT_*` values.

## 3. Tests — 29 new (`tests/test_yt_metadata.py`)

Generator: success + provenance, clamp/tag-cleaning, empty-narration
refusal (provider never called), retry-then-fail (never fabricates),
provider-error mapping, meta-fragment shape.
Handler: approved→persisted draft, unapproved refusal, no-narration
refusal, no-provider failure, error-state persistence.
API: none-state, 409 unapproved, 409 no-provider, 202 + duplicate-409 +
exactly-one-active-job, approval-hook enqueue (and skip when provider is
none), PUT edit → manual + persistence, 422 matrix (blank/long title,
long description, tag count/length, empty body), upload defaults from
stored edited metadata incl. **private-by-default** assertion,
`client_mode` surface.
Real-Google-client OAuth failures (network mocked, production client
under test): echo-secret never in error message + kind `auth`,
refresh failure kind `token_refresh`, network kind `network`.
Opt-in `test_phase8_real_smoke.py` extended: after upload it now
independently re-checks `videos.list` and asserts the video is PRIVATE.

OAuth-failure / upload-failure / retry coverage already existed
(state replay, unknown state, token-leak assertions, resumable resume
after chunk failure, crash recovery from persisted URI, checksum mismatch,
quota/permission classification) — verified, not duplicated.

## Real-vs-mocked honesty

- **Real**: AI metadata generation ran end-to-end against the live Qwen
  gateway through the production worker + API (approved short
  `f65c359f…` → job → generated title/description/tags; UI editor verified
  in browser). PUT edit + duplicate 409 verified live. `/youtube/status`
  live-verified reporting `client_mode: fake`.
- **Mocked**: everything else YouTube-related — the fake simulator client
  in tests (upload/schedule/retry flows) and monkeypatched HTTP for the
  real-client OAuth error tests.
- **NOT tested against real YouTube API this session**: no
  `SSF_YT_CLIENT_ID/SECRET/TOKEN_KEY` exist in `.env`
  (`SSF_YT_CLIENT=fake`), so no real upload, consent flow, or scheduling
  could be exercised. The path exists, is unit/fake-verified, and is
  guarded by the opt-in smoke test
  (`SSF_REAL_YT_SMOKE=1 SSF_YT_CLIENT=google … pytest
  tests/test_phase8_real_smoke.py -v -s`) which performs a real PRIVATE
  upload, verifies via `videos.list`, and cleans up. Nothing was published
  publicly — at any point.

## Gates (fresh, 2026-10-09)

- pytest: **1,168 passed, 5 skipped** (29 new in `test_yt_metadata.py`)
- `ruff check src tests`: All checks passed
- `mypy src --strict`: no issues (139 files)
- `tsc --noEmit` + `pnpm web:build`: clean
- Live browser: metadata card (AI draft state, prefilled fields,
  Generate/Save), simulator warning on short page, Client badge on
  `/youtube`
