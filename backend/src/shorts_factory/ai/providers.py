"""LLM provider abstraction (no vendor SDKs — stdlib urllib only).

Providers are selected by ``SSF_AI_PROVIDER``:

- ``none``               → no provider (evaluation stage records the gap)
- ``mock``               → deterministic offline provider for tests/e2e
- ``ollama``             → local Ollama ``/api/chat`` (format=json)
- ``openai-compatible``  → any OpenAI-compatible endpoint (Webelight/Qwen
                           gateway, vLLM, llama.cpp server, …)
- ``gemini``             → Google Generative Language API (JSON mode)

Rules:
- API keys come only from settings (``SecretStr``) and are NEVER logged,
  included in exceptions, or persisted.
- Providers are synchronous; callers run them in a thread.
- Providers return raw text; ALL validation lives in ``evaluation.py``.
"""

from __future__ import annotations

import base64
import contextlib
import json
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Protocol

from ..logging_setup import get_logger

log = get_logger("ai.providers")

HTTP_TIMEOUT_S = 120.0

USER_AGENT = "ssf-backend/1.0"


class ProviderError(RuntimeError):
    """Provider failed. Message must never contain credentials."""


class LLMProvider(Protocol):
    name: str

    def complete(self, system: str, user: str) -> str:
        """One-shot JSON-oriented completion. Returns raw text."""
        ...


class _HttpProviderBase:
    """Shared POST-JSON helper that scrubs the request from errors."""

    def _post_json(
        self,
        url: str,
        payload: dict[str, object],
        headers: dict[str, str],
        *,
        timeout_s: float = HTTP_TIMEOUT_S,
        before_attempt: Callable[[], None] | None = None,
    ) -> dict[str, object]:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=body,
            headers={"Content-Type": "application/json",
                     "User-Agent": USER_AGENT, **headers})
        raw = ""
        max_attempts = 4
        for attempt in range(max_attempts):
            try:
                if before_attempt is not None:
                    before_attempt()
                with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                    break
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 500, 502, 503, 504) and attempt < max_attempts - 1:
                    delay = (attempt + 1) * 3.0 + random.uniform(0.5, 1.5)
                    log.warning(
                        "%s: HTTP %s received, retrying in %.1fs (attempt %d/%d)",
                        self.name, exc.code, delay, attempt + 1, max_attempts)
                    time.sleep(delay)
                    continue
                detail = ""
                with contextlib.suppress(Exception):
                    detail = exc.read().decode("utf-8", errors="replace")[:400]
                safe_url = _redact_url(url)
                raise ProviderError(
                    f"{self.name}: HTTP {exc.code} from {safe_url}: {detail}") from None
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if attempt < max_attempts - 1:
                    delay = (attempt + 1) * 2.0
                    time.sleep(delay)
                    continue
                safe_url = _redact_url(url)
                raise ProviderError(
                    f"{self.name}: request to {safe_url} failed: {exc}") from None
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ProviderError(
                f"{self.name}: response is not JSON: {raw[:200]}") from exc
        if not isinstance(parsed, dict):
            raise ProviderError(f"{self.name}: response JSON is not an object")
        return parsed

    name: str


def _redact_url(url: str) -> str:
    """Strip query params (Gemini embeds ?key=… in the URL)."""
    return url.split("?", 1)[0] if "generativelanguage" in url else url


