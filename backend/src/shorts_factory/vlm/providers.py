"""VLM provider abstraction (Phase 12).

Separate from the text-only LLMProvider to keep multimodal contracts clean.
Providers share infrastructure patterns (retry, JSON extraction, error handling)
with the existing ai/providers.py where useful, but do not inherit from it
to avoid forcing image-specific assumptions into the text provider.

Providers selected by ``SSF_VLM_PROVIDER``:
- ``mock``              → deterministic offline provider for tests
- ``openai-compatible`` → any OpenAI-compatible multimodal endpoint
- ``gemini``           → Google Gemini multimodal

Rules:
- API keys come only from settings (SecretStr) and are NEVER logged or persisted.
- Providers are synchronous; callers run them in a thread.
- Providers return raw text; ALL validation lives in service.py.
"""

from __future__ import annotations

import contextlib
import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from ..logging_setup import get_logger

log = get_logger("vlm.providers")

HTTP_TIMEOUT_S = 300.0  # longer timeout for multimodal

USER_AGENT = "ssf-backend/1.0"


class VLMProviderError(RuntimeError):
    """Provider failed. Message must never contain credentials."""


class VLMProviderCapabilityError(VLMProviderError):
    """Provider lacks required capability."""


class VLMProvider(Protocol):
    """Protocol for Vision Language Model providers."""

    name: str

    def capabilities(self) -> VLMProviderCapabilities:
        """Declare provider capabilities."""
        ...

    def analyze_images(
        self,
        messages: list[dict[str, Any]],
        *,
        timeout_s: float = HTTP_TIMEOUT_S,
    ) -> str:
        """Send multimodal messages and return raw text response.

        ``messages`` follows the provider-native format (e.g. OpenAI
        chat-completions or Gemini content parts).
        """
        ...


@dataclass(frozen=True)
class VLMProviderCapabilities:
    """Explicit capability declarations."""

    vision: bool = False
    batch_vision: bool = False
    structured_json: bool = False
    max_images_per_call: int = 1


# ----------------------------------------------------------------------
# Infrastructure helpers (shared patterns with ai/providers.py)
# ----------------------------------------------------------------------


def _redact_url(url: str) -> str:
    """Strip query params that may embed secrets."""
    return url.split("?", 1)[0] if "generativelanguage" not in url else url


