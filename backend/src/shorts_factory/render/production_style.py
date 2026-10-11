"""Production Style Specification and Reference-Matched Quality Model.

This module provides a typed, validated, and reproducible representation of
the reference production style derived from professional YouTube Shorts.

The ReferenceStyleProfile defines:
- Vertical composition & framing geometry
- Visual pacing & cut frequency
- Punch-in / zoom editorial rules
- Shorts-native caption styling & grouping
- Audio balance & dynamic sidechain ducking
- Narrator delivery & pacing
- Hook, payoff, and ending structure
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from ..media.hashing import stable_fingerprint

#: Version of the production style spec.
PRODUCTION_STYLE_VERSION = 1


class FramingMode(StrEnum):
    """How source footage is framed onto the 9:16 vertical canvas."""

    #: Elevated card presentation with dedicated header and caption safe areas.
    PRESENTATION_CARD = "presentation_card"
    #: Smart subject-aware crop driven by vision tracking.
    SMART = "smart"
    #: Scale-to-fill canvas with center crop (sharp foreground, no border).
    FULL_BLEED = "full_bleed"
    #: Centered video with Gaussian-blurred background fill.
    CENTERED = "centered"
    #: Pinned to top of canvas, reserved caption space below.
    TOP_BOTTOM = "top_bottom"


class CaptionPosition(StrEnum):
    """Vertical placement of burned captions."""

    LOWER_MIDDLE = "lower-middle"
    LOWER_THIRD = "lower-third"
    CENTER = "center"


@dataclass(frozen=True)
class VisualPacingSpec:
    """Rules for visual cuts and pacing."""

    #: Target average duration per visual beat / shot (seconds).
    avg_beat_duration_s: float = 2.5
    #: Minimum shot duration before a cut is allowed (seconds).
    min_shot_duration_s: float = 1.5
    #: Maximum shot duration before a visual reset is recommended (seconds).
    max_shot_duration_s: float = 4.5
    #: Target shot count for a ~30s short.
    target_shot_count_range: tuple[int, int] = (4, 8)
    #: Default transition between shots.
    default_transition: Literal["", "fade", "dissolve"] = ""
    #: Transition duration when applied (seconds).
    transition_duration_s: float = 0.35


@dataclass(frozen=True)
class ZoomSpec:
    """Rules for punch-in / zoom behaviors."""

    #: Default scale (1.0 = no zoom).
    base_scale: float = 1.0
    #: Punch-in scale for reactions and key objects.
    reaction_punch_scale: float = 1.25
    #: Punch-in scale for the hook or payoff moment.
    payoff_punch_scale: float = 1.35
    #: Maximum allowable digital zoom to preserve sharpness.
    max_punch_scale: float = 1.50
    #: Maximum fraction of shots in a short that should have punch-ins.
    max_punch_ratio: float = 0.50


@dataclass(frozen=True)
class CaptionStyleSpec:
    """Shorts-native caption presentation and grouping specification."""

    #: Maximum words displayed in a single caption event (punchy bursts).
    max_words: int = 3
    #: Maximum characters in a single caption event.
    max_chars: int = 24
    #: Minimum display time per caption event (seconds).
    min_duration_s: float = 0.35
    #: Maximum display time per caption event (seconds).
    max_duration_s: float = 1.8
    #: Maximum display lines.
    max_lines: int = 2
    #: Font family.
    font: str = "DejaVu Sans"
    #: Font size (points at 1080x1920 reference).
    font_size: int = 68
    #: Primary text color (hex).
    primary_color: str = "#FFFFFF"
    #: Outline/stroke color (hex).
    outline_color: str = "#000000"
    #: Outline width (pixels).
    outline_width: int = 5
    #: Whether text has drop shadow.
    shadow: bool = True
    #: Whether text is rendered in bold.
    bold: bool = True
    #: Whether text is rendered in italic.
    italic: bool = True
    #: Highlight color for keyword emphasis (hex).
    highlight_color: str = "#FFE600"
    #: Placement position.
    position: CaptionPosition = CaptionPosition.LOWER_MIDDLE
    #: Bottom safe area margin (pixels at 1080x1920).
    margin_bottom: int = 480
    #: Top safe area margin (pixels at 1080x1920).
    margin_top: int = 144
    #: Left/Right margin (pixels at 1080x1920).
    margin_horizontal: int = 80


@dataclass(frozen=True)
class AudioDuckingSpec:
    """Audio composition and dynamic sidechain ducking specification."""

    #: Voiceover narration volume multiplier.
    narration_volume: float = 1.0
    #: Source background bed volume multiplier during pauses.
    source_volume: float = 0.18
    #: Whether sidechain ducking is enabled.
    ducking_enabled: bool = True
    #: Audio detection threshold to trigger ducking (0..1).
    ducking_threshold: float = 0.08
    #: Compression ratio applied to source bed when voice speaks.
    ducking_ratio: float = 4.0
    #: Attack time for ducking onset (milliseconds).
    ducking_attack_ms: float = 20.0
    #: Release time for source audio recovery when voice pauses (milliseconds).
    ducking_release_ms: float = 250.0


@dataclass(frozen=True)
class NarratorProfileSpec:
    """Voiceover delivery and speech pacing specification."""

    #: Configured voice model filename or path.
    voice_model: str = "runtime/piper-voices/en_US-ryan-high.onnx"
    #: Target speech rate (words per minute).
    target_wpm: float = 175.0
    #: Maximum speech rate ceiling when tightening timing (words per minute).
    max_wpm: float = 200.0
    #: Piper length-scale factor (<1 = faster, >1 = slower).
    piper_length_scale: float = 0.92
    #: Silence inserted between sentences (seconds).
    sentence_silence_s: float = 0.20
    #: Editorial tone.
    tone: str = "confident_storyteller"


@dataclass(frozen=True)
class ProductionStyle:
    """Complete, unified production style specification."""

    name: str = "reference_matched"
    version: int = PRODUCTION_STYLE_VERSION
    framing: FramingMode = FramingMode.PRESENTATION_CARD
    pacing: VisualPacingSpec = field(default_factory=VisualPacingSpec)
    zoom: ZoomSpec = field(default_factory=ZoomSpec)
    captions: CaptionStyleSpec = field(default_factory=CaptionStyleSpec)
    audio: AudioDuckingSpec = field(default_factory=AudioDuckingSpec)
    narrator: NarratorProfileSpec = field(default_factory=NarratorProfileSpec)

    def fingerprint(self) -> str:
        """Stable hash of effective production style settings."""
        return stable_fingerprint({
            "name": self.name,
            "version": self.version,
            "framing": self.framing.value,
            "pacing": {
                "avg_beat": self.pacing.avg_beat_duration_s,
                "min_shot": self.pacing.min_shot_duration_s,
                "max_shot": self.pacing.max_shot_duration_s,
            },
            "zoom": {
                "reaction_punch": self.zoom.reaction_punch_scale,
                "payoff_punch": self.zoom.payoff_punch_scale,
            },
            "captions": {
                "max_words": self.captions.max_words,
                "font_size": self.captions.font_size,
                "primary_color": self.captions.primary_color,
                "highlight_color": self.captions.highlight_color,
                "bold": self.captions.bold,
                "italic": self.captions.italic,
            },
            "audio": {
                "narration_volume": self.audio.narration_volume,
                "source_volume": self.audio.source_volume,
                "ducking": self.audio.ducking_enabled,
                "ratio": self.audio.ducking_ratio,
            },
            "narrator": {
                "target_wpm": self.narrator.target_wpm,
                "length_scale": self.narrator.piper_length_scale,
            },
        })


#: Authoritative reference style profile extracted from reference Short 2.mp4.
REFERENCE_STYLE_PROFILE = ProductionStyle(
    name="reference_matched",
    framing=FramingMode.PRESENTATION_CARD,
    pacing=VisualPacingSpec(
        avg_beat_duration_s=2.5,
        min_shot_duration_s=1.5,
        max_shot_duration_s=4.5,
    ),
    zoom=ZoomSpec(
        reaction_punch_scale=1.20,
        payoff_punch_scale=1.30,
        max_punch_scale=1.40,
    ),
    captions=CaptionStyleSpec(
        max_words=3,
        max_chars=22,
        min_duration_s=0.35,
        max_duration_s=1.8,
        font_size=68,
        bold=True,
        italic=True,
        primary_color="#FFFFFF",
        outline_color="#000000",
        outline_width=5,
        highlight_color="#FFE600",
        margin_bottom=480,
    ),
    audio=AudioDuckingSpec(
        narration_volume=1.0,
        source_volume=0.20,
        ducking_enabled=True,
        ducking_threshold=0.08,
        ducking_ratio=4.0,
        ducking_attack_ms=20.0,
        ducking_release_ms=250.0,
    ),
    narrator=NarratorProfileSpec(
        voice_model="runtime/piper-voices/en_US-ryan-high.onnx",
        target_wpm=175.0,
        max_wpm=200.0,
        piper_length_scale=0.92,
        sentence_silence_s=0.20,
    ),
)

#: Authoritative style profile extracted from reference anime explainer 1.mp4.
ANIME_RECAP_STYLE_PROFILE = ProductionStyle(
    name="anime_recap",
    framing=FramingMode.CENTERED,
    pacing=VisualPacingSpec(
        avg_beat_duration_s=2.0,
        min_shot_duration_s=1.0,
        max_shot_duration_s=3.5,
    ),
    zoom=ZoomSpec(
        reaction_punch_scale=1.0,
        payoff_punch_scale=1.0,
        max_punch_scale=1.0,
    ),
    captions=CaptionStyleSpec(
        max_words=4,
        max_chars=24,
        min_duration_s=0.30,
        max_duration_s=1.5,
        font_size=64,
        bold=True,
        italic=False,
        primary_color="#FFFFFF",
        outline_color="#000000",
        outline_width=4,
        highlight_color="#FFE600",
        margin_bottom=220,
    ),
    audio=AudioDuckingSpec(
        narration_volume=1.0,
        source_volume=0.08,
        ducking_enabled=True,
        ducking_threshold=0.08,
        ducking_ratio=4.0,
        ducking_attack_ms=15.0,
        ducking_release_ms=200.0,
    ),
    narrator=NarratorProfileSpec(
        voice_model="runtime/piper-voices/en_US-ryan-high.onnx",
        target_wpm=260.0,
        max_wpm=300.0,
        piper_length_scale=0.80,
        sentence_silence_s=0.08,
        tone="fast_anime_explainer",
    ),
)

#: High-retention style profile for algorithm-optimized viral hook Shorts.
VIRAL_HOOK_STYLE_PROFILE = ProductionStyle(
    name="viral_hook",
    framing=FramingMode.CENTERED,
    pacing=VisualPacingSpec(
        avg_beat_duration_s=2.0,
        min_shot_duration_s=1.0,
        max_shot_duration_s=3.0,
    ),
    zoom=ZoomSpec(
        reaction_punch_scale=1.25,
        payoff_punch_scale=1.30,
        max_punch_scale=1.35,
    ),
    captions=CaptionStyleSpec(
        max_words=4,
        max_chars=24,
        min_duration_s=0.30,
        max_duration_s=1.5,
        font_size=64,
        bold=True,
        italic=False,
        primary_color="#FFFFFF",
        outline_color="#000000",
        outline_width=4,
        highlight_color="#FFE600",
        margin_bottom=220,
    ),
    audio=AudioDuckingSpec(
        narration_volume=1.0,
        source_volume=0.10,
        ducking_enabled=True,
        ducking_threshold=0.08,
        ducking_ratio=4.0,
        ducking_attack_ms=15.0,
        ducking_release_ms=200.0,
    ),
    narrator=NarratorProfileSpec(
        voice_model="runtime/piper-voices/en_US-ryan-high.onnx",
        target_wpm=175.0,
        max_wpm=200.0,
        piper_length_scale=0.90,
        sentence_silence_s=0.10,
        tone="viral_hook",
    ),
)

