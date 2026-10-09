"""Provider CONNECTIVITY health checks (audit H1 follow-up).

Every behavior that matters here is about honesty:
- configured ≠ reachable: health stays ``unknown`` until a real check runs;
- the check is a real completion through the provider factory (faked at
  the transport boundary here, against the REAL gateway in the opt-in E2E);
- failure summaries are safe (never a credential) and carry the category;
- duplicate concurrent checks are refused (409), not queued;
- results live in the shared SQLite store, not per-process memory.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from shorts_factory.ai import healthcheck
from shorts_factory.ai.providers import ProviderError
from shorts_factory.config import Settings

# ── helpers ──────────────────────────────────────────────────────────────────


class _FakeProvider:
    name = "qwen"

    def __init__(self, *, error: Exception | None = None,
                 block: threading.Event | None = None) -> None:
        self._error = error
        self._block = block
        self.calls = 0

    def complete(self, system: str, user: str) -> str:
        self.calls += 1
        if self._block is not None:
            self._block.wait(5.0)
        if self._error is not None:
            raise self._error
        return '{"ok": true}'


def _make_settings(root: Path, **overrides: Any) -> Settings:
    base: dict[str, Any] = dict(
        _env_file=None,
        app_env="test",
        db_path=root / "db" / "hc.db",
        media_root=root / "media",
        temp_dir=root / "tmp",
        ai_provider="qwen",
        ai_model="qwen-test",
        ai_base_url="https://gateway.example.com/openai/v1",
        tts_provider="mock",
        yt_client="fake",
    )
    base.update(overrides)
    return Settings(**base)


def _app(root: Path, **overrides: Any) -> TestClient:
    from shorts_factory.api.main import create_app
    return TestClient(create_app(_make_settings(root, **overrides)))


def _patch_provider(monkeypatch, fake: _FakeProvider) -> None:
    monkeypatch.setattr(
        healthcheck, "make_provider",
        lambda provider, **kw: fake)


# ── unknown initial state ────────────────────────────────────────────────────


def test_no_check_on_record_is_unknown(tmp_path: Path) -> None:
    """Configured provider must show up with health=unknown (never absent,
    never green) until an explicit check produces a result."""
    with _app(tmp_path) as client:
        health = client.get("/ai/health").json()
        assert health[0] == {
            "provider": "qwen", "health": "unknown", "is_healthy": False,
            "is_degraded": False, "is_unavailable": False,
            "error": None, "checked_at": None, "latency_ms": None,
        }
        dash = client.get("/dashboard").json()
        assert dash["ai_health"][0]["health"] == "unknown"
        assert dash["ai_health"][0]["checked_at"] is None
        provs = client.get("/ai/providers").json()
        assert provs[0]["health"] == "unknown"


def test_missing_configuration_has_nothing_to_check(tmp_path: Path) -> None:
    """ai_provider=none: nothing listed, check refused with 409."""
    with _app(tmp_path, ai_provider="none") as client:
        assert client.get("/ai/health").json() == []
        assert client.get("/dashboard").json()["ai_health"] == []
        r = client.post("/ai/health-check", json={"provider": "qwen"})
        assert r.status_code == 409
        # And it stays unknown-shaped, not fabricated.
        assert client.get("/ai/health").json() == []


def test_incomplete_gateway_config_is_unhealthy(tmp_path: Path) -> None:
    """Provider selected but base URL missing: the real factory rejects it —
    reported as unhealthy (cannot be reachable), not as healthy-configured."""
    with _app(tmp_path, ai_base_url="") as client:
        r = client.post("/ai/health-check", json={"provider": "qwen"})
        assert r.status_code == 200
        assert r.json()["health"] == "unhealthy"
        assert "SSF_AI_BASE_URL" in r.json()["error"]


# ── successful check ─────────────────────────────────────────────────────────


def test_successful_check_reports_healthy_everywhere(
        tmp_path: Path, monkeypatch) -> None:
    fake = _FakeProvider()
    _patch_provider(monkeypatch, fake)
    with _app(tmp_path) as client:
        r = client.post("/ai/health-check", json={"provider": "qwen"})
        assert r.status_code == 200
        body = r.json()
        assert body["health"] == "healthy" and body["is_healthy"] is True
        assert body["error"] is None
        assert body["checked_at"]  # persisted timestamp
        assert body["latency_ms"] is not None
        assert fake.calls == 1
        # Every surface agrees (shared store, not process memory).
        assert client.get("/ai/health").json()[0]["health"] == "healthy"
        assert client.get("/dashboard").json()["ai_health"][0][
            "health"] == "healthy"
        assert client.get("/ai/providers").json()[0]["health"] == "healthy"


def test_check_uses_configured_gateway_auth(
        tmp_path: Path, monkeypatch) -> None:
    """The check must go through the SAME factory + auth as the pipeline."""
    seen: dict[str, Any] = {}

    def spy(provider: str, **kw: Any) -> _FakeProvider:
        seen["provider"] = provider
        seen.update(kw)
        return _FakeProvider()

    monkeypatch.setattr(healthcheck, "make_provider", spy)
    with _app(tmp_path, ai_api_key="sk-live-key-123") as client:
        r = client.post("/ai/health-check", json={"provider": "qwen"})
        assert r.status_code == 200
        # Key passed to the factory but never echoed by any endpoint.
        assert "sk-live-key-123" not in r.text
        assert "sk-live-key-123" not in client.get("/dashboard").text
    assert seen["provider"] == "qwen"
    assert seen["model"] == "qwen-test"
    assert seen["base_url"] == "https://gateway.example.com/openai/v1"
    assert seen["api_key"] == "sk-live-key-123"


# ── failures ─────────────────────────────────────────────────────────────────


def test_connection_failure_is_unhealthy_with_safe_error(
        tmp_path: Path, monkeypatch) -> None:
    _patch_provider(monkeypatch, _FakeProvider(error=ProviderError(
        "openai-compatible: request to https://gateway.example.com"
        "/openai/v1/chat/completions failed: [Errno 111] Connection refused")))
    with _app(tmp_path) as client:
        body = client.post("/ai/health-check",
                           json={"provider": "qwen"}).json()
        assert body["health"] == "unhealthy"
        assert "Connection refused" in body["error"]
        dash = client.get("/dashboard").json()["ai_health"][0]
        assert dash["health"] == "unhealthy"
        assert "Connection refused" in dash["error"]


def test_auth_failure_is_unhealthy(tmp_path: Path, monkeypatch) -> None:
    _patch_provider(monkeypatch, _FakeProvider(error=ProviderError(
        "openai-compatible: HTTP 401 from https://gateway.example.com"
        "/openai/v1/chat/completions: {\"error\":\"unauthorized\"}")))
    with _app(tmp_path) as client:
        body = client.post("/ai/health-check",
                           json={"provider": "qwen"}).json()
        assert body["health"] == "unhealthy"
        assert "401" in body["error"]


def test_error_summary_never_contains_credentials(
        tmp_path: Path, monkeypatch) -> None:
    """Even if a provider error DID leak a key shape, the stored summary is
    suppressed before it can reach any API surface."""
    _patch_provider(monkeypatch, _FakeProvider(error=ProviderError(
        "openai-compatible: request failed with Authorization: Bearer "
        "sk-super-secret-value")))
    with _app(tmp_path) as client:
        body = client.post("/ai/health-check",
                           json={"provider": "qwen"}).json()
        assert body["health"] == "unhealthy"
        assert "sk-super-secret-value" not in body["error"]
        assert "sk-super-secret-value" not in client.get(
            "/dashboard").text


def test_timeout_counts_as_unhealthy(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(healthcheck, "HEALTH_CHECK_TIMEOUT_S", 0.3)
    block = threading.Event()  # released only after the check gives up
    _patch_provider(monkeypatch, _FakeProvider(block=block))
    with _app(tmp_path) as client:
        r = client.post("/ai/health-check", json={"provider": "qwen"})
        assert r.status_code == 200
        assert r.json()["health"] == "unhealthy"
        assert "timed out" in r.json()["error"]
    block.set()


# ── duplicate prevention ─────────────────────────────────────────────────────


def test_concurrent_duplicate_check_is_refused(
        tmp_path: Path, monkeypatch) -> None:
    gate = threading.Event()
    _patch_provider(monkeypatch, _FakeProvider(block=gate))
    with _app(tmp_path) as client:
        results: list[int] = []
        t = threading.Thread(
            target=lambda: results.append(
                client.post("/ai/health-check",
                            json={"provider": "qwen"}).status_code))
        t.start()
        time.sleep(0.3)  # let the first check enter the gateway call
        dup = client.post("/ai/health-check", json={"provider": "qwen"})
        gate.set()
        t.join(10.0)
        assert dup.status_code == 409
        assert "already running" in dup.json()["detail"]
        assert results == [200]
        # After completion a new check is allowed again.
        assert client.post("/ai/health-check",
                           json={"provider": "qwen"}).status_code == 200


def test_check_for_unconfigured_provider_name_is_refused(
        tmp_path: Path, monkeypatch) -> None:
    _patch_provider(monkeypatch, _FakeProvider())
    with _app(tmp_path) as client:
        assert client.post("/ai/health-check",
                           json={"provider": "gemini"}).status_code == 409
        assert client.post("/ai/health-check",
                           json={"provider": ""}).status_code == 409
        # And nothing was probed or stored.
        assert client.get("/ai/health").json()[0]["health"] == "unknown"
