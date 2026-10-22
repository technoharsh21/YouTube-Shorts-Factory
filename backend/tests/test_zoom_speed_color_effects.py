"""Tests for centered video zoom, speed adjustment for original audio, and color grading."""

from __future__ import annotations

from shorts_factory.audio.mix import MixConfig
from shorts_factory.generation import GenerationConfig
from shorts_factory.render.layouts import LayoutName, build_filter_graph
from shorts_factory.render.vertical import RenderConfig, _filter_graph


def test_render_config_defaults_have_no_effects() -> None:
    cfg = RenderConfig()
    assert cfg.zoom_scale == 1.0
    assert cfg.contrast == 1.0
    assert cfg.saturation == 1.0
    assert cfg.brightness == 0.0
    assert cfg.video_speed == 1.0

    graph = _filter_graph(cfg)
    assert "crop=trunc(iw" not in graph
    assert "eq=" not in graph
    assert "setpts=PTS/" not in graph


def test_centered_video_zoom_effect() -> None:
    cfg = RenderConfig(zoom_scale=1.06)
    assert cfg.zoom_scale == 1.06
    assert cfg.fingerprint() != RenderConfig().fingerprint()

    graph = _filter_graph(cfg)
    # Foreground should have the centered zoom crop before scaling
    assert (
        "crop=trunc(iw/1.060/2)*2:trunc(ih/1.060/2)*2:(iw-ow)/2:(ih-oh)/2,scale=1080:-2[fgs]"
        in graph
    )
    # Background blurred layer should still fill the full canvas
    assert "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920" in graph


def test_zoom_effect_across_all_layouts() -> None:
    cfg = RenderConfig(zoom_scale=1.08)

    # Presentation card layout
    graph_card = build_filter_graph(cfg, LayoutName.PRESENTATION)
    assert "crop=trunc(iw/1.080/2)*2:trunc(ih/1.080/2)*2:(iw-ow)/2:(ih-oh)/2,scale=" in graph_card

    # Full bleed layout
    graph_bleed = build_filter_graph(cfg, LayoutName.FULL_BLEED)
    assert "crop=trunc(iw/1.080/2)*2:trunc(ih/1.080/2)*2:(iw-ow)/2:(ih-oh)/2," in graph_bleed

    # Top bottom layout
    graph_tb = build_filter_graph(cfg, LayoutName.TOP_BOTTOM)
    assert "crop=trunc(iw/1.080/2)*2:trunc(ih/1.080/2)*2:(iw-ow)/2:(ih-oh)/2,scale=" in graph_tb


def test_color_grade_contrast_and_saturation() -> None:
    cfg = RenderConfig(contrast=1.05, saturation=1.05)
    assert cfg.fingerprint() != RenderConfig().fingerprint()

    graph = _filter_graph(cfg)
    assert "eq=contrast=1.05:saturation=1.05" in graph

    # Test with watermark: color grade must apply before watermark overlay
    graph_wm = _filter_graph(cfg, watermark_idx=1)
    assert "eq=contrast=1.05:saturation=1.05[v_base]" in graph_wm
    assert "[v_base][wm]overlay=" in graph_wm


def test_video_speed_shift() -> None:
    cfg = RenderConfig(video_speed=1.03)
    assert cfg.fingerprint() != RenderConfig().fingerprint()

    graph = _filter_graph(cfg)
    assert "[0:v]setpts=PTS/1.0300[v_spd]" in graph
    assert "[v_spd]split=2[bg][fg]" in graph

    graph_bleed = build_filter_graph(cfg, LayoutName.FULL_BLEED)
    assert "[0:v]setpts=PTS/1.0300[v_spd]" in graph_bleed
    assert "[v_spd]scale=" in graph_bleed


def test_combined_zoom_speed_color_effects() -> None:
    cfg = RenderConfig(
        zoom_scale=1.06,
        contrast=1.05,
        saturation=1.05,
        video_speed=1.03,
    )
    graph = _filter_graph(cfg)
    assert "[0:v]setpts=PTS/1.0300[v_spd]" in graph
    assert (
        "crop=trunc(iw/1.060/2)*2:trunc(ih/1.060/2)*2:(iw-ow)/2:(ih-oh)/2,scale=1080:-2[fgs]"
        in graph
    )
    assert "eq=contrast=1.05:saturation=1.05" in graph


def test_generation_config_anti_fingerprint_fields() -> None:
    cfg = GenerationConfig(
        zoom_scale=1.06,
        zoom_effect=True,
        video_speed=1.03,
        color_grade_enabled=True,
        contrast=1.05,
        saturation=1.05,
    )
    assert cfg.zoom_scale == 1.06
    assert cfg.zoom_effect is True
    assert cfg.video_speed == 1.03
    assert cfg.color_grade_enabled is True
    assert cfg.contrast == 1.05
    assert cfg.saturation == 1.05

    merged = cfg.merged_requirements({"topic": "gaming"})
    assert merged["zoom_scale"] == 1.06
    assert merged["zoom_effect"] is True
    assert merged["video_speed"] == 1.03
    assert merged["color_grade_enabled"] is True
    assert merged["contrast"] == 1.05
    assert merged["saturation"] == 1.05


def test_mix_config_speed_multiplier() -> None:
    cfg = MixConfig(anti_copyright_shield=True, atempo_shift=1.03)
    assert cfg.anti_copyright_shield is True
    assert cfg.atempo_shift == 1.03


class _MockFFmpeg:
    ffmpeg_path = "ffmpeg"
    ffprobe_path = "ffprobe"

    def __init__(self) -> None:
        self.argv: list[str] = []

    def run(self, exe: str, args: list[str], timeout_s: float):
        import subprocess
        from pathlib import Path

        self.argv = [exe, *args]
        out = Path(args[-1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"stub")
        return subprocess.CompletedProcess([exe, *args], 0, "", "")


def test_multishot_render_with_video_speed(tmp_path) -> None:
    from shorts_factory.render.vertical import ShotRenderSpec, render_vertical

    ff = _MockFFmpeg()
    cfg = RenderConfig(
        width=270,
        height=480,
        fps=15,
        video_speed=1.03,
    )
    shots = [
        ShotRenderSpec(start_s=0.0, end_s=20.0, layout=LayoutName.FULL_BLEED),
        ShotRenderSpec(start_s=20.0, end_s=40.0, layout=LayoutName.FULL_BLEED),
    ]
    out = tmp_path / "multishot_speed.mp4"
    render_vertical(
        ff,  # type: ignore[arg-type]
        source_path=tmp_path / "src.mp4",
        start_s=0.0,
        end_s=40.0,
        audio_wav=None,
        out_path=out,
        cfg=cfg,
        shots=shots,
    )

    graph = ff.argv[ff.argv.index("-filter_complex") + 1]
    # Joined timeline must have setpts=PTS/1.0300 applied to speed up the cuts
    assert "setpts=PTS/1.0300[v_spd]" in graph
    # Final output duration flag must be total_s / 1.03 (approx 40.0 / 1.03 = 38.835s)
    positions = [i for i, arg in enumerate(ff.argv) if arg == "-t"]
    last_t = float(ff.argv[positions[-1] + 1])
    assert abs(last_t - (40.0 / 1.03)) < 0.05

