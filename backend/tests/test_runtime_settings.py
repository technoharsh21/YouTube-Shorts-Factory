"""Tests for encrypted runtime settings store, API routes, and per-provider keys."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.settings_store import apply_db_overrides


def _make_test_client(tmp_path: Path) -> tuple[TestClient, Settings, Database]:
    db_path = tmp_path / "test.db"
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        db_path=db_path,
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )
    app = create_app(settings)
    client = TestClient(app)
    client.__enter__()
    db = Database(db_path)
    return client, settings, db


def test_defaults_match_updated_config(tmp_path: Path) -> None:
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.ai_provider == "gemini"
    assert s.ai_model == "gemini-flash-lite-latest"
    assert s.captions_enabled is True
    assert s.thumbnails_enabled is True
    assert s.narration_words_per_minute == 170.0
    assert s.tts_provider == "chatterbox"


def test_settings_get_put_reset_and_secret_masking(tmp_path: Path) -> None:
    client, settings, db = _make_test_client(tmp_path)
    try:
        res = client.get("/settings")
        assert res.status_code == 200
        body = res.json()
        assert body["values"]["ai_provider"] == "gemini"
        assert "gemini" in body["ai_models"]
        assert body["secrets"]["ai_gemini_api_key"]["configured"] is False

        # Save Gemini key and model
        put = client.put(
            "/settings",
            json={
                "values": {
                    "ai_provider": "gemini",
                    "ai_model": "gemini-2.5-flash",
                    "narration_words_per_minute": 180.0,
                },
                "secrets": {
                    "ai_gemini_api_key": "fake-gem-key-12345678",
                },
            },
        )
        assert put.status_code == 200
        updated = put.json()
        assert updated["values"]["ai_model"] == "gemini-2.5-flash"
        assert updated["values"]["narration_words_per_minute"] == 180.0
        # Secrets are masked, never returned raw
        assert updated["secrets"]["ai_gemini_api_key"]["configured"] is True
        assert updated["secrets"]["ai_gemini_api_key"]["masked"] == "••••5678"
        assert updated["secrets"]["ai_gemini_api_key"]["source"] == "db"
        assert "fake-gem-key-12345678" not in put.text

        # Live settings object is updated immediately with active provider key
        assert settings.ai_model == "gemini-2.5-flash"
        assert settings.ai_api_key is not None
        assert settings.ai_api_key.get_secret_value() == "fake-gem-key-12345678"

        # Fresh Settings instance (e.g. worker process) picks up DB overrides
        worker_settings = Settings(
            _env_file=None,  # type: ignore[call-arg]
            db_path=tmp_path / "test.db",
            media_root=tmp_path / "media",
            temp_dir=tmp_path / "tmp",
        )
        apply_db_overrides(worker_settings, db)
        assert worker_settings.ai_provider == "gemini"
        assert worker_settings.ai_model == "gemini-2.5-flash"
        assert worker_settings.ai_api_key is not None
        assert worker_settings.ai_api_key.get_secret_value() == "fake-gem-key-12345678"

        # Reset selected key
        reset = client.post("/settings/reset", json={"keys": ["ai_provider", "ai_model"]})
        assert reset.status_code == 200
        assert settings.ai_provider == "gemini"
        assert settings.ai_model == "gemini-flash-lite-latest"
    finally:
        client.__exit__(None, None, None)


def test_settings_rejects_bootstrap_and_invalid_values(tmp_path: Path) -> None:
    client, _, _ = _make_test_client(tmp_path)
    try:
        r1 = client.put("/settings", json={"values": {"db_path": "/tmp/evil.db"}})
        assert r1.status_code == 422

        r2 = client.put("/settings", json={"values": {"narration_words_per_minute": -5}})
        assert r2.status_code == 422

        r3 = client.put("/settings", json={"values": {"ai_model_rpm": {"gemini-2.5-flash": 0}}})
        assert r3.status_code == 422
    finally:
        client.__exit__(None, None, None)


def test_per_model_rpm_and_parallel_settings(tmp_path: Path) -> None:
    from shorts_factory.ai.providers import make_provider

    client, settings, _ = _make_test_client(tmp_path)
    try:
        res = client.put(
            "/settings",
            json={
                "values": {
                    "ai_provider": "gemini",
                    "ai_model": "gemini-2.5-flash",
                    "ai_max_parallel_calls": 6,
                    "ai_model_rpm": {
                        "gemini-flash-lite-latest": 20,
                        "gemini-2.5-flash": 42,
                    },
                }
            },
        )
        assert res.status_code == 200
        assert settings.ai_max_parallel_calls == 6
        assert settings.rpm_for_model("gemini", "gemini-2.5-flash") == 42
        assert settings.rpm_for_model("gemini", "gemini-flash-lite-latest") == 20
        assert settings.rpm_for_model("gemini", "unknown-model") == settings.ai_gemini_rpm

        prov = make_provider(
            "gemini",
            model="gemini-2.5-flash",
            api_key="test-key",
            quota_db_path=tmp_path / "quota.sqlite3",
            quota_rpm=settings.rpm_for_model("gemini", "gemini-2.5-flash"),
        )
        assert prov is not None
        assert getattr(prov, "_quota").rpm == 42
    finally:
        client.__exit__(None, None, None)
