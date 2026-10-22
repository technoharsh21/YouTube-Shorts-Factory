"""Pydantic request/response schemas for the FastAPI layer."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..candidates.requirements import TimelineCut
from ..candidates.scoring import ScoringWeights
from ..generation import GenerationConfig
from ..review.model import ReviewChecklist, ReviewNote
from ..youtube.model import PrivacyStatus


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ProjectRename(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ProjectResponse(BaseModel):
    id: str
    name: str
    status: str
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
    pinned_comment: str | None = None
    playlist_id: str | None = None
    force: bool = False


class YouTubeAddToPlaylistRequest(BaseModel):
    playlist_id: str = Field(min_length=1)


class YouTubeCommentCreate(BaseModel):
    text: str = Field(min_length=1, max_length=10000)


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
    pinned_comment: str | None = None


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


class OpenShortsStatusResponse(BaseModel):
    """Connectivity view — enabled flag + reachability. Base URL is
    user-configured (not secret); the API key never appears."""

    enabled: bool
    reachable: bool
    detail: str = ""


class OpenShortsProcessRequest(BaseModel):
    source_id: str
    output_format: str = Field(default="auto", pattern=r"^(auto|vertical|horizontal|square)$")


class ExternalJobResponse(BaseModel):
    id: str
    provider: str
    project_id: str
    external_job_id: str | None = None
    status: str
    request: dict[str, Any] | None = None
    result: dict[str, Any] | None = None
    imported_source_ids: list[str] = Field(default_factory=list)
    failure_reason: str | None = None
    error_kind: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    submitted_at: str | None = None
    completed_at: str | None = None


class OpenShortsProcessResponse(BaseModel):
    external_job: ExternalJobResponse
    created: bool
    retried: bool


# ---------------------------------------------------------------------------
# Phase 10: Offline AI workflow
# ---------------------------------------------------------------------------


class OfflineExportRequest(BaseModel):
    run_id: str = Field(min_length=1)
    job_type: str = Field(min_length=1, max_length=50, description="evaluate | narrate")
    provider: str = Field(default="", max_length=50)
    model: str = Field(default="", max_length=200)
    capabilities: list[str] = Field(default_factory=lambda: ["text_only", "structured_json"])
    base_url: str = Field(default="", max_length=500)


class OfflineExportResponse(BaseModel):
    offline_job_id: str
    package_id: str
    package_path: str
    package_sha256: str
    package_size: int
    candidate_count: int
    manifest: dict[str, Any]


class OfflineJobResponse(BaseModel):
    id: str
    project_id: str
    run_id: str
    source_sha256: str
    job_type: str
    prompt_id: str
    prompt_version: int
    provider: str
    model: str
    candidate_ids: list[str]
    status: str
    request_summary: dict[str, Any]
    result: dict[str, Any] | None = None
    provenance: dict[str, Any] | None = None
    package_path: str | None = None
    package_sha256: str | None = None
    result_package_path: str | None = None
    result_package_sha256: str | None = None
    failure_reason: str | None = None
    error_kind: str | None = None
    created_at: str
    updated_at: str


class OfflineImportRequest(BaseModel):
    offline_job_id: str = Field(min_length=1)
    result_package_path: str = Field(min_length=1, description="absolute path to the result ZIP")


class OfflineImportResponse(BaseModel):
    success: bool
    offline_job_id: str
    package_id: str
    candidates_updated: int
    narration_scripts_created: int
    provenance: dict[str, Any]
    validation_errors: list[str]
    warnings: list[str]


class OfflinePackageInspectResponse(BaseModel):
    package_type: str
    schema_version: int
    package_id: str
    job_id: str
    project_id: str
    source_sha256: str
    created_at: str
    app_version: str
    required_pipeline_stage: str
    prompt_id: str
    prompt_version: int
    provider: dict[str, Any] | None = None
    file_count: int
    total_size: int
    files: list[dict[str, Any]]
    source_job_id: str = ""
    source_package_sha256: str = ""
    archive_valid: bool = False
    error: str | None = None


# ---------------------------------------------------------------------------
# Phase 11: Batch optimization / multi-Short generation
# ---------------------------------------------------------------------------


class BatchRequirementsSchema(BaseModel):
    """Requirements applied to all shorts in a batch."""

    min_duration_s: float = Field(default=15.0, gt=0, le=600)
    max_duration_s: float = Field(default=60.0, gt=0, le=600)
    content_type: str = Field(default="interesting")
    language: str = Field(default="en", min_length=2, max_length=10)
    custom_instruction: str = Field(default="")
    narration_preference: Literal["any", "narrated", "original_audio"] = "any"
    tone: str = Field(default="")
    exclude: list[str] = Field(default_factory=list)
    scoring_weights: ScoringWeights = Field(default_factory=ScoringWeights)


class BatchSelectionConfigSchema(BaseModel):
    """Override for the diversity-aware selection algorithm."""

    iou_threshold: float = Field(default=0.6, gt=0, le=1)
    containment_threshold: float = Field(default=0.85, gt=0, le=1)
    scene_reuse_penalty: float = Field(default=0.15, ge=0, le=1)
    max_per_scene: int = Field(default=3, ge=1, le=10)
    prefer_content_diversity: bool = Field(default=True)
    prefer_duration_diversity: bool = Field(default=False)


class BatchCreate(BaseModel):
    """Request a batch of Shorts from one source using existing candidates."""

    source_id: str = Field(min_length=1, description="Source video ID")
    run_id: str = Field(min_length=1, description="Candidate run ID to draw from")
    count: int = Field(ge=1, le=50, description="Requested number of Shorts")
    requirements: BatchRequirementsSchema = Field(
        default_factory=BatchRequirementsSchema,
        description="Content requirements for all Shorts in the batch",
    )
    selection_config: BatchSelectionConfigSchema | None = Field(
        default=None,
        description="Override selection algorithm config",
    )
    #: Style/narration/audio/option choices from the shared Generate Short
    #: form. Applied to EVERY short the batch produces (stored on the batch
    #: requirements, which each short row inherits) — single-Short and batch
    #: generation therefore run through the identical config path.
    config: GenerationConfig | None = Field(
        default=None,
        description="Generation settings applied to all shorts in the batch",
    )


class BatchProgressSchema(BaseModel):
    """Progress derived from batch_items rows."""

    requested: int = 0
    selected: int = 0
    narrating: int = 0
    tts: int = 0
    rendering: int = 0
    completed: int = 0
    failed: int = 0
    cancelled: int = 0
    pending: int = 0

    @property
    def processing(self) -> int:
        return self.narrating + self.tts + self.rendering

    @property
    def total(self) -> int:
        return self.requested


class BatchItemSchema(BaseModel):
    """One candidate in the batch (selected or rejected)."""

    id: str
    candidate_id: str
    short_id: str | None = None
    status: str
    error: str | None = None
    base_score: float | None = None
    diversity_bonus: float = 0.0
    overlap_penalty: float = 0.0
    scene_penalty: float = 0.0
    selection_score: float = 0.0
    selection_reason: str = ""
    rejection_reason: str = ""
    start_s: float = 0.0
    end_s: float = 0.0
    duration_s: float = 0.0
    scene_ids: list[str] = Field(default_factory=list)


class BatchResponse(BaseModel):
    """Full batch record with progress."""

    id: str
    project_id: str
    source_id: str
    run_id: str
    requested_count: int
    requirements: dict[str, Any]
    requirements_fingerprint: str
    selection_config: dict[str, Any]
    status: str
    error: str | None = None
    progress: BatchProgressSchema
    provenance: dict[str, Any]
    created_at: str
    updated_at: str
    completed_at: str | None = None


class BatchStartResponse(BaseModel):
    """Response when a batch is created."""

    batch: BatchResponse
    job_id: str


class BatchListResponse(BaseModel):
    """List of batches for a project."""

    batches: list[BatchResponse]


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
    pinned_comment: str | None = None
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
    pinned_comment: str | None = None


# ── Production Pack (Multi-Format 1-Click Generation) ─────────────────


class ProductionPackCreate(BaseModel):
    """Configuration for 1-Click Multi-Format Omni-Production Pack generation."""

    include_hindi_moments: bool = False
    hindi_moments_count: int = Field(default=5, ge=1, le=10)
    include_english_moments: bool = True
    english_moments_count: int = Field(default=5, ge=1, le=10)
    include_hindi_recap: bool = False
    include_english_recap: bool = True
    recap_duration_s: float = Field(
        default=50.0,
        ge=20.0,
        le=180.0,
        description="Target duration for recaps in seconds (default 50.0s)",
    )
    include_popular_dialogues: bool = True
    dialogues_count: int = Field(default=2, ge=1, le=5)
    include_promo_teasers: bool = True
    teasers_count: int = Field(default=2, ge=1, le=5)

    intro_skip_s: float = Field(default=0.0, ge=0.0)
    outro_skip_s: float = Field(default=0.0, ge=0.0)
    timeline_cuts: list[TimelineCut] = Field(
        default_factory=list, description="Arbitrary time cuts (mid-intros, ads, outros) to exclude"
    )
    render_framing: Literal[
        "centered",
        "smart",
        "full_bleed",
        "blurred_background",
        "top_bottom",
        "presentation",
        "card",
        "custom_template",
        "window_60",
    ] = "centered"
    render_encoder: Literal["cpu", "nvenc", "auto"] = "cpu"
    captions_enabled: bool = True

    hindi_voice: str | None = None
    english_voice: str | None = None
    narration_preference: Literal["any", "narrated", "original_audio"] = "any"

    # Shared framing, branding and generation options; format-specific audio
    # and language settings remain owned by each pack item.
    config: GenerationConfig | None = None


class PackShortItem(BaseModel):
    short_id: str
    #: Category: "hindi_moment", "english_moment", "hindi_recap",
    #: "english_recap", "popular_dialogue", "promo_teaser"
    category: str
    language: str
    duration_s: float
    start_s: float
    end_s: float
    title: str = ""


class ProductionPackResponse(BaseModel):
    batch_id: str
    source_id: str
    project_id: str
    total_shorts_queued: int
    items: list[PackShortItem]
    created_at: str
    shortages: dict[str, int] = Field(default_factory=dict)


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
