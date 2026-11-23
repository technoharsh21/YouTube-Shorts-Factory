from __future__ import annotations

from email.message import Message
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError

import pytest

from shorts_factory.ai.providers import GeminiProvider, make_provider
from shorts_factory.ai.quota import GeminiQuotaLimiter


class Clock:
    def __init__(self, now: float = 1_700_000_000.0) -> None:
        self.now = now

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def limiter(path: Path, clock: Clock, *, rpm: int = 15, tpm: int = 250_000,
            rpd: int = 500) -> GeminiQuotaLimiter:
    return GeminiQuotaLimiter(path, rpm=rpm, tpm=tpm, rpd=rpd,
                              time_fn=clock.time, sleep_fn=clock.sleep)


def test_waits_for_rolling_request_limit(tmp_path: Path) -> None:
    clock = Clock()
    quota = limiter(tmp_path / "quota.db", clock, rpm=2)
    for _ in range(2):
        quota.acquire("gemini-test", "secret", 10)

    quota.acquire("gemini-test", "secret", 10)

    assert clock.now == pytest.approx(1_700_000_060.0)


def test_waits_for_token_limit_and_rejects_impossible_reservation(tmp_path: Path) -> None:
    clock = Clock()
    quota = limiter(tmp_path / "quota.db", clock, rpm=10, tpm=100)
    quota.acquire("gemini-test", "secret", 60)
    quota.acquire("gemini-test", "secret", 60)
    assert clock.now == pytest.approx(1_700_000_060.0)
    with pytest.raises(ValueError, match="exceeds TPM"):
        quota.acquire("gemini-test", "secret", 101)


def test_daily_quota_survives_restart_and_isolated_by_key_and_model(tmp_path: Path) -> None:
    clock = Clock()
    path = tmp_path / "quota.db"
    quota = limiter(path, clock, rpm=1000, rpd=1)
    quota.acquire("model-a", "secret-a", 1)

    restarted = limiter(path, clock, rpm=1000, rpd=1)
    restarted.acquire("model-a", "secret-b", 1)
    restarted.acquire("model-b", "secret-a", 1)
    restarted.acquire("model-a", "secret-a", 1)

    assert clock.now == pytest.approx(1_700_086_400.0)


def test_quota_records_never_store_api_key(tmp_path: Path) -> None:
    path = tmp_path / "quota.db"
    quota = limiter(path, Clock())
    quota.acquire("model-a", "sensitive-api-key", 1)

    assert b"sensitive-api-key" not in path.read_bytes()


def test_gemini_generation_reserves_limit_plus_output_cap(tmp_path: Path) -> None:
    provider = GeminiProvider("gemini-test", "key", quota_db_path=tmp_path / "quota.db")
    reservations: list[tuple[str, str, int]] = []
    provider._quota.acquire = lambda model, api_key, tokens: reservations.append(
        (model, api_key, tokens)
    )  # type: ignore[method-assign]

    def post_json(url, payload, headers, *, timeout_s=120.0, before_attempt=None):
        assert payload["generationConfig"]["maxOutputTokens"] == 8192
        assert before_attempt is not None
        before_attempt()
        return {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}

    provider._post_json = post_json  # type: ignore[method-assign]
    assert provider.complete("system", "prompt") == "ok"
    assert reservations[0][:2] == ("gemini-test", "key")
    assert reservations[0][2] >= 8192


def test_factory_uses_configured_gemini_quotas(monkeypatch, tmp_path: Path) -> None:
    from shorts_factory.config import Settings

    settings = Settings(
        db_path=tmp_path / "factory.sqlite3",
        ai_gemini_rpm=7,
        ai_gemini_tpm=123_000,
        ai_gemini_rpd=321,
    )
    monkeypatch.setattr("shorts_factory.config.get_settings", lambda: settings)
    provider = make_provider("gemini", model="gemini-test", api_key="key")

    assert isinstance(provider, GeminiProvider)
    assert provider._quota.db_path == tmp_path / "gemini_quota.sqlite3"
    assert (provider._quota.rpm, provider._quota.tpm, provider._quota.rpd) == (
        7,
        123_000,
        321,
    )


def test_each_http_retry_reserves_again(monkeypatch, tmp_path: Path) -> None:
    provider = GeminiProvider("gemini-test", "key", quota_db_path=tmp_path / "quota.db")
    network_attempts = 0
    reservations = 0

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'{"ok":true}'

    def open_url(_request, timeout):
        nonlocal network_attempts
        network_attempts += 1
        if network_attempts == 1:
            raise HTTPError(
                "https://example.test", 503, "retry", Message(), BytesIO(b"")
            )
        return Response()

    def reserve():
        nonlocal reservations
        reservations += 1

    monkeypatch.setattr("shorts_factory.ai.providers.urllib.request.urlopen", open_url)
    monkeypatch.setattr("shorts_factory.ai.providers.time.sleep", lambda _seconds: None)

    assert provider._post_json("https://example.test", {}, {}, before_attempt=reserve) == {
        "ok": True
    }
    assert reservations == 2
