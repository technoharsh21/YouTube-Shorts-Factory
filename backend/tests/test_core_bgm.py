"""Tests for Core compilation background music, volume scaling, and post-discovery AI step."""

from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from pydantic import ValidationError

from shorts_factory.core.style import CoreStyle
from shorts_factory.core.worker import _resolve_core_bgm, choose_bgm_for_moments
from shorts_factory.media.ffmpeg import FFmpegService
from shorts_factory.render.core import CoreMoment, render_core


class MediaStub:
    ffmpeg_path = "ffmpeg"

    def __init__(self) -> None:
        self.args: list[str] = []

    def probe(self, path: Path) -> SimpleNamespace:
        return SimpleNamespace(video=object(), audio=object(), duration_s=20)

    def run(self, exe: str, args: list[str], timeout_s: float) -> None:
        self.args = args


def test_core_style_bgm_defaults_and_bounds() -> None:
    default = CoreStyle()
    assert default.bgm_track == "none"
    assert default.bgm_volume == 0.12

    full = CoreStyle(bgm_track="auto", bgm_volume=1.0)
    assert full.bgm_volume == 1.0

    with pytest.raises(ValidationError):
        CoreStyle(bgm_volume=1.05)
    with pytest.raises(ValidationError):
        CoreStyle(bgm_volume=-0.1)


def test_render_core_mixes_bgm_at_requested_volume(tmp_path: Path) -> None:
    media = MediaStub()
    bgm = tmp_path / "bgm.mp3"
    render_core(
        cast(FFmpegService, media),
        [CoreMoment(tmp_path / "source.mp4", 1, 6)],
        "CORE",
        tmp_path / "output.mp4",
        style=CoreStyle(bgm_track="suspense_dark_drone", bgm_volume=0.35),
        bgm_path=bgm,
    )
    filters = media.args[media.args.index("-filter_complex") + 1]
    assert str(bgm) in media.args
    assert "-stream_loop" in media.args
    assert "volume=0.3500[bgm_a]" in filters
    assert "[main_a][bgm_a]amix=inputs=2:duration=first:normalize=0[a]" in filters


def test_render_core_skips_bgm_when_volume_is_zero(tmp_path: Path) -> None:
    media = MediaStub()
    bgm = tmp_path / "bgm.mp3"
    render_core(
        cast(FFmpegService, media),
        [CoreMoment(tmp_path / "source.mp4", 1, 6)],
        "CORE",
        tmp_path / "output.mp4",
        style=CoreStyle(bgm_track="suspense_dark_drone", bgm_volume=0.0),
        bgm_path=bgm,
    )
    filters = media.args[media.args.index("-filter_complex") + 1]
    assert str(bgm) not in media.args
    assert "[bgm_a]" not in filters


def test_resolve_core_bgm_none_and_auto(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _resolve_core_bgm(CoreStyle(bgm_track="none"), label="CORE", moment_texts=[]) is None
    assert (
        _resolve_core_bgm(CoreStyle(bgm_track="auto", bgm_volume=0.0), label="CORE", moment_texts=[])
        is None
    )

    fake_track = tmp_path / "comedy.mp3"
    fake_track.write_bytes(b"mp3")
    monkeypatch.setattr(
        "shorts_factory.core.worker.resolve_bgm_track",
        lambda *args, **kwargs: (None, None),
    )
    monkeypatch.setattr(
        "shorts_factory.audio.bgm_library.BGMLibrary.ensure_track_available",
        lambda self, track_id: fake_track,
    )
    resolved = _resolve_core_bgm(
        CoreStyle(bgm_track="auto", bgm_volume=0.5),
        label="Funny Fails",
        moment_texts=["that joke was hilarious"],
    )
    assert resolved == fake_track


def test_choose_bgm_for_moments_uses_discovered_moments() -> None:
    result = choose_bgm_for_moments(
        label="CORE :",
        moment_summaries=[
            {
                "index": 1,
                "duration_s": 4.5,
                "text": "everyone started laughing at the prank",
                "reasoning": "funny banter moment",
                "ai_evaluation": {},
            }
        ],
    )
    assert result is not None
    assert result["track_id"]
    assert result["mood"] == "comedy"
    assert result["source"] == "mood_match"


def test_choose_bgm_for_moments_prefers_ai_router_when_configured() -> None:
    class FakeLLM:
        def complete(self, system: str, user: str) -> str:
            assert "everyone started fighting" in user
            return '{"track_id": "action_driving_synth", "reason": "High-energy fight scene."}'

    class FakeRouter:
        _registry = SimpleNamespace(llm_providers={"gemini": FakeLLM()})

        def route(self, task: object) -> SimpleNamespace:
            return SimpleNamespace(selected=SimpleNamespace(provider="gemini"))

    fake_settings = SimpleNamespace(ai_provider="gemini", build_router=lambda: FakeRouter())
    result = choose_bgm_for_moments(
        label="CORE :",
        moment_summaries=[
            {
                "index": 1,
                "duration_s": 5.0,
                "text": "everyone started fighting",
                "reasoning": "intense action",
                "ai_evaluation": {},
            }
        ],
        settings=cast(object, fake_settings),  # type: ignore[arg-type]
    )
    assert result is not None
    assert result["track_id"] == "action_driving_synth"
    assert result["source"] == "ai"
    assert "High-energy" in result["reason"]


def test_choose_bgm_and_label_in_single_ai_call() -> None:
    calls: list[str] = []

    class FakeLLM:
        def complete(self, system: str, user: str) -> str:
            calls.append(user)
            return (
                '{"track_id": "comedy_quirky_groove", '
                '"reason": "Playful vibe", '
                '"label": "Wait Till\\nThe End 💀"}'
            )

    class FakeRouter:
        _registry = SimpleNamespace(llm_providers={"gemini": FakeLLM()})

        def route(self, task: object) -> SimpleNamespace:
            return SimpleNamespace(selected=SimpleNamespace(provider="gemini"))

    fake_settings = SimpleNamespace(ai_provider="gemini", build_router=lambda: FakeRouter())
    result = choose_bgm_for_moments(
        label="CORE :",
        moment_summaries=[
            {
                "index": 1,
                "duration_s": 4.0,
                "text": "dropped the cake",
                "reasoning": "funny",
                "ai_evaluation": {},
            }
        ],
        settings=cast(object, fake_settings),  # type: ignore[arg-type]
        want_bgm=True,
        want_label=True,
    )
    assert len(calls) == 1
    assert CoreStyle().ai_label is False
    assert result is not None
    assert result["track_id"] == "comedy_quirky_groove"
    assert result["label"] == "Wait Till The End 💀"
    assert len(result["label"]) <= 30


def test_choose_label_only_when_bgm_disabled() -> None:
    class FakeLLM:
        def complete(self, system: str, user: str) -> str:
            assert "Available tracks" not in user
            return '{"label": "EPIC COMEBACK"}'

    class FakeRouter:
        _registry = SimpleNamespace(llm_providers={"gemini": FakeLLM()})

        def route(self, task: object) -> SimpleNamespace:
            return SimpleNamespace(selected=SimpleNamespace(provider="gemini"))

    fake_settings = SimpleNamespace(ai_provider="gemini", build_router=lambda: FakeRouter())
    result = choose_bgm_for_moments(
        label="CORE :",
        moment_summaries=[{"index": 1, "duration_s": 5.0, "text": "we won!", "reasoning": "epic"}],
        settings=cast(object, fake_settings),  # type: ignore[arg-type]
        want_bgm=False,
        want_label=True,
    )
    assert result is not None
    assert result["label"] == "EPIC COMEBACK"
    assert "track_id" not in result