class OllamaProvider(_HttpProviderBase):
    name = "ollama"

    def __init__(self, model: str, base_url: str = "http://127.0.0.1:11434") -> None:
        if not model:
            raise ProviderError("ollama provider requires SSF_AI_MODEL")
        self._model = model
        self._base = base_url.rstrip("/")

    def complete(self, system: str, user: str) -> str:
        data = self._post_json(
            f"{self._base}/api/chat",
            {
                "model": self._model,
                "format": "json",
                "stream": False,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            headers={},
        )
        msg = data.get("message")
        if not isinstance(msg, dict) or "content" not in msg:
            raise ProviderError("ollama: missing message.content in response")
        return str(msg["content"])


class OpenAICompatibleProvider(_HttpProviderBase):
    """OpenAI chat-completions wire format (Qwen/Webelight gateway, vLLM…)."""

    name = "openai-compatible"

    def __init__(self, model: str, base_url: str,
                 api_key: str | None = None) -> None:
        if not model or not base_url:
            raise ProviderError(
                "openai-compatible provider requires SSF_AI_MODEL and SSF_AI_BASE_URL")
        self._model = model
        self._base = base_url.rstrip("/")
        self._api_key = api_key

    def complete(self, system: str, user: str) -> str:
        headers: dict[str, str] = {}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return self._stream_completion(
            f"{self._base}/chat/completions",
            {
                "model": self._model,
                "response_format": {"type": "json_object"},
                # Streamed SSE: some gateways implement the non-streaming
                # chat/completions path unreliably upstream while streaming
                # works; accumulating deltas is wire-compatible either way.
                "stream": True,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            headers=headers,
        )

    def _stream_completion(self, url: str, payload: dict[str, object],
                           headers: dict[str, str]) -> str:
        """POST a streaming chat request and concatenate delta content."""
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=body,
            headers={"Content-Type": "application/json",
                     "Accept": "text/event-stream",
                     "User-Agent": USER_AGENT, **headers})
        chunks: list[str] = []
        try:
            with urllib.request.urlopen(
                    req, timeout=HTTP_TIMEOUT_S) as resp:
                for raw_line in resp:
                    line = raw_line.decode("utf-8",
                                           errors="replace").strip()
                    if not line or line.startswith(":") \
                            or not line.startswith("data:"):
                        continue  # keep-alive pings / non-SSE noise
                    data = line[len("data:"):].strip()
                    if data == "[DONE]":
                        break
                    try:
                        event = json.loads(data)
                    except json.JSONDecodeError:
                        raise ProviderError(
                            "openai-compatible: malformed SSE event") from None
                    event_choices = event.get("choices")
                    if not isinstance(event_choices, list):
                        continue
                    for choice in event_choices:
                        if not isinstance(choice, dict):
                            continue
                        delta = choice.get("delta")
                        if isinstance(delta, dict) \
                                and isinstance(delta.get("content"), str):
                            chunks.append(delta["content"])
        except urllib.error.HTTPError as exc:
            # Same redaction rules as _post_json: never echo headers, strip
            # key-bearing URLs.
            detail = ""
            with contextlib.suppress(Exception):
                detail = exc.read().decode("utf-8",
                                           errors="replace")[:400]
            raise ProviderError(
                f"{self.name}: HTTP {exc.code} from {_redact_url(url)}: "
                f"{detail}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ProviderError(
                f"{self.name}: request to {_redact_url(url)} failed: "
                f"{exc}") from None
        text = "".join(chunks)
        if not text.strip():
            raise ProviderError(
                "openai-compatible: streamed content is empty")
        return text


class GeminiProvider(_HttpProviderBase):
    name = "gemini"

    _API = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(
        self,
        model: str,
        api_key: str,
        *,
        quota_db_path: Path | None = None,
        quota_rpm: int = 15,
        quota_tpm: int = 250_000,
        quota_rpd: int = 500,
    ) -> None:
        if not model or not api_key:
            raise ProviderError("gemini provider requires SSF_AI_MODEL and SSF_AI_API_KEY")
        self._model = model
        self._api_key = api_key
        from .quota import GeminiQuotaLimiter

        self._quota = GeminiQuotaLimiter(
            quota_db_path or Path.cwd() / "storage" / "gemini_quota.sqlite3",
            rpm=quota_rpm,
            tpm=quota_tpm,
            rpd=quota_rpd,
        )

    def complete(self, system: str, user: str) -> str:
        return self._complete(system, user, None)

    def complete_audio(self, system: str, user: str, audio: bytes) -> str:
        return self._complete(system, user, audio)

    def complete_audio_file(self, system: str, user: str, file_uri: str) -> str:
        return self._complete(system, user, None, file_uri=file_uri)

    @contextlib.contextmanager
    def uploaded_audio(self, path: Path) -> Iterator[str]:
        """Upload a WAV to Gemini Files and delete it after use."""
        size = path.stat().st_size
        if size <= 0 or size > 2_000_000_000:
            raise ProviderError("gemini: audio file is empty or exceeds the file limit")
        headers = {"x-goog-api-key": self._api_key, "Content-Type": "application/json",
                   "X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
                   "X-Goog-Upload-Header-Content-Length": str(size),
                   "X-Goog-Upload-Header-Content-Type": "audio/wav"}
        req = urllib.request.Request(
            "https://generativelanguage.googleapis.com/upload/v1beta/files",
            data=b'{"file":{"display_name":"shorts-discovery-audio"}}', headers=headers,
        )
        name: str | None = None
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as response:
                upload_url = response.headers.get("X-Goog-Upload-URL", "")
            parsed = urllib.parse.urlsplit(upload_url)
            if (parsed.scheme != "https" or not parsed.hostname
                    or not parsed.hostname.endswith(".googleapis.com")):
                raise ProviderError("gemini: invalid file upload endpoint")
            with path.open("rb") as audio:
                upload = urllib.request.Request(upload_url, data=audio, headers={
                    "Content-Length": str(size), "Content-Type": "audio/wav",
                    "X-Goog-Upload-Offset": "0", "X-Goog-Upload-Command": "upload, finalize",
                }, method="POST")
                with urllib.request.urlopen(upload, timeout=600) as response:
                    doc = json.load(response)
            file = doc.get("file", {}) if isinstance(doc, dict) else {}
            if not isinstance(file, dict):
                raise ProviderError("gemini: invalid file upload response")
            uploaded_name = file.get("name")
            if (isinstance(uploaded_name, str)
                    and re.fullmatch(r"files/[A-Za-z0-9_-]+", uploaded_name)):
                name = uploaded_name
            uri = file.get("uri")
            if not name or not isinstance(uri, str) or not uri:
                raise ProviderError("gemini: invalid file upload response")
            for _ in range(60):
                if file.get("state") in (None, "ACTIVE"):
                    break
                if file.get("state") != "PROCESSING":
                    raise ProviderError("gemini: audio file processing failed")
                time.sleep(1)
                poll = urllib.request.Request(
                    f"https://generativelanguage.googleapis.com/v1beta/{name}",
                    headers={"x-goog-api-key": self._api_key},
                )
                with urllib.request.urlopen(poll, timeout=HTTP_TIMEOUT_S) as response:
                    file = json.load(response)
            else:
                raise ProviderError("gemini: audio file processing timed out")
            yield str(uri)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise ProviderError(
                f"gemini: audio file upload failed ({type(exc).__name__})") from None
        finally:
            if name:
                delete = urllib.request.Request(
                    f"https://generativelanguage.googleapis.com/v1beta/{name}",
                    headers={"x-goog-api-key": self._api_key}, method="DELETE",
                )
                try:
                    with urllib.request.urlopen(delete, timeout=30):
                        pass
                except (urllib.error.URLError, OSError):
                    log.warning("gemini: could not delete uploaded audio file")

    def count_audio_file_tokens(self, user: str, file_uri: str) -> int:
        data = self._post_json(
            f"{self._API}/{self._model}:countTokens?key={self._api_key}",
            {"contents": [{"parts": [{"text": user},
                                      {"file_data": {"mime_type": "audio/wav",
                                                     "file_uri": file_uri}}]}]},
            headers={},
            before_attempt=lambda: self._quota.acquire(self._model, self._api_key, 1),
        )
        count = data.get("totalTokens")
        if not isinstance(count, int) or count < 0:
            raise ProviderError("gemini: invalid token count")
        return count

    def _complete(self, system: str, user: str, audio: bytes | None,
                  *, file_uri: str | None = None) -> str:
        parts: list[dict[str, Any]] = [{"text": user}]
        if audio is not None:
            parts.append({"inline_data": {"mime_type": "audio/wav",
                                          "data": base64.b64encode(audio).decode("ascii")}})
        if file_uri is not None:
            parts.append({"file_data": {"mime_type": "audio/wav", "file_uri": file_uri}})
        input_tokens = len((system + user).encode("utf-8"))
        if audio is not None:
            input_tokens += (len(audio) + 1023) // 1024
        if file_uri is not None:
            input_tokens = max(input_tokens, self.count_audio_file_tokens(user, file_uri))
        estimated_tokens = input_tokens + 8192
        data = self._post_json(
            f"{self._API}/{self._model}:generateContent?key={self._api_key}",
            {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "maxOutputTokens": 8192,
                },
            },
            headers={}, timeout_s=600.0 if file_uri else HTTP_TIMEOUT_S,
            before_attempt=lambda: self._quota.acquire(
                self._model, self._api_key, estimated_tokens
            ),
        )
        # Key never appears in raised errors — _post_json redacts this URL.
        if "error" in data:
            raise ProviderError(f"gemini: {json.dumps(data['error'])[:300]}")
        try:
            data_any: Any = data
            cand = data_any["candidates"][0]
            parts = cand["content"]["parts"]
            return "".join(str(p.get("text", "")) for p in parts)
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"gemini: unexpected response shape: {exc}") from None


