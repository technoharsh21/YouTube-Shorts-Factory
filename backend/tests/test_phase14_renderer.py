"""Phase 14: typed render profiles, layouts, safe zones, previews.

Unit-level: no ffmpeg execution needed (a fake-ffmpeg subclass stands in
for encoder probing). Contracts locked here:

- the default (unnamed) profile reproduces the pre-Phase-14 render
  fingerprint BYTE-IDENTICALLY (no artifact invalidation for existing
  projects);
- preset identity enters the pipeline fingerprint only for named presets;
- encoder policy resolves honestly (explicit NVENC never silently CPU's);
- layout filter graphs are deterministic and application-generated, with
  the centered graph byte-identical to the original;
- safe zones honor caption margins and refuse degenerate canvases.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from shorts_factory.config import Settings
from shorts_factory.media.ffmpeg import FFmpegError, FFmpegService
from shorts_factory.render.layouts import build_filter_graph, layout_requires_plan
from shorts_factory.render.preview import (
    PREVIEW_CRF,
    PREVIEW_PRESET,
    PREVIEW_SCALE,
    preview_profile,
    render_preview,
)
from shorts_factory.render.profile import (
    PRESETS,
    RENDER_PROFILE_VERSION,
    AudioMix,
    CaptionProfileRef,
    EncoderPolicy,
    LayoutName,
    RenderProfile,
    RenderProfileError,
    get_preset,
    profile_from_settings,
    resolve_encoder,
)
from shorts_factory.render.safe_zones import SafeZones, safe_zones_for
from shorts_factory.render.vertical import (
    RenderConfig,
    RenderError,
    _filter_graph,
)

# ── helpers ──────────────────────────────────────────────────────────────────

class _FakeFFmpeg(FFmpegService):
    """FFmpegService whose encoder listing is canned; `probed` records calls."""

    def __init__(self, *, has_nvenc: bool, has_cuda: bool = True) -> None:
        super().__init__(ffmpeg_path="ffmpeg", ffprobe_path="ffprobe")
        self._has_nvenc = has_nvenc
        self._has_cuda = has_cuda
        self.probed = False

    def run(self, exe: str, args: list[str],
            timeout_s: float) -> subprocess.CompletedProcess[str]:
        self.probed = True
        if "-encoders" not in args and not self._has_cuda:
            raise FFmpegError("Cannot load libcuda.so.1")
        lines = ["Encoders:", " V....D libx264                (libx264)"]
        if self._has_nvenc:
            lines.append(" V....D h264_nvenc              NVIDIA NVENC H.264")
        return subprocess.CompletedProcess(
            args, returncode=0, stdout="\n".join(lines), stderr="")


# ── profile validation ───────────────────────────────────────────────────────

def test_profile_defaults_valid() -> None:
    p = RenderProfile()
    assert p.width == 1080 and p.height == 1920 and p.fps == 30
    assert p.version == RENDER_PROFILE_VERSION
    assert p.layout is LayoutName.CENTERED


@pytest.mark.parametrize("kwargs", [
    {"width": 0},
    {"width": 8000},
    {"height": -10},
    {"fps": 0},
    {"fps": 999},
    {"crf": -1},
    {"crf": 52},
    {"video_codec": "hevc"},
    {"audio_codec": "opus"},
    {"pixel_format": "yuv444p"},
    {"background_blur_sigma": 0},
])
def test_profile_rejects_invalid(kwargs: dict[str, Any]) -> None:
    with pytest.raises(RenderProfileError):
        RenderProfile(**kwargs)


def test_audio_mix_bounds() -> None:
    AudioMix(source_volume=0.0, narration_volume=4.0)
    with pytest.raises(RenderProfileError):
        AudioMix(source_volume=-0.1)
    with pytest.raises(RenderProfileError):
        AudioMix(narration_volume=4.5)


def test_caption_ref_rejects_negative_margins() -> None:
    with pytest.raises(RenderProfileError):
        CaptionProfileRef(bottom_margin_px=-1)
    with pytest.raises(RenderProfileError):
        CaptionProfileRef(top_margin_px=-5)


def test_to_render_config_requires_resolved_encoder() -> None:
    p = RenderProfile()
    cfg = p.to_render_config("cpu")
    assert cfg.encoder == "cpu"
    assert p.to_render_config("nvenc").encoder == "nvenc"
    for bad in ("auto", "libx264", ""):
        with pytest.raises(RenderProfileError):
            p.to_render_config(bad)


# ── presets & versioning ─────────────────────────────────────────────────────

def test_presets_registered_and_versioned() -> None:
    assert {"default_shorts", "captioned_shorts", "clean_shorts"}.issubset(set(PRESETS))
    for p in PRESETS.values():
        assert p.version == RENDER_PROFILE_VERSION


def test_get_preset_unknown_raises_loudly() -> None:
    with pytest.raises(RenderProfileError, match="unknown render preset"):
        get_preset("nope_shorts")


def test_presets_differ_in_identity() -> None:
    ids = {name: p.stable_id() for name, p in PRESETS.items()}
    assert len(set(ids.values())) == len(ids)
    # Caption preset vs default: only the caption flag differs.
    d = PRESETS["default_shorts"].identity_payload()
    c = PRESETS["captioned_shorts"].identity_payload()
    assert d["caption_enabled"] is False and c["caption_enabled"] is True


def test_preset_change_changes_identity() -> None:
    before = PRESETS["captioned_shorts"].stable_id()
    from dataclasses import replace

    after = replace(PRESETS["captioned_shorts"],
                    version=RENDER_PROFILE_VERSION + 1).stable_id()
    assert before != after


# ── backward-compatible fingerprint (no data loss) ──────────────────────────

def test_default_profile_fingerprint_is_legacy_byte_identical() -> None:
    """The whole artifact-reuse guarantee: default profile fingerprint ==
    the pre-Phase-14 RenderConfig().fingerprint()."""
    assert RenderProfile().fingerprint() == RenderConfig().fingerprint()


def test_legacy_settings_profile_matches_legacy_fingerprint() -> None:
    s = Settings(render_width=1080, render_height=1920, render_fps=30,
                 render_crf=20, render_preset="medium",
                 render_audio_bitrate="160k", render_gblur_sigma=15.0,
                 render_framing="centered")
    profile = profile_from_settings(s)
    legacy = RenderConfig(width=1080, height=1920, fps=30, encoder="cpu",
                          crf=20, preset="medium", audio_bitrate="160k",
                          gblur_sigma=15.0)
    assert profile.fingerprint() == legacy.fingerprint()
    assert profile.is_legacy_default()


def test_smart_framing_maps_to_smart_layout() -> None:
    s = Settings(render_framing="smart")
    assert profile_from_settings(s).layout is LayoutName.SMART
    # SMART is still a legacy-default composition (same fingerprint rules).
    assert profile_from_settings(s).is_legacy_default()


def test_captions_setting_controls_caption_profile_in_legacy_branch() -> None:
    assert profile_from_settings(Settings(captions_enabled=True)
                                 ).caption_profile.enabled is True
    assert profile_from_settings(Settings(captions_enabled=False)
                                 ).caption_profile.enabled is False


def test_encoder_policy_from_settings() -> None:
    for value in ("cpu", "nvenc", "auto"):
        p = profile_from_settings(Settings(render_encoder=value))
        assert p.encoder_policy is EncoderPolicy(value)


def test_named_preset_branch_overrides_policy_and_mix() -> None:
    s = Settings(render_profile="clean_shorts", render_encoder="auto",
                 source_audio_volume=0.2, narration_audio_volume=1.5)
    p = profile_from_settings(s)
    assert p.name == "clean_shorts"
    assert p.layout is LayoutName.FULL_BLEED
    assert p.encoder_policy is EncoderPolicy.AUTO
    assert p.audio_mix.source_volume == 0.2
    assert p.audio_mix.narration_volume == 1.5


def test_unknown_named_preset_raises() -> None:
    with pytest.raises(RenderProfileError):
        profile_from_settings(Settings(render_profile="bogus"))


# ── encoder resolution (no silent GPU failure) ───────────────────────────────

def test_cpu_policy_never_probes() -> None:
    fake = _FakeFFmpeg(has_nvenc=True)
    assert resolve_encoder(EncoderPolicy.CPU, fake) == ("cpu", None)
    assert fake.probed is False


def test_nvenc_policy_hard_requires_encoder() -> None:
    fake = _FakeFFmpeg(has_nvenc=False)
    with pytest.raises(RenderProfileError, match="h264_nvenc"):
        resolve_encoder(EncoderPolicy.NVENC, fake)
    assert fake.probed is True


def test_nvenc_policy_when_available() -> None:
    fake = _FakeFFmpeg(has_nvenc=True)
    assert resolve_encoder(EncoderPolicy.NVENC, fake) == ("nvenc", None)


def test_auto_falls_back_to_cpu_with_recorded_note() -> None:
    fake = _FakeFFmpeg(has_nvenc=False)
    encoder, note = resolve_encoder(EncoderPolicy.AUTO, fake)
    assert encoder == "cpu"
    assert note is not None and "gpu_unavailable" in note


def test_auto_uses_nvenc_when_available() -> None:
    fake = _FakeFFmpeg(has_nvenc=True)
    assert resolve_encoder(EncoderPolicy.AUTO, fake) == ("nvenc", None)


def test_encoder_listed_but_cuda_missing_falls_back_only_in_auto() -> None:
    fake = _FakeFFmpeg(has_nvenc=True, has_cuda=False)
    assert fake.encoder_available("h264_nvenc")
    encoder, note = resolve_encoder(EncoderPolicy.AUTO, fake)
    assert encoder == "cpu"
    assert note is not None and "gpu_unavailable" in note
    with pytest.raises(RenderProfileError, match="CUDA/NVENC cannot initialize"):
        resolve_encoder(EncoderPolicy.NVENC, fake)


def test_real_encoder_probe_runs_without_creating_media() -> None:
    import shutil

    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    service = FFmpegService()
    # Builds that list NVENC without an NVIDIA driver must not select it.
    encoder, note = resolve_encoder(EncoderPolicy.AUTO, service)
    if not service.nvenc_usable():
        assert encoder == "cpu"
        assert note is not None


def test_encoder_available_parses_listing_by_field() -> None:
    fake = _FakeFFmpeg(has_nvenc=True)
    assert fake.encoder_available("h264_nvenc") is True
    assert fake.encoder_available("libx264") is True
    # substring-in-description must not count as an encoder name match
    assert fake.encoder_available("x264") is False
    fake2 = _FakeFFmpeg(has_nvenc=False)
    assert fake2.encoder_available("h264_nvenc") is False


# ── layout filter graphs (deterministic, generated) ──────────────────────────

def test_centered_graph_byte_identical_to_original() -> None:
    cfg = RenderConfig()
    for layout in (LayoutName.CENTERED, LayoutName.SMART,
                   LayoutName.BLURRED_BACKGROUND):
        assert build_filter_graph(cfg, layout) == _filter_graph(cfg)


def test_centered_graph_forwards_crop_and_subtitle() -> None:
    cfg = RenderConfig()
    crops = ["crop=720:1280:0:0"]
    sub = "ass=filename='caps.ass'"
    assert build_filter_graph(cfg, LayoutName.CENTERED, crops, sub) \
        == _filter_graph(cfg, crops, sub)


def test_full_bleed_graph_shape_and_defaults() -> None:
    cfg = RenderConfig(width=1080, height=1920)
    graph = build_filter_graph(cfg, LayoutName.FULL_BLEED)
    # no dangling comma when there are no crop filters
    assert "[0:v],," not in graph
    assert not graph.startswith("[0:v],")
    assert "scale=1080:1920:force_original_aspect_ratio=increase" in graph
    assert "crop=1080:1920" in graph
    assert "gblur" not in graph  # full bleed: no background layer
    assert graph.endswith("format=yuv420p[v]")


def test_full_bleed_with_crop_and_subtitle() -> None:
    cfg = RenderConfig()
    graph = build_filter_graph(
        cfg, LayoutName.FULL_BLEED,
        crop_filters=["crop=500:900:10:20"],
        subtitle_filter="ass=filename='x.ass'")
    assert "[0:v],crop=500:900:10:20,scale=" in graph
    assert "ass=filename='x.ass',format=yuv420p[v]" in graph


def test_top_bottom_graph_shape() -> None:
    cfg = RenderConfig(width=1080, height=1920, gblur_sigma=15.0)
    graph = build_filter_graph(cfg, LayoutName.TOP_BOTTOM)
    assert "split=2[bg][fg]" in graph
    assert "gblur=sigma=15.0" in graph
    assert "scale=1080:-2[fgs]" in graph
    assert "overlay=(W-w)/2:0" in graph
    assert graph.endswith("format=yuv420p[v]")


def test_graphs_deterministic_across_calls() -> None:
    cfg = RenderConfig(crf=23)
    for layout in LayoutName:
        assert build_filter_graph(cfg, layout) == build_filter_graph(
            cfg, layout)


def test_layout_requires_plan_only_for_smart() -> None:
    assert layout_requires_plan(LayoutName.SMART) is True
    for layout in (LayoutName.CENTERED, LayoutName.FULL_BLEED,
                   LayoutName.BLURRED_BACKGROUND, LayoutName.TOP_BOTTOM,
                   LayoutName.PRESENTATION, LayoutName.CARD):
        assert layout_requires_plan(layout) is False


# ── safe zones ───────────────────────────────────────────────────────────────

def test_safe_zones_default_1080x1920() -> None:
    zones = safe_zones_for(RenderProfile())
    assert zones.as_dict() == {
        "width": 1080, "height": 1920,
        "top": 144, "bottom": 480, "left": 40, "right": 140,
    }
    assert zones.safe_width == 900
    assert zones.safe_height == 1296


def test_safe_zones_honor_caption_margins() -> None:
    profile = RenderProfile(
        caption_profile=CaptionProfileRef(
            enabled=True, bottom_margin_px=600, top_margin_px=50))
    zones = safe_zones_for(profile)
    # bottom margin may only grow the reserved band; top may shrink it
    assert zones.bottom_px == 600
    assert zones.top_px == 50


def test_safe_zones_scale_with_canvas() -> None:
    profile = RenderProfile(width=540, height=960)
    zones = safe_zones_for(profile)
    assert zones.width == 540 and zones.height == 960
    assert zones.right_px == 70       # 140 scaled by width/1080
    assert zones.bottom_px >= 240     # 480 * 960/1920


def test_safe_zones_contains() -> None:
    zones = safe_zones_for(RenderProfile())
    assert zones.contains(40, 144, 900, 1296) is True
    assert zones.contains(39, 144, 900, 1296) is False
    assert zones.contains(40, 143, 900, 1296) is False
    assert zones.contains(40, 144, 901, 1296) is False
    assert zones.contains(40, 144, 900, 1297) is False


def test_safe_zones_degenerate_rejected() -> None:
    with pytest.raises(RenderProfileError, match="no usable area"):
        SafeZones(width=1080, height=1920, top_px=1000, bottom_px=1000,
                  right_px=140).validate()


# ── preview (non-authoritative, cheap, safe) ─────────────────────────────────

def test_preview_profile_dims_int_even_and_scaled() -> None:
    prev = preview_profile(RenderProfile())
    assert prev.width == int(1080 * PREVIEW_SCALE) // 2 * 2
    assert prev.height == int(1920 * PREVIEW_SCALE) // 2 * 2
    assert isinstance(prev.width, int) and prev.width % 2 == 0
    assert isinstance(prev.height, int) and prev.height % 2 == 0
    assert prev.crf == PREVIEW_CRF
    assert prev.preset == PREVIEW_PRESET
    assert prev.name == "default_shorts__preview"
    # layout is preserved so the preview cannot drift in composition
    assert prev.layout is LayoutName.CENTERED


def test_render_preview_rejects_nonpositive_window() -> None:
    fake = _FakeFFmpeg(has_nvenc=False)
    with pytest.raises(RenderError, match="non-positive"):
        render_preview(
            fake, profile=RenderProfile(), source_path=Path("in.mp4"),
            start_s=5.0, end_s=5.0, audio_wav=None,
            out_path=Path("out.mp4"))


# ── pipeline fingerprint composition (named preset enters ONLY when set) ─────

def test_identity_payload_shape() -> None:
    payload = PRESETS["captioned_shorts"].identity_payload()
    assert payload == {
        "name": "captioned_shorts",
        "version": RENDER_PROFILE_VERSION,
        "layout": "centered",
        "caption_enabled": True,
        "bottom_margin": 480,
        "top_margin": 144,
        "audio": {"source_volume": 0.06, "narration_volume": 1.0,
                  "ducking": False},
    }


def test_pipeline_fingerprint_includes_profile_only_for_named_presets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Guard the rule at the call site: shorts.py adds
    ``"profile": identity_payload()`` to the render fingerprint only when
    settings.render_profile is set. We assert the two branch outcomes via
    the helpers the call site uses."""
    legacy = profile_from_settings(Settings())
    named = profile_from_settings(Settings(render_profile="captioned_shorts"))
    assert legacy.is_legacy_default() is True
    assert named.is_legacy_default() is False
    # Legacy branch: identity must NOT alter the fingerprint, i.e. the
    # fingerprint equals the pure RenderConfig one (enforced in
    # test_legacy_settings_profile_matches_legacy_fingerprint). Named
    # branch: identity differs between presets with otherwise-same knobs.
    same_knobs = RenderProfile(name="other_shorts",
                               layout=LayoutName.CENTERED,
                               caption_profile=CaptionProfileRef(
                                   enabled=False))
    assert PRESETS["default_shorts"].identity_payload() != \
        same_knobs.identity_payload()


def test_window_60_filter_graph() -> None:
    from shorts_factory.render.layouts import build_filter_graph
    from shorts_factory.render.vertical import RenderConfig

    cfg = RenderConfig(width=1080, height=1920, fps=30)
    graph = build_filter_graph(cfg, LayoutName.WINDOW_60, None, None)
    # Check that it scales to cover 1152 height (60% of 1920) and overlays at y=384
    assert "scale=1080:1152:force_original_aspect_ratio=increase" in graph
    assert "crop=1080:1152" in graph
    assert "overlay=0:384" in graph
    assert "gblur=sigma=20.0" in graph
