from __future__ import annotations

import json
import sqlite3
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings
from shorts_factory.media.ffmpeg import MediaInfo, VideoStreamInfo


@pytest.fixture
def env(tmp_path: Path):
    settings = Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "db" / "test.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )
    with TestClient(create_app(settings)) as client:
        yield client, settings


def _media_info(pix_fmt: str = "yuva420p", duration_s: float = 0.8) -> MediaInfo:
    return MediaInfo(
        container_format="matroska,webm",
        duration_s=duration_s,
        size_bytes=100,
        video=VideoStreamInfo(
            codec="vp9", width=1080, height=1920, pix_fmt=pix_fmt,
            frame_rate=30.0, bitrate=None, start_time_s=0.0,
        ),
        audio=None,
    )


def test_list_includes_builtin_transitions(env) -> None:
    client, _ = env
    response = client.get("/transitions")
    assert response.status_code == 200
    assert {item["id"] for item in response.json()["builtins"]} >= {"fade", "dissolve"}


def test_builtin_demo_is_actual_video_and_rejects_unknown_names(env) -> None:
    client, _ = env
    response = client.get("/transitions/demo/zoomin")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("video/mp4")
    assert b"ftyp" in response.content[:64]
    assert client.get("/transitions/demo/unknown").status_code == 404


@pytest.mark.parametrize("name", [
    "fade", "dissolve", "smoothleft", "circleopen", "smoothright",
    "wipeup", "fadeblack", "zoomin", "radial",
])
def test_all_builtin_demos_render(env, name: str) -> None:
    client, _ = env
    response = client.get(f"/transitions/demo/{name}")
    assert response.status_code == 200, response.text


def test_upload_list_file_and_delete_transition(env) -> None:
    client, settings = env
    with patch(
        "shorts_factory.media.ffmpeg.FFmpegService.probe", return_value=_media_info(),
    ):
        response = client.post(
            "/transitions/upload",
            files={"file": ("flash.webm", b"valid-webm-placeholder", "video/webm")},
            data={"name": "Flash", "category": "action"},
        )
    assert response.status_code == 200, response.text
    asset = response.json()
    assert asset["category"] == "action"
    assert Path(asset["storage_path"]).is_relative_to(settings.resolved_media_root())
    assert client.get(asset["file_url"]).content == b"valid-webm-placeholder"
    assert len(client.get("/transitions").json()["assets"]) == 1

    deleted = client.delete(f"/transitions/{asset['id']}")
    assert deleted.status_code == 200
    assert not Path(asset["storage_path"]).exists()
    assert client.get(asset["file_url"]).status_code == 404


def test_rejects_non_alpha_and_removes_upload(env) -> None:
    client, settings = env
    with patch(
        "shorts_factory.media.ffmpeg.FFmpegService.probe",
        return_value=_media_info(pix_fmt="yuv420p"),
    ):
        response = client.post(
            "/transitions/upload",
            files={"file": ("opaque.webm", b"opaque", "video/webm")},
        )
    assert response.status_code == 400
    transitions_dir = settings.resolved_media_root() / "transitions"
    assert not list(transitions_dir.glob("*"))


def test_rejects_extension_before_writing(env) -> None:
    client, settings = env
    response = client.post(
        "/transitions/upload",
        files={"file": ("payload.webm.exe", b"bad", "application/octet-stream")},
    )
    assert response.status_code == 400
    assert not (settings.resolved_media_root() / "transitions").exists()


def test_referenced_transition_cannot_be_deleted(env) -> None:
    client, settings = env
    with patch("shorts_factory.media.ffmpeg.FFmpegService.probe", return_value=_media_info()):
        response = client.post(
            "/transitions/upload", files={"file": ("flash.webm", b"video", "video/webm")},
        )
    asset = response.json()
    with sqlite3.connect(settings.db_path) as conn:
        conn.execute(
            "INSERT INTO shorts (id, project_id, source_id, candidate_id, run_id, status, "
            "requirements_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("s", "p", "src", "c", "run", "pending", json.dumps({
                "generation": {"transition_selection": [asset["id"]]},
            }), "2026", "2026"),
        )
    assert client.delete(f"/transitions/{asset['id']}").status_code == 409
    assert Path(asset["storage_path"]).is_file()


def test_effect_reference_prevents_asset_deletion(env) -> None:
    client, settings = env
    with patch("shorts_factory.media.ffmpeg.FFmpegService.probe", return_value=_media_info()):
        response = client.post(
            "/transitions/upload", files={"file": ("flash.webm", b"video", "video/webm")},
        )
    asset = response.json()
    with sqlite3.connect(settings.db_path) as conn:
        conn.execute(
            "INSERT INTO shorts (id, project_id, source_id, candidate_id, run_id, status, "
            "requirements_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("s", "p", "src", "c", "run", "pending", json.dumps({
                "generation": {"effect_selection": [asset["id"]]},
            }), "2026", "2026"),
        )
    assert client.delete(f"/transitions/{asset['id']}").status_code == 409
    assert Path(asset["storage_path"]).is_file()


def test_upload_real_transparent_vp9_webm(env, tmp_path: Path) -> None:
    client, _ = env
    path = tmp_path / "alpha.webm"
    subprocess.run([
        "ffmpeg", "-y", "-f", "lavfi", "-i",
        "color=c=red@0.5:s=64x64:d=1:r=10,format=yuva420p",
        "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-auto-alt-ref", "0", str(path),
    ], check=True, capture_output=True)
    response = client.post("/transitions/upload", files={
        "file": ("alpha.webm", path.read_bytes(), "video/webm"),
    })
    assert response.status_code == 200, response.text
