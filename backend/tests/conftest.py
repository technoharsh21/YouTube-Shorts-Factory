"""Shared fixtures. All state lives under tmp_path - no personal paths."""

from __future__ import annotations

import pytest

from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.storage.layout import StorageLayout


@pytest.fixture
def settings(tmp_path) -> Settings:
    """Deterministic settings isolated to the test's tmp_path.

    ``_env_file=None`` keeps a developer's local .env out of tests.
    """
    return Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "db" / "shorts_factory.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )


@pytest.fixture
def db(settings: Settings) -> Database:
    database = Database(settings.resolved_db_path())
    database.migrate()
    return database


@pytest.fixture
def storage(settings: Settings) -> StorageLayout:
    layout = StorageLayout(
        settings.resolved_media_root(), settings.resolved_temp_dir()
    )
    layout.ensure_root()
    return layout
