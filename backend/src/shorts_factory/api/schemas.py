"""Pydantic request/response schemas for the FastAPI layer."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..candidates.requirements import TimelineCut
from ..generation import GenerationConfig
from ..review.model import ReviewChecklist, ReviewNote
from ..youtube.model import PrivacyStatus


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    project_type: Literal["shorts", "core"] | None = None


class ProjectSetType(BaseModel):
    project_type: Literal["shorts", "core"]


class ProjectRename(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ProjectResponse(BaseModel):
    id: str
    name: str
    status: str
    project_type: str = "shorts"
    settings: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    #: Internal storage path — present only for backward compatibility with
    #: existing tests; the frontend never displays it (hidden from UI per spec).
    storage_path: str = ""


class ProjectSummary(BaseModel):
    """Project card data: real counts from the database, never fabricated."""

    id: str
    name: str
    status: str
    project_type: str = "shorts"
    source_count: int = 0
    short_total: int = 0
    short_completed: int = 0
    short_awaiting_review: int = 0
    yt_scheduled: int = 0
    yt_published: int = 0
    created_at: datetime
    updated_at: datetime


class ProjectListResponse(BaseModel):
    projects: list[ProjectSummary]
    total: int


class JobCreate(BaseModel):
    type: str = Field(min_length=1, max_length=100)
    input_data: dict[str, Any] = Field(default_factory=dict)
    project_id: str | None = None
    idempotency_key: str | None = None
    max_attempts: int = Field(default=3, ge=1, le=10)


class JobResponse(BaseModel):
    id: str
    project_id: str | None
    type: str
    status: str
    progress: float
    attempt: int
    max_attempts: int
    worker_id: str | None
    cancel_requested: bool
    error: str | None
    input: dict[str, Any]
    output: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class QueueStatusResponse(BaseModel):
    running_job_id: str | None
    queued_count: int


class SourceVideoRegister(BaseModel):
    project_id: str = Field(min_length=1)
    filename: str = Field(min_length=1, max_length=500)
    storage_path: str = Field(min_length=1)
    media_info: dict[str, Any] = Field(default_factory=dict)


class SourceVideoResponse(BaseModel):
    id: str
    project_id: str
    filename: str
    storage_path: str
    sha256: str | None
    duration_s: float | None
    size_bytes: int | None = None
    media_info: dict[str, Any]
    #: Persisted transcript-source choice ({} = not chosen yet).
    subtitle_selection: dict[str, Any] = Field(default_factory=dict)
    status: str
    created_at: datetime
    updated_at: datetime


class SubtitleSelectionCreate(BaseModel):
    """Choose the transcript source for one analyzed source.

    ``subtitle_track`` uses the named detected track (embedded stream or
    external sidecar); ``transcription`` forces faster-whisper on the audio
    (also the only route when the source has no subtitles).
    """

    method: Literal["subtitle_track", "transcription"]
    #: Track id from GET /sources/{id}/subtitle-tracks (required when
    #: method=subtitle_track).
    track_id: str | None = None
    #: Optional spoken language code for method=transcription (empty/None = auto-detect).
    language: str | None = None


class SourceImportRequest(BaseModel):
    project_id: str = Field(min_length=1)
    source_path: str = Field(min_length=1)


class SourceUploadResponse(BaseModel):
    """Response after a successful browser-file upload."""

    id: str
    project_id: str
    filename: str
    sha256: str
    duration_s: float | None
    size_bytes: int | None
    media_info: dict[str, Any]
    status: str
    created_at: datetime
    updated_at: datetime


class HealthResponse(BaseModel):
    ok: bool
    version: str
    schema_version: int
    storage_writable: bool
    ffmpeg_available: bool | None = None
    max_upload_bytes: int | None = None  # null = unlimited


class StageStatusResponse(BaseModel):
    stage: str
    job_id: str | None = None
    status: str | None = None  # job status, or "not_started"
    progress: float = 0.0
    attempt: int = 0
    error: str | None = None
    output: dict[str, Any] = Field(default_factory=dict)


class ArtifactResponse(BaseModel):
    id: str
    kind: str
    storage_path: str
    checksum_sha256: str | None
    size_bytes: int | None
    meta: dict[str, Any]
    created_at: datetime


class AnalysisStatusResponse(BaseModel):
    source_id: str
    source_status: str
    stages: list[StageStatusResponse]
    artifacts: list[ArtifactResponse]


# ---------------------------------------------------------------------------
# Phase 3: candidate engine
# ---------------------------------------------------------------------------


class CandidateRunCreate(BaseModel):
    source_id: str = Field(min_length=1)
    requirements: dict[str, Any] = Field(default_factory=dict)


class CandidateRunResponse(BaseModel):
    id: str
    project_id: str
    source_id: str
    source_sha256: str
    requirements: dict[str, Any]
    requirements_fingerprint: str
    status: str
    counts: dict[str, Any]
    error: str | None
    created_at: str
    updated_at: str


class CandidateResponse(BaseModel):
    id: str
    run_id: str
    project_id: str
    source_id: str
    start_s: float
    end_s: float
    duration_s: float
    transcript_segment_ids: list[str]
    scene_ids: list[str]
    text: str
    generation_method: str = "transcript_window"
    status: str
    signals: dict[str, Any] | None
    ai_evaluation: dict[str, Any] | None
    final_score: float | None
    score_breakdown: dict[str, Any] | None
    rank: int | None
    rejection_reason: str | None
    created_at: str


class CandidateRunStartResponse(BaseModel):
    run: CandidateRunResponse
    job: JobResponse


class VersionInfo(BaseModel):
    """Where a short sits in its version lineage (meta.version)."""

    version_number: int
    parent_short_id: str | None = None
    lineage: list[str] = Field(default_factory=list)


class ReviewResponse(BaseModel):
    """Typed view of the review record (computed publishability is separate —
    see ``GET /shorts/{id}/publishable``)."""

    status: str
    reviewer: str
    created_at: str
    updated_at: str
    reviewed_at: str | None = None
    reason: str = ""
    requested_changes: str = ""
    notes: str = ""
    note_items: list[ReviewNote] = Field(default_factory=list)
    checklist: ReviewChecklist = Field(default_factory=ReviewChecklist)
    approved_at: str | None = None
    rating: int | None = None


class ShortCreate(BaseModel):
    """Request a short for a selected candidate. Base requirements come from
    the originating candidate run (not caller-supplied) so the short stays
    traceable to the exact selection criteria; ``config`` carries the
    Generate Short configuration form (duration bounds, video style,
    narration, audio balance, generation options) on top of them."""

    candidate_id: str
    config: GenerationConfig | None = None


class AnalyzeSourceRequest(BaseModel):
    """Optional timeline cut hints passed when starting source analysis."""

    timeline_cuts: list[TimelineCut] = Field(default_factory=list)
    intro_skip_s: float = Field(default=0.0, ge=0.0)
    outro_skip_s: float = Field(default=0.0, ge=0.0)
    force: bool = Field(
        default=False, description="Override duplicate scene check and force short creation"
    )


class EpisodeRecapCreate(BaseModel):
    """Request a full-episode story recap short (30-180s) with optional intro/outro trimming."""

    duration_s: float = Field(
        default=50.0,
        ge=20.0,
        le=180.0,
        description="Target duration in seconds (default 50.0s for Shorts < 60s)",
    )
    intro_skip_s: float = Field(default=0.0, ge=0.0)
    outro_skip_s: float = Field(default=0.0, ge=0.0)
    timeline_cuts: list[TimelineCut] = Field(
        default_factory=list, description="Arbitrary time cuts (mid-intros, ads, outros) to exclude"
    )
    custom_instruction: str = ""
    #: Optional style/narration/audio choices (same form as single Shorts
    #: and batches). Recap duration is carried by ``duration_s``; duration
    #: fields in ``config`` are ignored here.
    config: GenerationConfig | None = None


class AnalyzeSourceRequest(BaseModel):
    """Optional timeline cut hints passed when starting source analysis."""

    timeline_cuts: list[TimelineCut] = Field(default_factory=list)
    intro_skip_s: float = Field(default=0.0, ge=0.0)
    outro_skip_s: float = Field(default=0.0, ge=0.0)


class ShortResponse(BaseModel):
    id: str
    project_id: str
    source_id: str
    candidate_id: str
    run_id: str
    status: str
    error: str | None
    requirements: dict[str, Any]
    narration: dict[str, Any] | None
    narration_fingerprint: str | None
    tts_fingerprint: str | None
    audio_fingerprint: str | None
    render_fingerprint: str | None
    output_path: str | None
    meta: dict[str, Any] | None
    created_at: str
    updated_at: str
    # Phase 7: populated from meta.version / meta.review when present
    version: VersionInfo | None = None
    review: ReviewResponse | None = None


class ShortStartResponse(BaseModel):
    short: ShortResponse
    job: JobResponse
    companion_short: ShortResponse | None = None
    companion_job: JobResponse | None = None


# ---------------------------------------------------------------------------
# Phase 7: review, approval, versioning
# ---------------------------------------------------------------------------


class ReviewStartRequest(BaseModel):
    reviewer: str = Field(default="local-reviewer", min_length=1, max_length=100)


class ReviewApproveRequest(BaseModel):
    """Approval carries the full checklist; the server refuses unless every
    critical item is checked (the UI cannot fake an approval)."""

    checklist: ReviewChecklist
    reviewer: str = Field(default="local-reviewer", min_length=1, max_length=100)
    notes: str = Field(default="", max_length=4000)
    note_items: list[ReviewNote] = Field(default_factory=list)
    rating: int | None = Field(default=None, ge=0, le=5)
    force: bool = Field(
        default=False, description="Override duplicate content approval check if true"
    )


class ReviewRejectRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=4000)
    reviewer: str = Field(default="local-reviewer", min_length=1, max_length=100)
    notes: str = Field(default="", max_length=4000)
    note_items: list[ReviewNote] = Field(default_factory=list)
    rating: int | None = Field(default=None, ge=0, le=5)


class ReviewRequestChangesRequest(BaseModel):
    requested_changes: str = Field(min_length=1, max_length=4000)
    reviewer: str = Field(default="local-reviewer", min_length=1, max_length=100)
    notes: str = Field(default="", max_length=4000)
    note_items: list[ReviewNote] = Field(default_factory=list)


class ReviewNotesRequest(BaseModel):
    notes: str = Field(min_length=1, max_length=4000)
    note_items: list[ReviewNote] | None = None


class RegenerateRequest(BaseModel):
    """Feedback is injected into the existing AI narration path
    (custom_instruction); an empty string regenerates with no new guidance."""

    requested_changes: str = Field(default="", max_length=4000)


class EditScriptRequest(BaseModel):
    """Positional replacement of each segment's text; must match the current
    segment count (beat structure is preserved, only the words change)."""

    segments: list[str] = Field(min_length=1)


class PublishableResponse(BaseModel):
    """Result of the single authoritative publishability gate."""

    short_id: str
    publishable: bool
    reasons: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# YouTube (Phase 8)
# ---------------------------------------------------------------------------


class YouTubeConnectionStatusResponse(BaseModel):
    status: str  # connected | disconnected
    channel_id: str | None = None
    channel_title: str | None = None
    channel_thumbnail_url: str | None = None
    connected_at: str | None = None


class YouTubeChannelResponse(BaseModel):
    channel_id: str
    channel_title: str
    channel_thumbnail_url: str | None = None
    connected_at: str | None = None


class YouTubeUploadResponse(BaseModel):
    id: str
    short_id: str
    status: str
    youtube_video_id: str | None = None
    title: str | None = None
    description: str | None = None
    tags: list[str] = Field(default_factory=list)
    category_id: str | None = None
    privacy_status: str | None = None
    failure_reason: str | None = None
    error_kind: str | None = None
    thumbnail_status: str | None = None
    thumbnail_error: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    youtube_response: dict[str, Any] = Field(default_factory=dict)


class YouTubeUploadCreate(BaseModel):
    title: str | None = None
    description: str | None = None
    tags: list[str] | str | None = None
    category_id: str | None = None
    privacy_status: PrivacyStatus | None = None
    self_declared_made_for_kids: bool | None = None
    playlist_id: str | None = None
    force: bool = False


class YouTubeAddToPlaylistRequest(BaseModel):
    playlist_id: str = Field(min_length=1)


class YouTubeScheduleCreate(BaseModel):
    """Scheduling request: wall-clock parts + IANA timezone. The server
    normalizes to UTC — the client never sends a UTC timestamp, so there is
    no silent client-side conversion (ADR-021 §Timezone handling)."""

    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    time: str = Field(pattern=r"^\d{2}:\d{2}$")
    timezone: str = Field(min_length=1, max_length=64)
    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    category_id: str | None = None
    self_declared_made_for_kids: bool | None = None


class YouTubeScheduleResponse(BaseModel):
    id: str
    short_id: str
    version_number: int
    upload_id: str | None = None
    youtube_video_id: str | None = None
    state: str
    scheduled_at_utc: str
    timezone: str
    privacy_status: str
    title: str | None = None
    description: str | None = None
    tags: list[str] = Field(default_factory=list)
    category_id: str | None = None
    failure_reason: str | None = None
    error_kind: str | None = None
    published_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class YouTubeScheduleCreateResponse(BaseModel):
    schedule: YouTubeScheduleResponse
    created: bool


# ── YouTube metadata (AI-generated, human-editable before publish) ──────


class MetadataResponse(BaseModel):
    """Stored YouTube metadata + honest provenance.

    ``state``: ``none`` (nothing generated or saved yet), ``queued`` (a
    generation job is active — ``job_state`` carries its live status),
    ``generated`` (AI result, awaiting human review), ``manual`` (edited
    by a human since), ``error`` (last generation attempt failed).
    """

    title: str | None = None
    description: str | None = None
    tags: list[str] = Field(default_factory=list)
    title_suggestions: list[str] = Field(default_factory=list)
    state: str
    error: str | None = None
    provider: str | None = None
    model: str | None = None
    prompt_id: str | None = None
    prompt_version: int | None = None
    at: str | None = None
    job_state: str | None = None


class MetadataGenerateResponse(BaseModel):
    """202 body: the enqueued generation job."""

    job_id: str
    state: str


class MetadataUpdateRequest(BaseModel):
    """Partial human edit of the stored metadata (fields omitted = keep)."""

    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None


# ── Storage Management & Cleanup ──────────────────────────────────────


class StorageCategoryStats(BaseModel):
    bytes: int
    human_size: str
    file_count: int


class StorageStatsResponse(BaseModel):
    media_root: str
    temp_dir: str
    disk_total_bytes: int
    disk_free_bytes: int
    disk_total_human: str
    disk_free_human: str
    disk_used_pct: float
    total_app_bytes: int
    total_app_human: str
    sources: StorageCategoryStats
    renders: StorageCategoryStats
    narration: StorageCategoryStats
    analysis: StorageCategoryStats
    temp_and_scratch: StorageCategoryStats
    uploaded_reclaimable_bytes: int
    uploaded_reclaimable_human: str
    uploaded_shorts_count: int


class StorageCleanRequest(BaseModel):
    clean_temp: bool = True
    clean_uploaded_shorts: bool = False


class StorageCleanResponse(BaseModel):
    freed_bytes: int
    freed_human: str
    files_removed: int
    cleaned_temp_files: int
    cleaned_uploaded_shorts: int
