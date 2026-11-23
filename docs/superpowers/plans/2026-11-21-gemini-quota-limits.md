# Gemini Quota Limits Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep Gemini generation requests within 15 RPM, 250,000 TPM, and 500 RPD for the configured model.

**Architecture:** Add a SQLite-backed, cross-process quota ledger keyed by API-key fingerprint and model. Before generation requests, reserve estimated input tokens plus the configured output cap and wait until all rolling limits permit the request; retain daily request accounting across process restarts. Expose the three quota values as validated settings and wire them into the Gemini provider.

**Tech Stack:** Python 3.12, sqlite3, Pydantic Settings, stdlib urllib.

**Spec:** User-provided Gemini model limits: 15 requests/minute, 250,000 tokens/minute, 500 requests/day.

## Global Constraints

- Never log or persist the Gemini API key; use only a one-way fingerprint to scope quota records.
- Enforce aggregate limits across API/worker processes and restarts via SQLite transactions.
- Fail closed on quota-ledger errors rather than send unthrottled requests.
- State token accounting is conservative estimation; actual provider tokenization may differ.
- Do not change or stage the developer's existing staged changes.

## Review Focus

- Concurrent callers across processes racing at the minute/day boundary: serialize reservations transactionally.
- Process restart or clock-window rollover: persist daily usage and prune expired rolling-minute records.
- Different Gemini keys/models sharing the local DB: isolate quota buckets by key fingerprint and model.
- Large input or output reservation exceeding TPM alone: reject clearly instead of waiting forever.
- API/network failures after reservation: preserve request quota accounting because provider may have received it.

---

### Task 1: Implement durable quota ledger

**Files:**
- Create: `backend/src/shorts_factory/ai/quota.py`
- Test: `backend/tests/test_ai_quota.py`

**Interfaces:**
- Produces `GeminiQuotaLimiter(db_path, rpm, tpm, rpd).acquire(model, api_key, estimated_tokens)`.

- [x] Test rolling RPM, TPM, RPD, independent model/key buckets, and over-limit reservation behavior with temporary SQLite databases and a controllable clock.
- [x] Implement transaction-serialized SQLite reservations; key records by SHA-256 of API key and model, never storing the raw key.
- [x] Run `pytest backend/tests/test_ai_quota.py -q`.

### Task 2: Configure and apply Gemini quota limits

**Files:**
- Modify: `backend/src/shorts_factory/config.py`
- Modify: `backend/src/shorts_factory/ai/providers.py`
- Test: `backend/tests/test_ai_quota.py`

**Interfaces:**
- Settings: `ai_gemini_rpm=15`, `ai_gemini_tpm=250000`, `ai_gemini_rpd=500`; persisted DB path derived from configured application database path.
- Gemini generation requests reserve estimated prompt tokens plus a bounded output allowance before sending.

- [x] Test that Gemini generation calls reserve quota and non-Gemini providers remain unaffected.
- [x] Wire validated limits into `GeminiProvider`; reserve on every retry.
- [x] Run targeted tests and backend lint/syntax checks available in the project.

### Task 3: Verify existing work remains intact

**Files:**
- No source files.

- [x] Run `git diff --check` and inspect `git status --short` plus `git diff --cached --stat`.
- [x] Confirm existing staged changes are unchanged and new implementation remains unstaged.