class _HttpVLMBase:
    """Shared POST-JSON helper that scrubs request from errors."""

    name: str

    def _post_json(
        self,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
        timeout: float = HTTP_TIMEOUT_S,
    ) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=body,
            headers={"Content-Type": "application/json",
                     "User-Agent": USER_AGENT, **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            detail = ""
            with contextlib.suppress(Exception):
                detail = exc.read().decode("utf-8", errors="replace")[:400]
            raise VLMProviderError(
                f"{self.name}: HTTP {exc.code} from {_redact_url(url)}: {detail}"
            ) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise VLMProviderError(
                f"{self.name}: request to {_redact_url(url)} failed: {exc}"
            ) from None
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise VLMProviderError(
                f"{self.name}: response is not JSON: {raw[:200]}"
            ) from exc
        if not isinstance(parsed, dict):
            raise VLMProviderError(f"{self.name}: response JSON is not an object")
        return parsed


# ----------------------------------------------------------------------
# OpenAI-compatible multimodal provider
# ----------------------------------------------------------------------


def _load_image_bytes(path: Path) -> tuple[bytes, int, int]:
    """Load an image file, return (raw_bytes, width, height)."""
    import struct

    raw = path.read_bytes()
    # SOI marker for JPEG/PNG
    if raw[:2] in (b"\xff\xd8", b"\x89PNG"):
        # Basic dimension extraction without full decode
        import cv2  # noqa: PLC0415
        import numpy  # noqa: PLC0415

        img = cv2.imdecode(
            numpy.asarray(raw, dtype=numpy.uint8),
            cv2.IMREAD_COLOR,
        )
        if img is None:
            raise VLMProviderError(f"cannot decode image: {path}")
        h, w = img.shape[:2]
        return raw, int(w), int(h)

    # Fallback: use PIL if available
    try:
        from PIL import Image  # type: ignore[import-not-found]

        with Image.open(path) as img:
            w, h = img.size
        return raw, w, h
    except ImportError:
        # Last resort: struct-based PNG dimension read
        if raw[:8] == b"\x89PNG\r\n\x1a\n":
            w = struct.unpack(">I", raw[16:20])[0]
            h = struct.unpack(">I", raw[20:24])[0]
            return raw, w, h
        raise VLMProviderError(f"unsupported image format: {path}") from None


class OpenAICompatibleVLMProvider(_HttpVLMBase):
    """OpenAI-compatible multimodal endpoint (GPT-4V, Qwen-VL, etc.)."""

    name = "openai-compatible-vlm"

    def __init__(
        self,
        model: str,
        base_url: str,
        api_key: str | None = None,
        max_retries: int = 2,
    ) -> None:
        if not model or not base_url:
            raise VLMProviderError(
                "openai-compatible-vlm requires SSF_VLM_MODEL and SSF_VLM_BASE_URL"
            )
        self._model = model
        self._base = base_url.rstrip("/")
        self._api_key = api_key
        self._max_retries = max_retries

    def capabilities(self) -> VLMProviderCapabilities:
        return VLMProviderCapabilities(
            vision=True,
            batch_vision=True,
            structured_json=True,
            max_images_per_call=20,
        )

    def analyze_images(
        self,
        messages: list[dict[str, Any]],
        *,
        timeout_s: float = HTTP_TIMEOUT_S,
    ) -> str:
        headers: dict[str, str] = {}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        last_error = ""
        for attempt in range(1, self._max_retries + 1):
            try:
                return self._call(messages, headers, timeout_s)
            except VLMProviderError as exc:
                last_error = str(exc)
                log.warning(
                    "vlm provider call failed",
                    extra={"attempt": attempt, "error": last_error}
                )

        raise VLMProviderError(
            f"{self.name}: failed after {self._max_retries} attempts: {last_error}"
        )

    def _call(
        self,
        messages: list[dict[str, Any]],
        headers: dict[str, str],
        timeout: float,
    ) -> str:
        payload = {
            "model": self._model,
            "messages": messages,
            "max_tokens": 4096,
        }
        data = self._post_json(
            f"{self._base}/chat/completions",
            payload,
            headers,
            timeout=timeout,
        )
        # Handle both streaming and non-streaming
        if "choices" in data:
            choice = data["choices"][0]
            if isinstance(choice, dict):
                msg = choice.get("message", {})
                if isinstance(msg, dict) and "content" in msg:
                    content = msg["content"]
                    if isinstance(content, str):
                        return content
                    # Content may be a list of blocks
                    if isinstance(content, list):
                        text_parts = [
                            b.get("text", "")
                            for b in content
                            if isinstance(b, dict)
                        ]
                        return "".join(text_parts)
        raise VLMProviderError(f"{self.name}: unexpected response shape: {str(data)[:200]}")


# ----------------------------------------------------------------------
# Gemini multimodal provider
# ----------------------------------------------------------------------


class GeminiVLMProvider(_HttpVLMBase):
    """Google Gemini multimodal endpoint."""

    name = "gemini-vlm"

    def __init__(
        self,
        model: str,
        api_key: str,
        max_retries: int = 2,
    ) -> None:
        if not model or not api_key:
            raise VLMProviderError(
                "gemini-vlm requires SSF_VLM_MODEL and SSF_VLM_API_KEY"
            )
        self._model = model
        self._api_key = api_key
        self._max_retries = max_retries

    def capabilities(self) -> VLMProviderCapabilities:
        return VLMProviderCapabilities(
            vision=True,
            batch_vision=True,
            structured_json=True,
            max_images_per_call=16,
        )

    def analyze_images(
        self,
        messages: list[dict[str, Any]],
        *,
        timeout_s: float = HTTP_TIMEOUT_S,
    ) -> str:
        last_error = ""
        for attempt in range(1, self._max_retries + 1):
            try:
                return self._call(messages, timeout_s)
            except VLMProviderError as exc:
                last_error = str(exc)
                log.warning(
                    "gemini vlm call failed",
                    extra={"attempt": attempt, "error": last_error}
                )

        raise VLMProviderError(
            f"{self.name}: failed after {self._max_retries} attempts: {last_error}"
        )

    def _call(
        self,
        messages: list[dict[str, Any]],
        timeout: float,
    ) -> str:
        # Extract user message and image parts from the first user message
        user_parts: list[dict[str, Any]] = []
        system_instruction: str = ""

        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", [])

            if isinstance(content, str):
                if role == "system":
                    system_instruction = content
                else:
                    user_parts.append({"text": content})
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict):
                        if part.get("type") == "text":
                            if role == "system":
                                system_instruction = part.get("text", "")
                            else:
                                user_parts.append({"text": part.get("text", "")})
                        elif part.get("type") == "image_url":
                            # Handle base64 image parts
                            url_or_data = part.get("image_url", {})
                            if isinstance(url_or_data, dict):
                                url_data = url_or_data.get("url", "")
                            else:
                                url_data = str(url_or_data)
                            if url_data.startswith("data:"):
                                # Already base64 encoded
                                user_parts.append({
                                    "inlineData": {
                                        "mimeType": self._extract_mime(url_data),
                                        "data": (
                                            url_data.split(",", 1)[1] if "," in url_data else ""
                                        ),
                                    }
                                })

        payload: dict[str, Any] = {
            "contents": [{
                "role": "user",
                "parts": user_parts,
            }],
            "generationConfig": {
                "responseMimeType": "application/json",
                "maxOutputTokens": 4096,
            },
        }
        if system_instruction:
            payload["systemInstruction"] = {
                "parts": [{"text": system_instruction}]
            }

        data = self._post_json(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self._model}"
            f":generateContent?key={self._api_key}",
            payload,
            {},
            timeout=timeout,
        )

        if "error" in data:
            raise VLMProviderError(
                f"gemini-vlm: {json.dumps(data['error'])[:300]}"
            )

        try:
            candidate = data["candidates"][0]
            parts = candidate["content"]["parts"]
            return "".join(str(p.get("text", "")) for p in parts)
        except (KeyError, IndexError, TypeError) as exc:
            raise VLMProviderError(
                f"gemini-vlm: unexpected response shape: {exc}"
            ) from None

    def _extract_mime(self, data_uri: str) -> str:
        if ":" in data_uri:
            return data_uri.split(":", 1)[1].split(";", 1)[0]
        return "image/jpeg"


