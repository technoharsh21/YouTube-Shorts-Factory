# Phase 4A Report — Real LLM Narration Validation

**Date**: 2026-10-05 (host clock; Phase 4 docs dated 2026-10-07)
**Scope**: production-path validation only — no architecture changes, no Phase 5 work.
**Verifiers**: pytest 260 ✓ (1 skipped) | ruff ✓ | mypy strict 54 files ✓ | tsc ✓ | real e2e REAL LLM + REAL piper ✓

---

## 1. Objective

Prove the Phase 4 chain works with a **real LLM** in production configuration:
Phase 3 selected candidate → REAL LLM narration → validation → deterministic
timing → REAL Piper → audio composition → vertical render → ffprobe.

## 2. Configuration used (sanitized — no secret values anywhere)

| Item | Value |
|---|---|
| Provider | `openai-compatible` (existing abstraction, `make_provider`) |
| Model (requested) | `coder` (gateway-resolved backend: `qwen-3.8-flash-next`) |
| Base URL | `https://ai-gateway-api.webelight.co.in/openai/v1` |
| Credentials | configured: **yes** (env-injected `SSF_AI_API_KEY`; value never printed/logged/persisted) |
| TTS | REAL piper 1.8.0, `en_US-lessac-medium`, CPU |
| Evaluator (Phase 3 candidate ranking) | MOCK provider (unchanged, honestly labelled — 4A scope is narration) |

The base URL was set via `SSF_AI_BASE_URL` env — no provider endpoint is
hard-coded in source.

## 3. Provider smoke test (through the existing abstraction)

`make_provider("openai-compatible", model="coder", base_url=…, api_key=…)`
→ tiny JSON ask → valid JSON parsed, no secret in error or output paths.

```
SMOKE OK 4.5s len=32
parsed: {'ok': True, 'greeting': 'hi'}
```

Timeout: shared `HTTP_TIMEOUT_S = 120 s` socket timeout; narration retry
budget stays `ai_max_retries=2` (3 provider calls max).

## 4. Integration corrections made (STEP 18 allowance — small, justified)

Discovery found the gateway sits behind Cloudflare and its non-streaming
chat-completions path fails upstream. Two minimal fixes, both config-neutral
and generic (no Webelight-specific code):

1. **User-Agent header** on all provider HTTP requests
   (`USER_AGENT = "ssf-backend/1.0"` in `_HttpProviderBase._post_json`).
   Without it the CDN rejects Python-urllib's default UA:
   `HTTP 403 … error code: 1010`.
2. **Streaming SSE in `OpenAICompatibleProvider`** — request
   `"stream": true` and concatenate `choices[].delta.content` until
   `[DONE]`. The gateway's non-streaming path returns HTTP 500
   (`"Something went wrong!"`) for the available model while streaming works;
   delta aggregation is wire-compatible with any OpenAI-style server.
   Error redaction (no headers, stripped URLs) preserved on the streaming
   path.

No new provider classes, no temp HTTP clients, no MockProvider fallback
anywhere. New unit coverage: `backend/tests/test_provider_stream.py`
(6 tests: aggregation, payload/headers incl. UA + Bearer, malformed event,
empty content, HTTP 404 redaction, URL error sanitization).

## 5. Test media + candidate (existing Phase 2/3 pipeline)

40 s synthetic clip (testsrc2 320×240 video; audio = real piper speech —
5-sentence pipeline script, looped). Ingested (SHA-256) → REAL faster-whisper
analysis (12 transcript segments; intro sentence repeats 3×) → candidate run
(mock evaluator; requirements: count=3, 8–20 s band, topic "synthetic media",
tone witty, custom instruction, exclusions) → 1 candidate (honest shortage,
range 0.0–39.98 s).

## 6. Real narration run

Worker: real `ssf-worker` subprocess, `SSF_AI_PROVIDER=openai-compatible`.
Short chain wall **74.8 s**. Per stage (from job started/finished):

| Stage | Wall |
|---|---|
| narrate (REAL LLM) | 19.5 s |
| time | 0.01 s |
| tts (REAL piper) | 4.6 s |
| compose | 0.14 s |
| render (CRF18 slow) | 49.9 s |
| validate | 0.27 s |

Narration succeeded on **attempt 1** (no retries). Provenance recorded:
`origin=generated, provider=openai-compatible, model=coder,
prompt=moment-narration/generate v1`.

## 7. Narration artifact (generated script, abridged metadata shown)

5 segments (hook/context/commentary/payoff/ending), 109 words, `full_text`
invariant holds, `estimated_duration_s` 35.621 ≤ window 39.98 s,
`language=en`, `tone=witty`, all timing fields computed by the pipeline.
Full text quoted in §17 table context below.

## 8. Narration quality — 10 dimensions (honest assessment)

See §17 PASS/FAIL table (identical dimensions).

## 9. Prompt adherence audit

