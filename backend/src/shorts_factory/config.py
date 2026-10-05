"""Typed, validated application configuration.

All settings come from environment variables (prefix ``SSF_``) or a local
``.env`` file. Secrets (AI tokens) must never be hard-coded; they are typed as
``SecretStr`` so accidental logging exposes only a mask.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["development", "test", "production"]


class Settings(BaseSettings):
    """Application settings. Environment variables win over .env defaults."""

    model_config = SettingsConfigDict(
        env_prefix="SSF_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Application
    app_env: AppEnv = "development"
    log_level: str = "INFO"

    # Storage
    db_path: Path = Path("storage/shorts_factory.db")
    media_root: Path = Path("storage/media")
    temp_dir: Path = Path("storage/tmp")

    # AI provider (interfaces only in Phase 1; no provider is invoked yet)
    ai_provider: str = "none"  # none|qwen|gemini|ollama|openai-compatible
    ai_model: str = ""
    ai_base_url: str = ""
    ai_api_key: SecretStr | None = None

    # Worker / concurrency
    worker_id: str = "worker-local-1"
    worker_poll_interval_s: float = Field(default=1.0, gt=0)
    worker_max_concurrency: int = Field(default=1, ge=1, le=16)
    job_default_max_attempts: int = Field(default=3, ge=1, le=10)

    # API
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8750, ge=1, le=65535)

    @field_validator("log_level")
    @classmethod
    def _upper_log_level(cls, v: str) -> str:
        upper = v.upper()
        if upper not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"invalid log_level: {v!r}")
        return upper

    def resolved_db_path(self) -> Path:
        return self.db_path if self.db_path.is_absolute() else Path.cwd() / self.db_path

    def resolved_media_root(self) -> Path:
        return self.media_root if self.media_root.is_absolute() else Path.cwd() / self.media_root

    def resolved_temp_dir(self) -> Path:
        return self.temp_dir if self.temp_dir.is_absolute() else Path.cwd() / self.temp_dir


@lru_cache
def get_settings() -> Settings:
    """Load settings once per process. Tests construct Settings directly."""
    return Settings()