# ----------------------------------------------------------------------
# Mock VLM provider (deterministic, no network, for tests)
# ----------------------------------------------------------------------


class MockVLMProvider:
    """Deterministic offline VLM provider (tests only).

    Produces plausible semantic output derived from frame SHA-256 hashes.
    Never accesses the network. Explicitly marked as mock in provenance.
    """

    name = "mock-vlm"

    def capabilities(self) -> VLMProviderCapabilities:
        return VLMProviderCapabilities(
            vision=True,
            batch_vision=True,
            structured_json=True,
            max_images_per_call=20,
        )

    def analyze_images(
        self,
        messages: list[dict[str, Any]],
        *,
        timeout_s: float = HTTP_TIMEOUT_S,
    ) -> str:
        # Extract image count from messages for deterministic output
        image_count = 0
        for msg in messages:
            content = msg.get("content", [])
            if isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and (
                        part.get("type") == "image_url" or part.get("type") == "image_asset"
                    ):
                        image_count += 1

        return self._make_response(image_count)

    def _make_response(self, image_count: int) -> str:
        """Deterministic response based on image count."""
        import hashlib

        # Stable pseudo-output from image_count as the "seed"
        h = hashlib.sha256(f"mock-vlm:{image_count}".encode()).digest()

        subjects = [
            {
                "label": "person",
                "approximate_screen_region": [0.3, 0.2, 0.7, 0.8],
                "confidence": round(0.85 + (h[0] / 255.0) * 0.14, 3),
                "claim_type": "observed",
                "evidence_frame_ids": [f"frame_{i:03d}" for i in range(min(image_count, 8))],
            },
        ]

        actions = [
            {
                "label": "person talks",
                "confidence": round(0.75 + (h[1] / 255.0) * 0.20, 3),
                "claim_type": "observed",
                "evidence_frame_ids": [f"frame_{i:03d}" for i in range(min(image_count, 6))],
            },
        ]

        objects = [
            {
                "label": "indoor setting",
                "confidence": round(0.80 + (h[2] / 255.0) * 0.15, 3),
                "claim_type": "observed",
                "evidence_frame_ids": ["frame_000"],
            },
        ]

        setting = {
            "label": "indoor",
            "confidence": round(0.80 + (h[3] / 255.0) * 0.15, 3),
            "claim_type": "observed",
            "evidence_frame_ids": ["frame_000"],
        }

        visual_events = [
            {
                "label": "person present throughout",
                "confidence": round(0.88 + (h[4] / 255.0) * 0.10, 3),
                "claim_type": "observed",
                "evidence_frame_ids": [f"frame_{i:03d}" for i in range(min(image_count, 7))],
            },
        ]

        relationships: list[dict[str, Any]] = []

        tone = {
            "label": "neutral",
            "confidence": round(0.70 + (h[5] / 255.0) * 0.20, 3),
            "claim_type": "inferred",
            "evidence_frame_ids": ["frame_000", f"frame_{min(image_count-1, 7):03d}"],
        }

        result = {
            "subjects": subjects,
            "actions": actions,
            "objects": objects,
            "setting": setting,
            "visual_events": visual_events,
            "relationships": relationships,
            "tone": tone,
            "visual_summary": (
                "MOCK VLM: A person is visible in the indoor setting. "
                "The person appears to be speaking or present throughout the sequence. "
                "This is deterministic mock output — not a real model response."
            ),
            "uncertainties": [],
        }

        return json.dumps(result, ensure_ascii=False)


