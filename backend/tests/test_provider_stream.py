"""Streaming SSE behaviour of OpenAICompatibleProvider (Phase 4A).

The provider streams ``chat/completions`` and concatenates deltas; these
tests stub ``urlopen`` — no network.
"""
from __future__ import annotations

import io
import json
import urllib.error
from typing import Any

import pytest

from shorts_factory.ai import providers as prov
from shorts_factory.ai.providers import OpenAICompatibleProvider, ProviderError


class _FakeResponse:
    def __init__(self, lines: list[bytes]) -> None:
        self._lines = lines

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def __iter__(self) -> Any:
        yield from self._lines


def _sse(*contents: str, done: bool = True) -> list[bytes]:
    lines = [b": ping\n"]  # keep-alive comment must be ignored
    for c in contents:
        chunk = {"choices": [{"index": 0,
                              "delta": {"content": c},
                              "finish_reason": None}]}
        lines.append(f"data: {json.dumps(chunk)}\n".encode())
    usage = {"choices": [], "usage": {"total_tokens": 5}}
    lines.append(f"data: {json.dumps(usage)}\n".encode())
    if done:
        lines.append(b"data: [DONE]\n")
    return lines


def _capture(monkeypatch, lines: list[bytes]) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    def fake_urlopen(req, timeout=None):  # type: ignore[no-untyped-def]
        captured["body"] = json.loads(req.data.decode())
        captured["headers"] = dict(req.headers.items())
        captured["url"] = req.full_url
        return _FakeResponse(lines)

    monkeypatch.setattr(prov.urllib.request, "urlopen", fake_urlopen)
    return captured


P = OpenAICompatibleProvider(model="m", base_url="https://gw.test/v1",
                             api_key="sk-secret")


class TestStreamCompletion:
    def test_aggregates_deltas(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        _capture(monkeypatch, _sse("Hel", "lo", " world"))
        assert P.complete("s", "u") == "Hello world"

    def test_payload_and_headers(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        cap = _capture(monkeypatch, _sse("ok"))
        P.complete("s", "u")
        assert cap["url"] == "https://gw.test/v1/chat/completions"
        assert cap["body"]["stream"] is True
        assert cap["body"]["response_format"] == {"type": "json_object"}
        headers = {k.lower(): v for k, v in cap["headers"].items()}
        assert headers["authorization"] == "Bearer sk-secret"
        assert headers["accept"] == "text/event-stream"
        assert headers["user-agent"] == prov.USER_AGENT

    def test_malformed_event_raises(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        _capture(monkeypatch, [b"data: {not json\n"])
        with pytest.raises(ProviderError, match="malformed SSE"):
            P.complete("s", "u")

    def test_empty_content_raises(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        _capture(monkeypatch, _sse())
        with pytest.raises(ProviderError, match="empty"):
            P.complete("s", "u")

    def test_http_error_redacted(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        def boom(req, timeout=None):  # type: ignore[no-untyped-def]
            raise urllib.error.HTTPError(
                req.full_url, 404, "Not Found", {},  # type: ignore[arg-type]
                io.BytesIO(b'{"message":"model not found"}'))

        monkeypatch.setattr(prov.urllib.request, "urlopen", boom)
        with pytest.raises(ProviderError) as excinfo:
            P.complete("s", "u")
        msg = str(excinfo.value)
        assert "HTTP 404" in msg and "model not found" in msg
        assert "sk-secret" not in msg

    def test_url_error_sanitized(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        def boom(req, timeout=None):  # type: ignore[no-untyped-def]
            raise urllib.error.URLError("connection reset")

        monkeypatch.setattr(prov.urllib.request, "urlopen", boom)
        with pytest.raises(ProviderError, match="request to") as excinfo:
            P.complete("s", "u")
        assert "sk-secret" not in str(excinfo.value)
