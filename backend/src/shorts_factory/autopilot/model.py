"""Pydantic models and schemas for Autonomous Folder-to-Channel Autopilot."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

AUTOPILOT_SCHEMA_VERSION = 1


class ShortTypeSelection(BaseModel):
    """Configuration for types of Shorts to generate per episode."""

    enable_hindi_recap: bool = Field(
        default=True,
        description="Generate full-story recap Short in Hindi (75s, Pratham voice)",
    )
    enable_english_recap: bool = Field(
        default=True,
        description="Generate full-story recap Short in English (75s, Ryan voice)",
    )
    enable_action_clips: bool = Field(
        default=True,
        description="Extract exciting high-action/chase scene clips with original audio",
    )
    action_clips_count: int = Field(default=1, ge=0, le=5)

    enable_comedy_clips: bool = Field(
        default=True,
        description="Extract hilarious comedy/gag scene clips with original audio",
    )
    comedy_clips_count: int = Field(default=1, ge=0, le=5)

    enable_dialogue_punchlines: bool = Field(
        default=False,
        description="Extract short punchy character dialogue moments (15-30s)",
    )
    dialogue_punchlines_count: int = Field(default=1, ge=0, le=5)

    hindi_voice: str = Field(default="hi_IN-pratham-medium")
    english_voice: str = Field(default="en_US-ryan-high")
    recap_duration_s: float = Field(default=75.0, ge=45.0, le=120.0)
    clip_duration_s: float = Field(default=35.0, ge=15.0, le=60.0)

    def total_shorts_per_episode(self) -> int:
        """Calculate the total number of Shorts generated per episode."""
        count = 0
        if self.enable_hindi_recap:
            count += 1
        if self.enable_english_recap:
            count += 1
        if self.enable_action_clips:
            count += self.action_clips_count
        if self.enable_comedy_clips:
            count += self.comedy_clips_count
        if self.enable_dialogue_punchlines:
            count += self.dialogue_punchlines_count
        return max(1, count)


class AutopilotConfig(BaseModel):
    """Configuration for an autonomous folder-to-channel autopilot run."""

    folder_path: str = Field(
        description="Absolute path to directory containing episode video files"
    )
    project_name: str = Field(default="Autopilot Channel")
    intro_skip_s: float = Field(
        default=90.0, ge=0.0, description="Seconds to skip at start (opening theme)"
    )
    outro_skip_s: float = Field(
        default=30.0, ge=0.0, description="Seconds to skip at end (credits)"
    )
    short_types: ShortTypeSelection = Field(default_factory=ShortTypeSelection)

    # Subtitle / transcript settings
    subtitle_preference: str = Field(
        default="english",
        description=("Preferred subtitle source: 'english', 'hindi', "
                     "'first_available', 'whisper_asr', or track ID"),
    )

    # Publishing settings
    daily_target: int = Field(
        default=3, ge=1, le=10, description="Target Shorts to publish per day"
    )
    publish_time_slots: list[str] = Field(
        default=["09:30", "14:30", "19:30"],
        description="Local HH:MM peak viewing time slots",
    )
    random_jitter_minutes: int = Field(
        default=15, ge=0, le=45, description="Random jitter in minutes"
    )
    start_date: str | None = Field(default=None, description="Start date YYYY-MM-DD or today")
    timezone: str = Field(default="Asia/Kolkata")
    playlist_id: str | None = Field(
        default=None, description="Optional YouTube playlist ID to add videos to"
    )
    auto_publish: bool = Field(
        default=True, description="Schedule uploads directly to YouTube on autopilot"
    )
    privacy: Literal["public", "unlisted", "private"] = Field(default="public")


EpisodeStatus = Literal[
    "discovered",
    "registered",
    "validated",
    "analyzing",
    "analyzed",
    "ingested",
    "processing",
    "completed",
    "failed",
]


class EpisodeScanItem(BaseModel):
    """One discovered episode video file in the scanned folder."""

    filename: str
    filepath: str
    file_size_bytes: int
    duration_s: float | None = None
    sha256: str | None = None
    source_id: str | None = None
    status: EpisodeStatus = "discovered"
    shorts_count: int = 0
    already_processed: bool = False
    existing_shorts_types: list[str] = Field(default_factory=list)
    existing_shorts_count: int = 0
    error: str | None = None
    detected_subtitles: list[dict[str, Any]] = Field(default_factory=list)
    selected_subtitle: str | None = None
    has_subtitles: bool = False


class AutopilotScanResponse(BaseModel):
    """Response returned when scanning an episodes folder."""

    folder_path: str
    is_valid_dir: bool
    total_episodes_found: int
    episodes: list[EpisodeScanItem]
    estimated_shorts_total: int
    estimated_publishing_days: float


class AutopilotShortSpec(BaseModel):
    """Specification for one Short generated by the autopilot recipe."""

    spec_id: str
    kind: Literal[
        "hindi_recap",
        "english_recap",
        "action_clip",
        "comedy_clip",
        "dialogue_punchline",
    ]
    title_prefix: str
    language: str
    voice: str | None = None
    render_profile: str
    target_duration_s: float
    source_volume: float
    narration_volume: float
    speech_rate: float = 1.0


class AutopilotState(BaseModel):
    """Live state of an autopilot run."""

    schema_version: int = AUTOPILOT_SCHEMA_VERSION
    run_id: str
    project_id: str
    status: Literal[
        "idle",
        "scanning",
        "running",
        "paused",
        "completed",
        "failed",
    ] = "idle"
    config: AutopilotConfig
    episodes: list[EpisodeScanItem] = Field(default_factory=list)
    total_episodes: int = 0
    episodes_analyzed_count: int = 0
    current_episode_index: int = 0
    current_episode_name: str = ""
    current_step: str = ""
    shorts_generated_count: int = 0
    shorts_rendering_count: int = 0
    shorts_queued_count: int = 0
    shorts_completed_count: int = 0
    shorts_failed_count: int = 0
    shorts_scheduled_count: int = 0
    shorts_published_count: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    error: str | None = None