class MockProvider:
    """Deterministic offline provider (tests + documented real e2e).

    Understands ONLY the evaluation prompt shape produced by
    ``evaluation.py`` (a JSON payload listing candidate_ids) and returns
    plausible-but-mock scores derived from a stable hash of each
    candidate_id — never random. Marked ``mock`` everywhere it lands.
    """

    name = "mock"

    def complete(self, system: str, user: str) -> str:
        import hashlib
        import re

        if "voiceover narration" in system:
            return self._narration(user)
        if "DirectorPlan" in system:
            return self._director(user)

        # Parse only the structured payload (after the "Candidates:"
        # marker), not the whole prompt — the schema sample in the prompt
        # body also contains candidate-looking text.
        marker = user.rfind("Candidates:")
        scope = user[marker:] if marker != -1 else user
        ids = re.findall(r'"candidate_id"\s*:\s*"([^"]+)"', scope)
        ids = [i for i in ids if "<" not in i]
        if not ids:
            # Not an evaluation payload — return an empty valid batch shape
            # so malformed prompts fail loudly in validation, not here.
            return json.dumps({"evaluations": [], "notes": "mock: no candidates"})
        evals = []
        for cid in sorted(set(ids)):
            h = hashlib.sha256(cid.encode("utf-8")).digest()
            base = h[0] / 255.0  # stable pseudo-score in 0..1
            evals.append({
                "candidate_id": cid,
                "relevance_score": round(0.3 + 0.5 * base, 3),
                "content_type_scores": {"interesting": round(0.2 + 0.6 * base, 3)},
                "hook_strength": round(0.2 + 0.6 * (h[1] / 255.0), 3),
                "visual_interest": None,  # mock has no visual access
                "context_completeness": round(0.4 + 0.4 * (h[2] / 255.0), 3),
                "novelty": round(0.1 + 0.5 * (h[3] / 255.0), 3),
                "narration_fit": round(0.3 + 0.4 * (h[4] / 255.0), 3),
                "reasoning": f"mock evaluation for {cid} (deterministic hash)",
                "evidence_notes": "MOCK PROVIDER — no real model was called.",
                "recommendation": "worth_test" if base > 0.4 else "weak",
                "confidence": 0.5,
            })
        return json.dumps({
            "evaluations": evals,
            "notes": "generated by MockProvider — not a real model response",
        })

    #: Fixed deterministic lines (role, text) — placeholder copy, honest
    #: about being mock; never claims to describe unseen visuals.
    _NARRATION_LINES: tuple[tuple[str, str], ...] = (
        ("hook", "This moment holds one idea worth your full attention."),
        ("context", "In this clip, the speakers build the point step by step."),
        ("commentary", "What matters is not the detail but how the point is framed."),
        ("payoff", "The final seconds land the takeaway, so watch the ending closely."),
    )

    def _narration(self, user: str) -> str:
        """Deterministic mock narration honouring the payload's max_words."""
        marker = user.rfind("Candidate moment (data):")
        scope = user[marker:] if marker != -1 else user
        brace = scope.find("{")
        payload: dict[str, Any] = {}
        if brace != -1:
            try:
                payload = json.loads(scope[brace:])
            except json.JSONDecodeError:
                payload = {}
        candidate = payload.get("candidate", {}) if isinstance(payload, dict) else {}
        cid = str(candidate.get("candidate_id", ""))
        if not cid or "<" in cid:
            return json.dumps(
                {"candidate_id": "", "segments": [], "notes": "mock: no candidate"})
        max_words = int(candidate.get("max_words", 40) or 40)
        segments: list[dict[str, Any]] = []
        used = 0
        for i, (role, text) in enumerate(self._NARRATION_LINES, start=1):
            words = len(text.split())
            if segments and used + words > max_words:
                break
            segments.append({"segment_id": f"m{i}", "role": role, "text": text})
            used += words
        return json.dumps({
            "candidate_id": cid,
            "segments": segments,
            "notes": "MOCK PROVIDER — placeholder narration, no real model was called.",
        })


    #: Deterministic editorial beats (purpose, rationale) — placeholder copy,
    #: honest about being mock. Shot boundaries come from the REAL candidate
    #: window in the prompt; the mock never invents footage outside it.
    _DIRECTOR_BEATS: tuple[tuple[str, str], ...] = (
        ("hook", "Open on the strongest image inside the candidate window."),
        ("action", "Stay on the action while the point develops."),
        ("payoff", "Close on the moment that reframes the setup."),
    )

    def _director(self, user: str) -> str:
        """Deterministic mock DirectorPlan over the real candidate window."""
        import re

        marker = user.rfind(
            "Candidate moment with transcript and signals (data):")
        scope = user[marker:] if marker != -1 else user
        cid_m = re.search(r'"candidate_id"\s*:\s*"([^"]+)"', scope)
        start_m = re.search(r'"start_s"\s*:\s*(-?\d+(?:\.\d+)?)', scope)
        end_m = re.search(r'"end_s"\s*:\s*(-?\d+(?:\.\d+)?)', scope)
        if not (cid_m and start_m and end_m):
            return json.dumps(
                {"notes": "mock: no candidate window — cannot plan shots"})
        cid = cid_m.group(1)
        start, end = float(start_m.group(1)), float(end_m.group(1))
        if end <= start or "<" in cid:
            return json.dumps(
                {"notes": "mock: candidate window invalid — cannot plan shots"})

        n = len(self._DIRECTOR_BEATS)
        step = (end - start) / n
        shots: list[dict[str, Any]] = []
        for i, (purpose, why) in enumerate(self._DIRECTOR_BEATS):
            stop = end if i == n - 1 else start + (i + 1) * step
            shots.append({
                "shot_id": f"m{i + 1}",
                "source_start_s": round(start + i * step, 3),
                "source_end_s": round(stop, 3),
                "purpose": purpose,
                "narration_segment_id": f"m{i + 1}",
                "emphasis": "none",
                "transition_out": "",
                # Sharp full-bleed framing: the mock has no tracking data, so
                # it never claims a subject-aware crop.
                "crop_strategy": "full_bleed",
                "punch_in_scale": 1.0,
                "rationale": why,
            })
        total = round(sum(
            s["source_end_s"] - s["source_start_s"] for s in shots), 3)
        return json.dumps({
            "hook": "This moment hides one detail that changes how the rest reads.",
            "story_arc": "Set the moment, hold on the action, land the reframing.",
            "payoff": "The quiet detail at the end reframes everything before it.",
            "ending": "Hold on it a second longer than feels comfortable.",
            "shots": shots,
            "caption_plan": [
                {"segment_id": f"m{i + 1}", "display_grouping": "",
                 "position": "lower-middle", "emphasis": "none"}
                for i in range(n)
            ],
            "narration_aligned": True,
            "default_crop": "full_bleed",
            "planned_duration_s": total,
            "notes": "MOCK PROVIDER — placeholder edit, no real model was called.",
        })


