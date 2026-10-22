"""Unit tests for Channel Branding & Watermark Overlay feature."""

from __future__ import annotations

import io
from pathlib import Path

from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings
from shorts_factory.generation import GenerationConfig
from shorts_factory.render.layouts import LayoutName, build_filter_graph
from shorts_factory.render.vertical import RenderConfig, _filter_graph


def test_render_config_watermark_defaults_and_fingerprint() -> None:
    cfg_base = RenderConfig()
    assert cfg_base.watermark_path is None
    assert cfg_base.watermark_opacity == 0.6
    assert cfg_base.watermark_x == 60
    assert cfg_base.watermark_y == 130
    assert cfg_base.watermark_w == 140

    fp_base = cfg_base.fingerprint()

    # With watermark enabled
    cfg_wm = RenderConfig(
        watermark_path="storage/branding/logo.png",
        watermark_opacity=0.5,
        watermark_x=60,
        watermark_y=130,
        watermark_w=140,
    )
    fp_wm = cfg_wm.fingerprint()

    # Fingerprint must be different and deterministic
    assert fp_wm != fp_base
    assert (
        fp_wm
        == RenderConfig(
            watermark_path="storage/branding/logo.png",
            watermark_opacity=0.5,
            watermark_x=60,
            watermark_y=130,
            watermark_w=140,
        ).fingerprint()
    )


def test_filter_graph_without_watermark_is_byte_identical() -> None:
    cfg = RenderConfig()
    graph_default = _filter_graph(cfg)
    assert "[0:v]split=2[bg][fg];" in graph_default
    assert "overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]" in graph_default
    assert "[wm]" not in graph_default

    layout_graph = build_filter_graph(cfg, LayoutName.CENTERED)
    assert layout_graph == graph_default


def test_filter_graph_with_watermark_overlay() -> None:
    cfg = RenderConfig(
        watermark_path="storage/branding/logo.png",
        watermark_opacity=0.5,
        watermark_x=60,
        watermark_y=130,
        watermark_w=140,
    )
    graph = build_filter_graph(cfg, LayoutName.CENTERED, watermark_idx=1)
    assert "[1:v]scale=140:-2,format=rgba,colorchannelmixer=aa=0.50[wm]" in graph
    assert "[v_base][wm]overlay=60:130:repeatlast=1:format=auto,format=yuv420p[v]" in graph


def test_filter_graph_with_watermark_and_subtitles() -> None:
    cfg = RenderConfig(
        watermark_path="storage/branding/logo.png",
        watermark_opacity=0.75,
        watermark_x=60,
        watermark_y=130,
        watermark_w=140,
    )
    sub_filter = "ass=filename='subtitles.ass'"
    graph = build_filter_graph(
        cfg, LayoutName.CENTERED, subtitle_filter=sub_filter, watermark_idx=2
    )
    assert "[2:v]scale=140:-2,format=rgba,colorchannelmixer=aa=0.75[wm]" in graph
    # Watermark overlay must be applied and then piped into subtitle filter before yuv420p
    assert (
        "[v_base][wm]overlay=60:130:repeatlast=1:format=auto,ass=filename='subtitles.ass',format=yuv420p[v]"
        in graph
    )


def test_generation_config_watermark_apply_to_settings() -> None:
    g_cfg = GenerationConfig(
        watermark_enabled=True,
        watermark_opacity=0.55,
    )
    settings = Settings()
    assert settings.watermark_enabled is False

    effective_settings = g_cfg.apply_to(settings)
    assert effective_settings.watermark_enabled is True
    assert effective_settings.watermark_opacity == 0.55