| Rule | Result |
|---|---|
| No timestamps in text | ✓ regex found none |
| Evidence vs inference vs uncertainty | ✓ claims grounded — "loops the same intro over and over" matches transcript (intro segment repeats 3×); no visual claims |
| `max_words` respected | ✓ 109 ≤ 127 (= ceil(40 s × 190 wpm)) |
| 2–6 segments with defined roles | ✓ 5 segments, canonical role progression |
| Tone (`witty`) | ✓ ("Existential crisis sold separately.", "Bold. I respect the confidence.") |
| Language `en` | ✓ |
| Content-type/topic ("synthetic media") | ✓ subject throughout |
| Custom instruction (say it's a synthetic demo) | ✓ first sentence: "This video is a synthetic demo." |
| Exclusions (politics, personal data) | ✓ neither appears |
| candidate_id business validation | ✓ passed attempt 1 |

No violations → no prompt changes made (spec: only prompt changes for clear
repeatable issues — none observed).

## 10. Validator behaviour

Nothing to catch on this run (attempt 1 was schema- and business-valid).
The negative path was exercised for real in §15 (provider error → bounded
retries → sanitized failure), and unit tests cover schema/business rejection
with error-carrying retries.

## 11. Timing

| Segment | Start | End | Words | wpm |
|---|---|---|---|---|
| s1 hook | 0.000 | 7.263 | 23 | 190 |
| s2 context | 7.563 | 15.458 | 25 | 190 |
| s3 commentary | 15.758 | 23.337 | 24 | 190 |
| s4 payoff | 23.637 | 31.216 | 24 | 190 |
| s5 ending | 31.516 | 35.621 | 13 | 190 |

Start ≥ 0 ✓, end ≤ window ✓, ordered ✓, **reproducible from word counts ✓**
(recomputed with `apply_timing` — identical schedules). Total 109 words,
est 35.6 s vs window 40.0 s, rate = ceiling 190 wpm (gap-first tightening
insufficient at 150 wpm; ceiling path exercised for real).

## 12. TTS

REAL piper, no MockTTS. `tts_fingerprint=414ca0db…` persisted; WAV generated
in 4.6 s.

## 13. Audio composition

REAL FFmpeg mix at configured volumes (source 0.06 / narration 1.0),
`audio_fingerprint=3a460ebf…`.

## 14. Render

No visual/encoder changes. `render_fingerprint=524457d9…`,
output `short_df307cca….mp4` (19,049,147 B).

## 15. ffprobe verification

```
video 1080x1920 @30/1 h264 yuv420p
audio aac @48000 Hz
duration 40.000000 s | faststart ✓ (moov before mdat)
validate stage → completed
```

## 16. Provenance chain

source sha256 → candidate id/range → run requirements fingerprint →
narration (provider/model/prompt/version/fingerprint, attempts=1) →
tts/audio/render fingerprints → validation result. Verified the real
provider + model are recorded; **no secret values** in worker logs, DB rows,
narration JSON or job outputs (byte-scanned with the actual key).

## 17. Artifact reuse (re-request of completed short)

Re-enqueued the completed short's chain: new jobs were reuse-guarded and the
real worker drained all six stages as `{"reused": true}` with matching
fingerprints. Enqueue-join latency ~10 ms; **zero new artifact files**;
narration fingerprint and output_path unchanged; short stayed `completed`.
(First run 74.8 s vs re-request: no LLM/TTS/mix/render work at all.)
Note: narration itself is per-short by design — a *new* short re-asks the
LLM (non-deterministic); cross-short artifact reuse stays fingerprint-keyed
(verified with deterministic mock in Phase 4).

## 18. Real provider failure test (invalid model)

`SSF_AI_MODEL=no-such-model-xyz` on a fresh short, real worker, valid key:
failed in **4.2 s** — exactly **3** provider attempts (max_retries=2), error
persisted sanitized:

```
no valid narration after 3 attempt(s): provider error: openai-compatible:
HTTP 404 from https://ai-gateway-api.webelight.co.in/openai/v1/chat/completions:
{"status":"Error","code":404,"message":"model not found"}
```

No corrupted/partial artifacts (zero new files), short cleanly `failed`, no
secret in error or logs. Config lives only in that worker's env — nothing to
restore; real credentials untouched.

## 19. Qualitative PASS/FAIL table (narration produced by real LLM)

| Dimension | Verdict | Notes |
|---|---|---|
| Relevance | **PASS** | Commentary mirrors the clip's actual pipeline content |
| Hook | **PASS** | Self-referential, curiosity-driving opener |
| Originality | **PASS** | Original phrasing; no source dialogue quoted |
| Factual honesty | **PASS** | All claims traceable to transcript/candidate data |
| Unsupported claims | **PASS** | "Loops the same intro" verified against repeating transcript; no invented visuals |
| Tone adherence | **PASS** | Consistently witty |
| Duration fit | **PASS** | 109 words/35.6 s vs 40 s window — needed ceiling 190 wpm (word budget allowed it) |
| Timing | **PASS** | Ordered, in-window, reproducible from word counts |
| TTS | **PASS** | Real piper WAV synthesized, inspected, fingerprinted |
| Render | **PASS** | ffprobe-verified reference spec |

No dimension poor; prompt unchanged (nothing repeatable to fix).

## 20. Regression suite (after provider change)

pytest **260 passed, 1 skipped** (6 new streaming-provider tests) | ruff
clean | mypy strict 54 files clean | tsc clean | `git diff --check` clean.

## 21. Conclusion

**REAL LLM TEST: PASSED.** The Phase 4 pipeline produces a validated 9:16
short with real-LLM narration end-to-end, first attempt, honest provenance,
idempotent reuse and sanitized bounded failure. Two generic HTTP integration
fixes were required (CDN User-Agent; streaming SSE) with regression tests.
Phase 4 was fully covered by existing tests; no Phase 4 behaviour changed.
