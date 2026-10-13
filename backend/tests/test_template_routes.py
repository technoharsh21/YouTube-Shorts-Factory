"""Tests for custom background template routes (/templates)."""

from __future__ import annotations

import io
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings
from shorts_factory.media.ffmpeg import MediaInfo, VideoStreamInfo


@pytest.fixture
def env(tmp_path):
    settings = Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "db" / "test.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, settings


def test_list_templates_empty_initially(env):
    client, _ = env
    res = client.get("/templates")
    assert res.status_code == 200
    assert res.json() == {"templates": []}


def test_upload_template_unsupported_extension(env):
    client, _ = env
    files = {"file": ("test.txt", b"plain text", "text/plain")}
    res = client.post("/templates/upload", files=files)
    assert res.status_code == 400
    assert "Unsupported file type" in res.json()["detail"]


@patch("shorts_factory.api.template_routes._detect_alpha", return_value=True)
def test_upload_and_manage_template(mock_alpha, env):
    client, settings = env

    mock_info = MediaInfo(
        container_format="png_pipe",
        duration_s=None,
        size_bytes=1024,
        video=VideoStreamInfo(
            codec="png",
            width=1080,
            height=1920,
            pix_fmt="rgba",
            frame_rate=30.0,
            bitrate=None,
            start_time_s=0.0,
        ),
        audio=None,
    )

    with patch("shorts_factory.media.ffmpeg.FFmpegService.probe", return_value=mock_info), \
         patch("shorts_factory.media.ffmpeg.FFmpegService.run") as mock_run:
        # 1. Upload
        file_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
        files = {"file": ("my_frame.png", file_bytes, "image/png")}
        data = {
            "name": "My Cyberpunk Frame",
            "window_x": "0",
            "window_y": "656",
            "window_w": "1080",
            "window_h": "608",
        }
        res = client.post("/templates/upload", files=files, data=data)
        assert res.status_code == 200, res.text
        tpl = res.json()
        assert tpl["name"] == "My Cyberpunk Frame"
        assert tpl["media_type"] == "image"
        assert tpl["width"] == 1080
        assert tpl["height"] == 1920
        assert tpl["has_alpha"] is True
        assert tpl["default_window"] == {"x": 0, "y": 656, "w": 1080, "h": 608}
        tpl_id = tpl["id"]

        # 2. List
        list_res = client.get("/templates")
        assert list_res.status_code == 200
        templates = list_res.json()["templates"]
        assert len(templates) == 1
        assert templates[0]["id"] == tpl_id

        # 3. Get metadata
        get_res = client.get(f"/templates/{tpl_id}")
        assert get_res.status_code == 200
        assert get_res.json()["id"] == tpl_id

        # 4. Get file
        file_res = client.get(f"/templates/{tpl_id}/file")
        assert file_res.status_code == 200
        assert len(file_res.content) == len(file_bytes)

        # 5. Delete
        del_res = client.delete(f"/templates/{tpl_id}")
        assert del_res.status_code == 200
        assert del_res.json()["ok"] is True

        # Verify list is empty again
        assert client.get("/templates").json()["templates"] == []


def test_pipeline_template_resolution(tmp_path: Path) -> None:
    from shorts_factory.db.database import Database
    from shorts_factory.db.repos import BackgroundTemplateRepository

    db = Database(tmp_path / "test.db")
    db.migrate()
    repo = BackgroundTemplateRepository(db)
    tmpl = repo.create(
        template_id="tmpl-test-1",
        name="Test Frame",
        media_type="image",
        filename="frame.png",
        storage_path=str(tmp_path / "frame.png"),
        width=1080,
        height=1920,
        has_alpha=True,
    )
    assert tmpl.id is not None

    from shorts_factory.pipeline.shorts import ShortDeps

    deps = ShortDeps(
        sources=None,  # type: ignore
        artifacts=None,  # type: ignore
        runs=None,  # type: ignore
        candidates=None,  # type: ignore
        shorts=None,  # type: ignore
        ai_jobs=None,  # type: ignore
        storage=None,  # type: ignore
        settings=None,  # type: ignore
        media=None,  # type: ignore
        db=db,
    )
    t_repo = deps.get_templates()
    assert t_repo is not None
    loaded = t_repo.get(tmpl.id)
    assert loaded is not None
    assert loaded.name == "Test Frame"
    assert loaded.has_alpha is True