def test_branding_logo_api_endpoints(tmp_path: Path) -> None:
    branding_dir = tmp_path / "branding"
    branding_dir.mkdir(parents=True, exist_ok=True)
    test_logo = branding_dir / "logo.png"
    test_logo.write_bytes(b"\x89PNG\r\n\x1a\nfake_png_data")

    settings = Settings(
        db_path=tmp_path / "test.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
        branding_dir=branding_dir,
        watermark_path=test_logo,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        # GET status
        res = client.get("/branding/logo")
        assert res.status_code == 200
        data = res.json()
        assert data["exists"] is True
        assert data["channel_name"] == "Harsh Gaming"
        assert data["default_x"] == 60
        assert data["default_y"] == 130
        assert data["default_w"] == 140

        # GET file
        res_file = client.get("/branding/logo/file")
        assert res_file.status_code == 200
        assert res_file.content == b"\x89PNG\r\n\x1a\nfake_png_data"

        # POST upload new logo
        new_png = b"\x89PNG\r\n\x1a\nbrand_new_logo_data"
        files = {"file": ("new_logo.png", io.BytesIO(new_png), "image/png")}
        res_upload = client.post("/branding/logo", files=files)
        assert res_upload.status_code == 200
        assert res_upload.json()["exists"] is True

        # Verify updated file on disk
        assert test_logo.read_bytes() == new_png

        # DELETE logo
        res_del = client.delete("/branding/logo")
        assert res_del.status_code == 200
        assert not test_logo.is_file()

        # Status now shows exists=False
        res_after = client.get("/branding/logo")
        assert res_after.json()["exists"] is False

        # Reset to default starter logo via real FFmpeg drawtext
        res_reset = client.post("/branding/logo/reset-default")
        assert res_reset.status_code == 200
        assert res_reset.json()["exists"] is True
        assert test_logo.is_file()
        assert test_logo.stat().st_size > 0

        # Upload a JPG — verify FFmpeg converts it cleanly to PNG format on disk
        from shorts_factory.media.ffmpeg import FFmpegService

        jpg_tmp = tmp_path / "test_upload.jpg"
        ffmpeg_inst = FFmpegService()
        ffmpeg_inst.run(
            ffmpeg_inst.ffmpeg_path,
            [
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=blue:s=64x64",
                "-frames:v",
                "1",
                "-update",
                "1",
                str(jpg_tmp),
            ],
            10.0,
        )
        with open(jpg_tmp, "rb") as f:
            res_jpg = client.post(
                "/branding/logo", files={"file": ("test_upload.jpg", f, "image/jpeg")}
            )
        assert res_jpg.status_code == 200
        assert test_logo.is_file()
        # Header must be PNG magic bytes
        assert test_logo.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_render_vertical_with_watermark_executes_successfully(tmp_path: Path) -> None:
    from shorts_factory.media.ffmpeg import FFmpegService
    from shorts_factory.render.vertical import render_vertical, validate_render

    ffmpeg = FFmpegService()

    # 1. Create a dummy source video (16:9, 1280x720, 1 sec)
    src_video = tmp_path / "src.mp4"
    ffmpeg.run(
        ffmpeg.ffmpeg_path,
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=1280x720:rate=30",
            "-t",
            "1.0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(src_video),
        ],
        30.0,
    )

    # 2. Create a test logo image (300x100)
    logo_img = tmp_path / "test_logo.png"
    ffmpeg.run(
        ffmpeg.ffmpeg_path,
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black@0.0:s=300x100,format=rgba",
            "-vf",
            "drawtext=text='HARSH GAMING':fontcolor=white:fontsize=28:x=10:y=10",
            "-frames:v",
            "1",
            "-update",
            "1",
            str(logo_img),
        ],
        30.0,
    )

    out_mp4 = tmp_path / "out_watermarked.mp4"
    cfg = RenderConfig(
        width=1080,
        height=1920,
        fps=30,
        preset="ultrafast",
        crf=28,
        watermark_path=str(logo_img),
        watermark_opacity=0.5,
        watermark_x=60,
        watermark_y=130,
        watermark_w=140,
    )

    render_vertical(
        ffmpeg,
        source_path=src_video,
        start_s=0.0,
        end_s=1.0,
        audio_wav=None,
        out_path=out_mp4,
        cfg=cfg,
    )

    assert out_mp4.is_file()
    assert out_mp4.stat().st_size > 0

    # Post-render probe & validation
    info = validate_render(
        ffmpeg,
        path=out_mp4,
        cfg=cfg,
        expected_duration_s=1.0,
        expect_audio=False,
    )
    assert info.video is not None
    assert info.video.width == 1080
    assert info.video.height == 1920
    assert info.video.codec == "h264"
    assert info.video.pix_fmt == "yuv420p"


def test_branding_logo_position_persistence(tmp_path: Path) -> None:
    branding_dir = tmp_path / "branding"
    branding_dir.mkdir(parents=True, exist_ok=True)
    test_logo = branding_dir / "logo.png"
    test_logo.write_bytes(b"\x89PNG\r\n\x1a\nfake_png_data")

    settings = Settings(
        db_path=tmp_path / "test.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
        branding_dir=branding_dir,
        watermark_path=test_logo,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        # Initial defaults
        res = client.get("/branding/logo")
        assert res.status_code == 200
        assert res.json()["default_x"] == 60
        assert res.json()["default_y"] == 130
        assert res.json()["default_w"] == 140

        # Update position
        pos_payload = {"x": 880, "y": 200, "w": 180, "opacity": 0.8}
        res_post = client.post("/branding/logo/position", json=pos_payload)
        assert res_post.status_code == 200
        data = res_post.json()
        assert data["default_x"] == 880
        assert data["default_y"] == 200
        assert data["default_w"] == 180
        assert data["default_opacity"] == 0.8

        # Verify GET /branding/logo returns updated coordinates
        res_get = client.get("/branding/logo")
        assert res_get.json()["default_x"] == 880
        assert res_get.json()["default_y"] == 200
        assert res_get.json()["default_w"] == 180
        assert res_get.json()["default_opacity"] == 0.8

        # Verify branding.json on disk
        cfg_file = branding_dir / "branding.json"
        assert cfg_file.is_file()
        import json

        saved = json.loads(cfg_file.read_text())
        assert saved["x"] == 880
        assert saved["y"] == 200
        assert saved["w"] == 180
        assert saved["opacity"] == 0.8


def test_generation_config_watermark_in_pipeline() -> None:
    from shorts_factory.pipeline.shorts import _generation_config

    # Case 1: Stored inside requirements["generation"] (standard wizard flow)
    short_with_req_gen = {
        "id": "short_test_wm",
        "requirements": {
            "generation": {
                "watermark_enabled": True,
                "watermark_x": 23,
                "watermark_y": 692,
                "watermark_w": 160,
                "watermark_opacity": 0.85,
            }
        },
        "meta": {},
    }
    cfg = _generation_config(short_with_req_gen)
    assert cfg.get("watermark_enabled") is True
    assert cfg.get("watermark_x") == 23
    assert cfg.get("watermark_y") == 692
    assert cfg.get("watermark_w") == 160
    assert cfg.get("watermark_opacity") == 0.85

    # Case 2: Fallback to meta["generation_config"]
    short_with_meta_gen = {
        "id": "short_test_wm2",
        "requirements": {},
        "meta": {
            "generation_config": {
                "watermark_enabled": True,
                "watermark_x": 450,
                "watermark_y": 800,
            }
        },
    }
    cfg2 = _generation_config(short_with_meta_gen)
    assert cfg2.get("watermark_x") == 450
    assert cfg2.get("watermark_y") == 800