def make_provider(
    provider: str,
    *,
    model: str = "",
    base_url: str = "",
    api_key: str | None = None,
    quota_db_path: Path | None = None,
    quota_rpm: int | None = None,
    quota_tpm: int | None = None,
    quota_rpd: int | None = None,
) -> LLMProvider | None:
    """Factory from settings values. Returns None for ``none``."""
    key = provider.strip().lower()
    if key == "none" or not key:
        return None
    if key == "mock":
        return MockProvider()
    if key == "ollama":
        return OllamaProvider(model=model, base_url=base_url or "http://127.0.0.1:11434")
    if key in {"openai-compatible", "qwen", "webelight"}:
        return OpenAICompatibleProvider(model=model, base_url=base_url, api_key=api_key)
    if key == "gemini":
        if None in (quota_db_path, quota_rpm, quota_tpm, quota_rpd):
            from ..config import get_settings

            settings = get_settings()
            quota_db_path = quota_db_path or settings.resolved_db_path().with_name(
                "gemini_quota.sqlite3"
            )
            quota_rpm = quota_rpm or settings.ai_gemini_rpm
            quota_tpm = quota_tpm or settings.ai_gemini_tpm
            quota_rpd = quota_rpd or settings.ai_gemini_rpd
        return GeminiProvider(
            model=model,
            api_key=api_key or "",
            quota_db_path=quota_db_path,
            quota_rpm=quota_rpm or 15,
            quota_tpm=quota_tpm or 250_000,
            quota_rpd=quota_rpd or 500,
        )
    raise ProviderError(f"unknown ai_provider {provider!r}")
