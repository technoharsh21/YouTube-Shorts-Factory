from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from shorts_factory.media.ffmpeg import FFmpegService
from shorts_factory.render.profile import LayoutName
from shorts_factory.render.vertical import RenderConfig, ShotRenderSpec, render_vertical
from shorts_factory.transitions.planner import (
    BUILTIN_TRANSITIONS,
    assign_transitions,
    choose_transition_styles,
)


def _shots(count: int) -> list[ShotRenderSpec]:
    return [
        ShotRenderSpec(
            start_s=index * 3.0,
            end_s=index * 3.0 + 2.0,
            layout=LayoutName.FULL_BLEED,
            purpose="action" if index % 2 else "context",
        )
        for index in range(count)
    ]


def test_balanced_transitions_are_bounded_and_non_consecutive() -> None:
    shots, decisions = assign_transitions(_shots(6), motion_score=0.8)

    assert len(decisions) <= 2
    assert all(decision.transition in BUILTIN_TRANSITIONS for decision in decisions)
    assert all(
        right.boundary_index - left.boundary_index > 1
        for left, right in zip(decisions, decisions[1:], strict=False)
    )
    assert sum(bool(shot.transition) for shot in shots) == len(decisions)


def test_vlm_action_evidence_is_recorded() -> None:
    _, decisions = assign_transitions(
        _shots(2), boundary_action_scores=[9.0], motion_score=0.0)

    assert decisions[0].transition == "smoothleft"
    assert decisions[0].evidence_source == "vlm-action"


def test_explicit_selection_limits_builtin_transitions() -> None:
    shots, decisions = assign_transitions(_shots(4), intensity="high", selected=["fade"])
    assert decisions
    assert all(decision.transition == "fade" for decision in decisions)
    assert all(shot.transition in ("", "fade") for shot in shots)


def test_ai_transition_choice_is_limited_to_selected_styles() -> None:
    _, decisions = assign_transitions(_shots(2), selected=["fade", "zoomin"])
    provider = type("Provider", (), {"complete": lambda *args: (
        '{"choices":[{"boundary_index":0,"transition":"zoomin"}]}'
    )})()
    result, source = choose_transition_styles(decisions, ["fade", "zoomin"], provider)
    assert source == "ai"
    assert result[0].transition == "zoomin"
    invalid = type("Provider", (), {"complete": lambda *args: (
        '{"choices":[{"boundary_index":0,"transition":"evil"}]}'
    )})()
    result, source = choose_transition_styles(decisions, ["fade", "zoomin"], invalid)
    assert source == "fallback"
    assert result == decisions


@dataclass(frozen=True)
class _Asset:
    id: str
    category: str
    storage_path: str


def test_matching_uploaded_asset_is_assigned_deterministically() -> None:
    shots, decisions = assign_transitions(
        _shots(2),
        motion_score=0.9,
        assets=[_Asset("tx_b", "action", "/b.webm"), _Asset("tx_a", "action", "/a.webm")],
    )

    assert decisions[0].asset_id == "tx_a"
    assert shots[0].transition_asset_path == "/a.webm"


def test_starter_overlay_is_used_only_when_selected() -> None:
    asset = _Asset("starter_ink", "action", "/ink.webm")
    _, defaults = assign_transitions(_shots(2), motion_score=0.9, assets=[asset])
    assert defaults[0].asset_id is None
    _, chosen = assign_transitions(
        _shots(2), motion_score=0.9, assets=[asset], selected=["starter_ink"],
    )
    assert chosen[0].asset_id == "starter_ink"


def test_real_ffmpeg_renders_alpha_transition_overlay(tmp_path: Path) -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg required")
    source = tmp_path / "source.mp4"
    overlay = tmp_path / "overlay.webm"
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i",
            "testsrc2=duration=2.5:size=320x240:rate=10",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", source,
        ],
        check=True, capture_output=True,
    )
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i",
            "color=c=yellow@0.55:s=180x320:d=0.5:r=10,format=yuva420p",
            "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p",
            "-auto-alt-ref", "0", overlay,
        ],
        check=True, capture_output=True,
    )
    alpha = subprocess.run(
        ["ffmpeg", "-v", "error", "-c:v", "libvpx-vp9", "-i", str(overlay),
         "-vf", "alphaextract", "-frames:v", "1", "-f", "rawvideo", "-"],
        check=True, capture_output=True,
    ).stdout
    assert alpha and 0 < alpha[0] < 255
    shots = [
        ShotRenderSpec(
            0.0, 1.0, LayoutName.FULL_BLEED,
            transition="smoothleft", transition_asset_path=str(overlay),
        ),
        ShotRenderSpec(1.0, 2.0, LayoutName.FULL_BLEED),
    ]
    output = tmp_path / "rendered.mp4"

    render_vertical(
        FFmpegService(), source_path=source, start_s=0.0, end_s=2.0,
        audio_wav=None, out_path=output,
        cfg=RenderConfig(width=180, height=320, fps=10, preset="ultrafast"),
        shots=shots,
        effect_overlays=[(overlay, 0.8)],
    )

    info = FFmpegService().probe(output)
    assert info.video is not None
    assert (info.video.width, info.video.height) == (180, 320)

    single = tmp_path / "single-with-effect.mp4"
    render_vertical(
        FFmpegService(), source_path=source, start_s=0.0, end_s=2.0,
        audio_wav=None, out_path=single,
        cfg=RenderConfig(width=180, height=320, fps=10, preset="ultrafast"),
        effect_overlays=[(overlay, 0.5)],
    )
    assert FFmpegService().probe(single).video is not None
    baseline = tmp_path / "single-without-effect.mp4"
    render_vertical(
        FFmpegService(), source_path=source, start_s=0.0, end_s=2.0,
        audio_wav=None, out_path=baseline,
        cfg=RenderConfig(width=180, height=320, fps=10, preset="ultrafast"),
    )

    def frame_hash(path: Path) -> bytes:
        return subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", "0.7", "-i", str(path),
             "-frames:v", "1", "-f", "md5", "-"],
            check=True, capture_output=True,
        ).stdout

    assert frame_hash(single) != frame_hash(baseline)