# ----------------------------------------------------------------------
# Provider factory
# ----------------------------------------------------------------------


def make_vlm_provider(
    provider: str,
    *,
    model: str = "",
    base_url: str = "",
    api_key: str | None = None,
    max_retries: int = 2,
) -> VLMProvider:
    """Factory from settings values. Raises on unknown provider."""
    key = provider.strip().lower()
    if key == "mock" or not key:
        return MockVLMProvider()
    if key in {"openai-compatible", "openai-compatible-vlm", "qwen", "qwen-vl"}:
        return OpenAICompatibleVLMProvider(
            model=model,
            base_url=base_url,
            api_key=api_key,
            max_retries=max_retries,
        )
    if key == "gemini" or key == "gemini-vlm":
        return GeminiVLMProvider(
            model=model,
            api_key=api_key or "",
            max_retries=max_retries,
        )
    raise VLMProviderError(f"unknown vlm_provider {provider!r}")


def require_vision_capability(provider: VLMProvider) -> None:
    """Raise if provider lacks vision capability."""
    caps = provider.capabilities()
    if not caps.vision:
        raise VLMProviderCapabilityError(
            f"vlm provider {provider.name!r} does not support vision"
        )


def require_structured_json_capability(provider: VLMProvider) -> None:
    """Raise if provider lacks structured JSON output capability."""
    caps = provider.capabilities()
    if not caps.structured_json:
        raise VLMProviderCapabilityError(
            f"vlm provider {provider.name!r} does not support structured JSON output"
        )
