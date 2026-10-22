"""Config validation tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from shorts_factory.config import Settings


def make(**kwargs) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_defaults() -> None:
    s = make()
    assert s.app_env == "development"
    assert s.ai_provider == "none"
    assert s.job_default_max_attempts == 3
    assert s.api_port == 8750


@pytest.mark.parametrize("empty", ["", "  ", None])
def test_empty_optional_paths_are_unset_instead_of_current_directory(empty) -> None:
    settings = make(whisper_model_dir=empty, piper_config=empty,
                    piper_model=empty, watermark_path=empty)
    assert settings.whisper_model_dir is None
    assert settings.piper_config is None
    assert settings.piper_model is None
    assert settings.watermark_path is None


def test_log_level_uppercased() -> None:
    assert make(log_level="debug").log_level == "DEBUG"


def test_log_level_rejects_garbage() -> None:
    with pytest.raises(ValidationError):
        make(log_level="loud")


def test_poll_interval_must_be_positive() -> None:
    with pytest.raises(ValidationError):
        make(worker_poll_interval_s=0)


def test_port_bounds() -> None:
    with pytest.raises(ValidationError):
        make(api_port=0)
    with pytest.raises(ValidationError):
        make(api_port=70000)


def test_env_prefix_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SSF_API_PORT", "9111")
    assert make().api_port == 9111


def test_api_key_is_secret() -> None:
    s = make(ai_api_key="sk-top-secret")
    assert s.ai_api_key is not None
    assert "top-secret" not in str(s.ai_api_key)
    assert s.ai_api_key.get_secret_value() == "sk-top-secret"


def test_relative_paths_resolve_against_cwd() -> None:
    s = make(db_path=Path("a/b.db"))
    assert s.resolved_db_path() == Path.cwd() / "a" / "b.db"


def test_absolute_paths_kept(tmp_path: Path) -> None:
    s = make(media_root=tmp_path / "media")
    assert s.resolved_media_root() == tmp_path / "media"
