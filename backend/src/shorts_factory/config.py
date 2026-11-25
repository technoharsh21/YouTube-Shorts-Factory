"""Typed, validated application configuration.

All settings come from environment variables (prefix ``SSF_``) or a local
``.env`` file. Secrets (AI tokens) must never be hard-coded; they are typed as
``SecretStr`` so accidental logging exposes only a mask.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["development", "test", "production"]

if TYPE_CHECKING:
    from shorts_factory.subtitles.model import (
        CaptionGroupingConfig,
        CaptionStyle,
    )

    from .ai.router import AIRouter


class Settings(BaseSettings):
    """Application settings. Environment variables win over .env defaults."""

    model_config = SettingsConfigDict(
        env_prefix="SSF_",
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Application
    app_env: AppEnv = "development"
    log_level: str = "INFO"

    # Storage
    db_path: Path = Path("storage/shorts_factory.db")
    media_root: Path = Path("storage/media")
    temp_dir: Path = Path("storage/tmp")
    core_rvc_python: Path = Path("storage/rvc-venv/bin/python")

    # AI provider (Phase 3: providers are live; keys never logged)
    ai_provider: str = "none"  # none|mock|qwen|gemini|ollama|openai-compatible
    ai_model: str = ""
    ai_base_url: str = ""
    ai_api_key: SecretStr | None = None
    #: Local hard caps for the configured Gemini model (Google quota windows).
    ai_gemini_rpm: int = Field(default=15, ge=1)
    ai_gemini_tpm: int = Field(default=250_000, ge=1)
    ai_gemini_rpd: int = Field(default=500, ge=1)
    #: Bounded AI retries when output fails validation (spec §13).
    ai_max_retries: int = Field(default=2, ge=0, le=5)
    #: Max candidates sent in one evaluation call (context size control).
    ai_eval_batch_size: int = Field(default=8, ge=1, le=50)
    #: Send candidate audio to Gemini alongside its transcript during evaluation.
    ai_eval_audio_enabled: bool = True

    # AI Routing (Phase 13) — explicit model selection + fallback chains
    #: Enable deterministic fallback chains when primary provider fails
    ai_fallback_enabled: bool = Field(default=True)
    #: Base for retry backoff (1.0 = no backoff, 2.0 = exponential)
    ai_retry_backoff_base: float = Field(default=1.0, ge=1.0, le=10.0)
    #: Task-specific provider override (empty = use default routing)
    ai_evaluation_provider: str = ""
    ai_evaluation_model: str = ""
    ai_narration_provider: str = ""
    ai_narration_model: str = ""
    ai_vision_provider: str = ""
    ai_vision_model: str = ""
    ai_requirement_provider: str = ""
    ai_requirement_model: str = ""
    ai_director_provider: str = ""
    ai_director_model: str = ""
    #: Provider priority overrides (format: "provider:priority,provider:priority")
    ai_provider_priorities: str = ""

    # AI Director (Phase AI Director) — editorial planning for Short quality
    #: Enable AI Director editorial planning before narration. When disabled,
    #: the pipeline falls back to the existing narration-first path.
    ai_director_enabled: bool = Field(default=True)

    # Candidate engine (Phase 3) — window generation defaults documented in
    # candidates/windows.py; chunking in candidates/chunking.py.
    candidate_target_duration_s: float = Field(default=30.0, gt=0)
    candidate_min_duration_s: float = Field(default=15.0, gt=0)
    candidate_max_duration_s: float = Field(default=60.0, gt=0)
    candidate_overlap_s: float = Field(default=5.0, ge=0)
    candidate_context_padding_s: float = Field(default=5.0, ge=0, le=120)
    candidate_scene_snap_s: float = Field(default=1.0, ge=0, le=10)
    candidate_chunk_max_segments: int = Field(default=40, ge=2, le=500)
    candidate_chunk_overlap_segments: int = Field(default=5, ge=0, le=100)
    candidate_dedup_iou_threshold: float = Field(default=0.6, gt=0, le=1)
    candidate_dedup_containment_threshold: float = Field(
        default=0.85, gt=0, le=1)

    # Media tools (paths configurable; resolved via PATH when bare)
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"
    ffmpeg_timeout_s: float = Field(default=1800.0, gt=0)
    ffprobe_timeout_s: float = Field(default=60.0, gt=0)

    # Transcription (Qwen isolated from app Transformers due to Chatterbox pin)
    transcription_backend: Literal["qwen3-asr", "faster-whisper"] = "qwen3-asr"
    qwen_asr_python: Path = Path.home() / ".cache/youtube-shorts-factory-qwen/bin/python"
    qwen_asr_model: str = "Qwen/Qwen3-ASR-1.7B"
    qwen_aligner_model: str = "Qwen/Qwen3-ForcedAligner-0.6B"
    whisper_model: str = Field(default="base", max_length=50)
    whisper_device: Literal["cpu", "cuda", "auto"] = "cpu"
    whisper_compute_type: Literal[
        "int8", "int8_float16", "int8_float32", "float16", "float32"
    ] = "int8"
    whisper_model_dir: Path | None = None  # empty = HF default cache
    whisper_language: str = ""  # empty = auto-detect
    whisper_word_timestamps: bool = False  # optional, not required in Phase 2

    # Scene detection (deterministic content detector)
    scene_threshold: float = Field(default=27.0, gt=0)
    scene_min_scene_len: int = Field(default=15, ge=1)

    # Narration (Phase 4) — deterministic timing lives in narration/timing.py
    #: Target narration speech rate (words/minute) used for deterministic
    #: duration estimates and segment timing. Configurable, not magic.
    narration_words_per_minute: float = Field(default=150.0, gt=0, le=400)
    #: Pause inserted between narration segments when allocating timing.
    narration_segment_gap_s: float = Field(default=0.3, ge=0, le=5)
    #: Speech-rate ceiling allowed when tightening to fit (timing stage
    #: compresses gap first, then raises rate up to this bound).
    narration_max_words_per_minute: float = Field(default=190.0, gt=0, le=400)

    # TTS providers. Model and reference paths are configuration, never AI output.
    tts_provider: str = "chatterbox"  # chatterbox | piper | mock
    piper_executable: str = "piper"
    piper_model: Path | None = None  # .onnx model file
    piper_config: Path | None = None  # optional .onnx.json (auto-derived)
    #: Directory of Piper ``.onnx`` voices offered in the Generate Short
    #: configuration form (per-short voice overrides resolve here).
    piper_voices_dir: Path = Path("runtime/piper-voices")
    #: Piper --length-scale: >1 slower, <1 faster (NOT a speed multiplier).
    piper_length_scale: float = Field(default=1.0, gt=0, le=3)
    piper_sentence_silence: float = Field(default=0.2, ge=0, le=2)
    chatterbox_reference_audio: Path = Path("runtime/voice-clones/rohan-updated.wav")

    # Audio mix (Phase 4) — narration primary, source bed low.
    source_audio_volume: float = Field(default=0.06, ge=0, le=1)
    narration_audio_volume: float = Field(default=1.0, ge=0, le=2)

    # Render (Phase 4) — 9:16 output; encoder settings configurable.
    #: cpu | nvenc | auto (NVENC only when explicitly configured or proven
    #: available; auto falls back to CPU with the fallback recorded).
    render_encoder: Literal["cpu", "nvenc", "auto"] = "cpu"
    #: Phase 14 named render preset (default_shorts | captioned_shorts |
    #: clean_shorts). EMPTY = derive the profile field-by-field from the
    #: legacy per-knob render settings below (byte-compatible behavior).
    render_profile: str = ""
    #: Per-request caption on/off override applied ON TOP of the selected
    #: style (GenerationConfig). NONE = the preset's own caption choice.
    #: Never set from the environment — only by GenerationConfig.apply_to.
    render_caption_override: bool | None = None
    #: Per-request framing override applied ON TOP of the selected preset.
    #: NONE = the preset's own layout choice. Only set by GenerationConfig.apply_to.
    render_framing_override: str | None = None
    render_width: int = Field(default=1080, gt=0)
    render_height: int = Field(default=1920, gt=0)
    render_fps: int = Field(default=30, gt=0, le=120)
    #: H.264 CRF. 18 is the accepted prototype reference quality.
    render_crf: int = Field(default=18, ge=0, le=51)
    #: libx264 preset (reference: "slow"). NVENC maps to its own presets.
    render_preset: str = "slow"
    render_audio_bitrate: str = "192k"
    render_gblur_sigma: float = Field(default=20.0, gt=0, le=100)
    #: Framing mode: "centered" = fit width with blurred background fill;
    #: "smart" = subject-aware reframing; "full_bleed" = 9:16 crop fill;
    #: "presentation" / "card" = centered inset card; "top_bottom" = top video.
    render_framing: Literal[
        "centered", "smart", "full_bleed", "blurred_background",
        "top_bottom", "presentation", "card", "custom_template",
        "window_60"
    ] = "centered"
    #: Custom background framing template UUID and cutout window overrides.
    bg_template_id: str | None = None
    bg_window_x: int | None = None
    bg_window_y: int | None = None
    bg_window_w: int | None = None
    bg_window_h: int | None = None

    # Branding / Channel Watermark (Transformative content & brand identity)
    branding_dir: Path = Path("storage/branding")
    watermark_enabled: bool = False
    watermark_path: Path | None = None
    watermark_opacity: float = Field(default=0.6, ge=0.05, le=1.0)
    watermark_x: int = Field(default=60, ge=0)
    watermark_y: int = Field(default=130, ge=0)
    watermark_width: int = Field(default=140, gt=0)

    # Vision (Phase 5) — optional visual intelligence. Disabled by default:
    # with vision_enabled=false the pipeline is bit-identical to Phase 4.
    vision_enabled: bool = False
    #: Detector stack: none | basic (motion) | haar (motion + face/person
    #: presence via OpenCV's bundled cascades — nothing is downloaded).
    vision_detector: Literal["none", "basic", "haar"] = "none"
    #: Frames analyzed per second of candidate window (bounded by
    #: vision_max_frames; 1 fps keeps a 60 s window at ~60 frames).
    vision_sample_fps: float = Field(default=1.0, gt=0, le=10)
    vision_max_frames: int = Field(default=120, ge=1, le=2000)
    #: Frames are downscaled to this width before detection (memory cost).
    vision_frame_width: int = Field(default=640, ge=64, le=1920)
    #: FFmpeg -q:v for sample JPEGs (lower = better; 4 ≈ visually lossless).
    vision_jpeg_quality: int = Field(default=4, ge=2, le=31)
    #: Detections below this confidence are dropped before signals.
    vision_min_confidence: float = Field(default=0.5, ge=0, le=1)
    #: IoU needed for a detection to extend a track (local ids, Part 7).
    vision_track_iou_threshold: float = Field(default=0.3, gt=0, le=1)
    #: A track survives being unmatched for at most this many seconds.
    vision_track_max_gap_s: float = Field(default=3.0, gt=0, le=60)
    #: Mean |Δgray|/255 that maps motion_score to 1.0.
    vision_motion_norm: float = Field(default=0.10, gt=0, le=1)
    #: visual_interest component weights (renormalised over available).
    vision_weight_subject_presence: float = Field(default=0.30, ge=0)
    vision_weight_subject_size: float = Field(default=0.20, ge=0)
    vision_weight_motion: float = Field(default=0.20, ge=0)
    vision_weight_face: float = Field(default=0.10, ge=0)
    vision_weight_framing: float = Field(default=0.20, ge=0)

    # Reframing (Phase 5) — geometry for smart mode (fingerprinted).
    #: Max crop-center travel per second, as a fraction of the source frame.
    reframing_max_center_velocity: float = Field(default=0.25, ge=0, le=5)
    #: EMA weight for new observations (0 = hold, 1 = no smoothing).
    reframing_ema_alpha: float = Field(default=0.6, gt=0, lt=1)
    #: Minimum track length (samples) before a track can be the crop target.
    reframing_min_track_frames: int = Field(default=2, ge=1)

    # Captions / subtitles (Phase 6) — OFF by default: with
    # captions_enabled=false the render path is byte-identical to Phase 5.
    captions_enabled: bool = False
    #: What the burned text is: "narration" (generated AI voice-over — the
    #: primary mode for this commentary format) or "source" (the original
    #: speakers' transcript). The two are never mixed in one document.
    caption_source: Literal["narration", "source"] = "narration"
    #: BCP-47 tag written into the caption document ("" → "en").
    caption_language: str = ""
    # Grouping limits (see subtitles/grouping.py for the break rules).
    caption_max_words: int = Field(default=6, ge=1, le=20)
    caption_max_chars: int = Field(default=42, ge=4, le=160)
    caption_max_duration_s: float = Field(default=2.5, gt=0, le=10)
    caption_min_duration_s: float = Field(default=0.8, ge=0, le=5)
    caption_max_lines: int = Field(default=2, ge=1, le=2)
    caption_silence_gap_s: float = Field(default=0.6, gt=0, le=5)
    caption_line_chars: int = Field(default=20, ge=2, le=80)
    # Style (see subtitles/model.CaptionStyle — typed, never raw ASS).
    caption_font: str = "DejaVu Sans"
    #: Optional directory of .ttf/.otf fonts (libass fontsdir). A configured
    #: directory that does not exist is a hard error, never silently dropped.
    caption_font_dir: str = ""
    caption_font_size: int = Field(default=64, ge=12, le=200)
    caption_primary_color: str = "#FFFFFF"
    caption_outline_color: str = "#000000"
    caption_outline_width: int = Field(default=4, ge=0, le=20)
    caption_shadow: bool = True
    caption_bold: bool = True
    caption_italic: bool = False
    caption_highlight_color: str = "#FFE600"
    caption_karaoke: bool = False
    caption_background: bool = False
    caption_position: Literal["lower-middle", "lower-third", "bottom-bar"] = "lower-middle"
    # Safe-area margins in render pixels (1080x1920 reference).
    caption_margin_left: int = Field(default=96, ge=0, le=540)
    caption_margin_right: int = Field(default=96, ge=0, le=540)
    caption_margin_top: int = Field(default=144, ge=0, le=960)
    caption_margin_bottom: int = Field(default=480, ge=0, le=960)
    #: Max estimated text width as a fraction of canvas width.
    caption_max_width_ratio: float = Field(default=0.9, gt=0, le=1)
    #: Bold-glyph width heuristic for safe-area validation (documented).
    caption_char_width_factor: float = Field(default=0.62, gt=0, le=1)
    caption_line_height_factor: float = Field(default=1.35, gt=0, le=3)

    # Thumbnails (Phase 6) — OFF by default; extracted frames only, never
    # AI-generated imagery or AI-drawn text.
    thumbnails_enabled: bool = False
    #: YouTube's recommended thumbnail size (verified against 16:9 source
    #: frames by centre-crop; validated after extraction).
    thumbnail_width: int = Field(default=1280, ge=16, le=3840)
    thumbnail_height: int = Field(default=720, ge=16, le=2160)
    #: FFmpeg -q:v for the JPEG (lower = better).
    thumbnail_jpeg_quality: int = Field(default=2, ge=2, le=31)
    #: Hard size ceiling (YouTube allows far more; this is our gate).
    thumbnail_max_bytes: int = Field(default=5_000_000, ge=10_000)
    #: Narration "hook" window for the narration-hook strategy.
    thumbnail_hook_window_s: float = Field(default=8.0, gt=0, le=60)
    #: ``designed`` builds a source-backed collage; ``frame`` keeps the
    #: original single-frame extraction behavior.
    thumbnail_style: Literal["designed", "frame"] = "designed"
    thumbnail_title_max_words: int = Field(default=6, ge=1, le=12)
    thumbnail_title_max_chars: int = Field(default=48, ge=8, le=100)
    thumbnail_title_font: str = Field(default="Noto Sans:style=Bold", min_length=1, max_length=100)
    thumbnail_emoji_font: str = Field(default="Noto Color Emoji", min_length=1, max_length=100)

    # Motion-aware editorial transitions. These improve pacing only; they are
    # not a copyright/Content ID evasion feature.
    transitions_enabled: bool = True
    transition_intensity: Literal["minimal", "balanced", "high"] = "balanced"
    transition_upload_max_bytes: int = Field(default=50 * 1024 * 1024, ge=1_000_000)
    transition_asset_max_duration_s: float = Field(default=3.0, gt=0, le=10.0)
    transition_max_assets: int = Field(default=30, ge=0, le=200)

    # YouTube OAuth + upload (Phase 8). Credentials are configuration only —
    # never committed, never logged. ``yt_client=fake`` selects the in-package
    # scripted client so tests and local development never touch YouTube.
    yt_client: Literal["google", "fake"] = "fake"
    #: OAuth2 client credentials from Google Cloud Console (Desktop-app type
    #  credentials work without a secret; the secret stays a SecretStr).
    yt_client_id: str = ""
    yt_client_secret: SecretStr | None = None
    #: Must exactly match a redirect URI registered in Google Cloud Console.
    yt_redirect_uri: str = "http://127.0.0.1:8750/youtube/callback"
    #: Base URL of the web UI — the OAuth callback redirects the browser here
    #  (a RELATIVE tail only; never an attacker-supplied absolute URL).
    yt_web_url: str = "http://localhost:3000"
    #: Fernet key (base64) used to encrypt stored refresh tokens. When unset,
    #  a key is auto-generated at storage/secrets/youtube.key (mode 0600).
    yt_token_key: SecretStr | None = None
    yt_default_privacy: Literal["public", "unlisted", "private"] = "public"
    #: YouTube video category id (24 = Entertainment).
    yt_default_category_id: str = "24"
    yt_default_language: str = "en"
    #: Resumable-upload chunk size; MUST be a multiple of 256 KiB.
    yt_upload_chunk_bytes: int = Field(default=8 * 1024 * 1024, ge=262_144)
    #: Maximum attempts for YouTube upload jobs before permanent failure.
    yt_upload_max_attempts: int = Field(default=3, ge=1, le=10)
    #: Refresh the access token this many seconds before its stated expiry.
    yt_token_refresh_skew_s: int = Field(default=60, ge=0, le=300)
    #: Seconds an OAuth ``state`` stays valid (single-use either way).
    yt_oauth_state_ttl_s: int = Field(default=600, ge=30, le=3600)

    # YouTube scheduling (Phase 9, ADR-021). Scheduling uploads the video as
    # PRIVATE with ``status.publishAt`` set (official semantics: publishAt is
    # only valid while privacyStatus is private; at the scheduled time YouTube
    # itself flips the video to public — we never rely on a local timer to
    # publish, we VERIFY the flip via videos.list).
    #: How often the worker scans for due/pending schedules (seconds).
    #: Deterministic index-backed query, not a busy poll (ADR-021 §Worker).
    yt_schedule_poll_interval_s: float = Field(default=60.0, ge=5.0, le=3600)
    #: Upload lead time: start the upload this many seconds BEFORE the
    #: scheduled publish time so YouTube has time to process the video
    #: (processing takes minutes; publishing at the scheduled time is only
    #: reliable if the upload finished well before it).
    yt_schedule_lead_s: int = Field(default=3600, ge=300, le=86_400)
    #: Reject schedules less than this far in the future (clock-skew guard).
    yt_schedule_min_advance_s: int = Field(default=300, ge=0, le=86_400)
    #: After scheduled_at passes, verify publication via videos.list until
    #: this many verification attempts have been used, then mark failed.
    yt_schedule_verify_max_attempts: int = Field(default=10, ge=1, le=100)
    #: Seconds between verification attempts for one schedule.
    yt_schedule_verify_interval_s: float = Field(default=300.0, ge=30.0,
                                                 le=86_400)

    # OpenShorts (Phase 9, ADR-021) — OPTIONAL external processing source.
    # OFF by default; the local pipeline stays the primary path. Only the
    # documented public/self-hosted HTTP surface is used (health/process/
    # status + static clip downloads). The API key is a SecretStr that is
    # never logged, never returned, never stored in job input or provenance.
    openshorts_enabled: bool = False
    #: Self-hosted instance base URL, e.g. http://127.0.0.1:8000 (http/https
    # only; validated on use — no arbitrary URLs).
    openshorts_base_url: str = ""
    #: HTTP timeout per request (seconds).
    openshorts_timeout_s: float = Field(default=60.0, gt=0, le=600)
    #: Hosted-plan API key (osk_...). Self-hosted needs no key. Optional.
    openshorts_api_key: SecretStr | None = None
    #: Seconds between status polls while an external job runs (the handler
    # polls within the queue's bounded job retries — no second queue).
    openshorts_poll_interval_s: float = Field(default=15.0, ge=1.0, le=600)
    #: Hard ceiling for one external job's total wait (seconds); beyond it
    # the job fails retryably and resumes by re-polling the SAME external id.
    openshorts_max_wait_s: float = Field(default=3600.0, ge=60.0,
                                         le=86_400)

    # VLM semantic understanding (Phase 12) — OPTIONAL, OFF by default.
    # When vlm_enabled=false the pipeline is bit-identical to Phase 11.
    vlm_enabled: bool = False
    #: Provider: mock | openai-compatible | gemini
    vlm_provider: str = "mock"
    #: Model name passed to the provider
    vlm_model: str = ""
    #: Base URL for openai-compatible providers
    vlm_base_url: str = ""
    #: API key (SecretStr — never logged, never stored)
    vlm_api_key: SecretStr | None = None
    #: Maximum frames sent to VLM per call (bounded to avoid context overflow)
    vlm_max_frames: int = Field(default=10, ge=1, le=50)
    #: Seconds between frame samples (8s ≈ 7-8 frames per minute)
    vlm_interval_s: float = Field(default=8.0, gt=0, le=60)
    #: Maximum image width for VLM frames (downscaled before transfer)
    vlm_max_image_width: int = Field(default=1024, ge=256, le=1920)
    #: JPEG quality for VLM frames (2=near-lossless, 31=high compression)
    vlm_image_quality: int = Field(default=2, ge=2, le=31)
    #: Maximum bytes per frame image
    vlm_max_image_bytes: int = Field(
        default=2 * 1024 * 1024, ge=10_000, le=10 * 1024 * 1024)
    #: Maximum total frame bytes per VLM batch
    vlm_max_total_frame_bytes: int = Field(
        default=20 * 1024 * 1024, ge=100_000, le=100 * 1024 * 1024)
    #: VLM max_retries (bounded, shared with text LLM)
    vlm_max_retries: int = Field(default=2, ge=0, le=5)
    #: VLM HTTP timeout per call (seconds)
    vlm_timeout_s: float = Field(default=300.0, gt=0, le=1800)
    #: Max batch size for VLM multi-candidate calls
    vlm_batch_size: int = Field(default=8, ge=1, le=20)
    #: Prefer semantic diversity in batch selection
    vlm_prefer_semantic_diversity: bool = False
    #: Semantic diversity bonus weight (added to selection_score)
    vlm_semantic_diversity_bonus: float = Field(default=0.05, ge=0, le=0.2)
    #: Semantic diversity penalty weight (subtracted from selection_score)
    vlm_semantic_redundancy_penalty: float = Field(default=0.05, ge=0, le=0.2)

    # Source import: extension allow-list is a cheap first gate only —
    # real validation is ffprobe-based (never trust the extension alone).
    allowed_source_extensions: tuple[str, ...] = (
        ".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v",
        ".mpg", ".mpeg", ".ts", ".flv", ".wmv", ".ogv",
    )
    #: Maximum upload size for a browser-file upload (bytes). Default 20 GiB.
    #: Large files are streamed — this limit prevents disk exhaustion.
    #: Set to 0 to disable the check (not recommended in production).
    max_source_upload_bytes: int = Field(
        default=20 * 1024 * 1024 * 1024, ge=0)

    # Worker / concurrency
    worker_id: str = "worker-local-1"
    worker_poll_interval_s: float = Field(default=1.0, gt=0)
    worker_max_concurrency: int = Field(default=1, ge=1, le=16)
    job_default_max_attempts: int = Field(default=3, ge=1, le=10)

    # API
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8750, ge=1, le=65535)
    # Comma-separated browser origins allowed to call the API (the web app
    # runs on a different port, so these are genuinely cross-origin).
    api_cors_origins: str = (
        "http://localhost:3000,http://127.0.0.1:3000"
    )

    @field_validator(
        "ai_api_key", "vlm_api_key", "openshorts_api_key",
        "yt_client_secret", "yt_token_key", "whisper_model_dir", "piper_model",
        "piper_config", "watermark_path", mode="before"
    )
    @classmethod
    def _clean_empty_optional_values(cls, v: Any) -> Any:
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @field_validator("log_level")
    @classmethod
    def _upper_log_level(cls, v: str) -> str:
        upper = v.upper()
        if upper not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"invalid log_level: {v!r}")
        return upper

    def cors_origins(self) -> list[str]:
        """Allowed browser origins, parsed from ``api_cors_origins``."""
        return [o.strip() for o in self.api_cors_origins.split(",") if o.strip()]

    def caption_grouping(self) -> CaptionGroupingConfig:
        """Grouping limits as typed, validated config (lazy import: the
        subtitles package depends on this module)."""
        from shorts_factory.subtitles.model import CaptionGroupingConfig

        style = self.caption_style()
        # Clamp the per-line char budget to what physically fits the safe
        # area at the configured style — otherwise the validator rejects
        # captions the grouper was told to build (Phase Core fix).
        available = self.render_width - style.margin_left - style.margin_right
        max_allowed = max(
            min(available, style.max_width_ratio * self.render_width), 0.0)
        safe_chars = int(max_allowed // (style.font_size * style.char_width_factor))
        return CaptionGroupingConfig(
            max_words=self.caption_max_words,
            max_chars=self.caption_max_chars,
            max_duration_s=self.caption_max_duration_s,
            min_duration_s=self.caption_min_duration_s,
            max_lines=self.caption_max_lines,
            silence_gap_s=self.caption_silence_gap_s,
            line_chars=max(min(self.caption_line_chars, safe_chars), 1),
        )

    def caption_style(self) -> CaptionStyle:
        """Caption style as typed, validated config."""
        from shorts_factory.subtitles.model import CaptionStyle

        return CaptionStyle(
            font=self.caption_font,
            font_dir=self.caption_font_dir or None,
            font_size=self.caption_font_size,
            primary_color=self.caption_primary_color,
            outline_color=self.caption_outline_color,
            outline_width=self.caption_outline_width,
            shadow=self.caption_shadow,
            bold=self.caption_bold,
            italic=self.caption_italic,
            highlight_color=self.caption_highlight_color,
            karaoke=self.caption_karaoke,
            background=self.caption_background,
            position=self.caption_position,
            margin_left=self.caption_margin_left,
            margin_right=self.caption_margin_right,
            margin_top=self.caption_margin_top,
            margin_bottom=self.caption_margin_bottom,
            max_width_ratio=self.caption_max_width_ratio,
            char_width_factor=self.caption_char_width_factor,
            line_height_factor=self.caption_line_height_factor,
        )

    @property
    def yt_oauth_scopes(self) -> tuple[str, ...]:
        """Verified scopes (accounts.google.com/.well-known/openid-configuration).
        ``youtube.force-ssl`` is NOT covered by ``youtube.upload`` — both needed."""
        return (
            "https://www.googleapis.com/auth/youtube.upload",
            "https://www.googleapis.com/auth/youtube.readonly",
            "https://www.googleapis.com/auth/youtube.force-ssl",
        )

    @property
    def caption_language_tag(self) -> str:
        """Documented default: unset → English."""
        return self.caption_language or "en"

    def resolved_db_path(self) -> Path:
        return self.db_path if self.db_path.is_absolute() else Path.cwd() / self.db_path

    def resolved_media_root(self) -> Path:
        return self.media_root if self.media_root.is_absolute() else Path.cwd() / self.media_root

    def resolved_temp_dir(self) -> Path:
        return self.temp_dir if self.temp_dir.is_absolute() else Path.cwd() / self.temp_dir

    def build_router(self) -> AIRouter:
        """Build an AIRouter from settings.

        Registers configured LLM and VLM providers with their profiles.
        Returns a router configured with fallback chains and health tracking.
        """
        from .ai.providers import make_provider  # noqa: PLC0415
        from .ai.router import AIRouter  # noqa: PLC0415
        from .ai.routing import (  # noqa: PLC0415
            AICapability,
            AITask,
            ModelProfile,
        )
        from .vlm.providers import make_vlm_provider  # noqa: PLC0415

        router = AIRouter(
            fallback_enabled=self.ai_fallback_enabled,
            max_retries=self.ai_max_retries,
            retry_backoff_base=self.ai_retry_backoff_base,
        )

        # Register LLM providers
        if self.ai_provider and self.ai_provider not in ("none", ""):
            provider = make_provider(
                self.ai_provider,
                model=self.ai_model,
                base_url=self.ai_base_url,
                api_key=self.ai_api_key.get_secret_value() if self.ai_api_key else None,
                quota_db_path=self.resolved_db_path().with_name("gemini_quota.sqlite3"),
                quota_rpm=self.ai_gemini_rpm,
                quota_tpm=self.ai_gemini_tpm,
                quota_rpd=self.ai_gemini_rpd,
            )
            if provider is not None:
                router.register_llm_provider(self.ai_provider, provider)
                profile = ModelProfile(
                    provider=self.ai_provider,
                    model=self.ai_model,
                    capabilities=(AICapability.TEXT, AICapability.STRUCTURED_JSON),
                    priority=10,
                    enabled=True,
                )
                router.register_profile(f"{self.ai_provider}:{self.ai_model}", profile)

        # Register VLM providers
        if self.vlm_enabled and self.vlm_provider and self.vlm_provider not in ("none", "mock"):
            vlm_provider = make_vlm_provider(
                self.vlm_provider,
                model=self.vlm_model,
                base_url=self.vlm_base_url,
                api_key=self.vlm_api_key.get_secret_value() if self.vlm_api_key else None,
                max_retries=self.vlm_max_retries,
            )
            router.register_vlm_provider(self.vlm_provider, vlm_provider)
            profile = ModelProfile(
                provider=f"vlm-{self.vlm_provider}",
                model=self.vlm_model,
                capabilities=(
                    AICapability.TEXT,
                    AICapability.STRUCTURED_JSON,
                    AICapability.VISION,
                ),
                priority=10,
                enabled=True,
            )
            router.register_profile(f"vlm:{self.vlm_provider}:{self.vlm_model}", profile)

        # Set task overrides
        if self.ai_evaluation_provider:
            router.set_task_override(
                AITask.TEXT_EVALUATION,
                self.ai_evaluation_provider,
                self.ai_evaluation_model,
            )
        if self.ai_narration_provider:
            router.set_task_override(
                AITask.NARRATION_GENERATION,
                self.ai_narration_provider,
                self.ai_narration_model,
            )
        if self.ai_vision_provider:
            router.set_task_override(
                AITask.VISION_SEMANTIC_ANALYSIS,
                self.ai_vision_provider,
                self.ai_vision_model,
            )
        if self.ai_requirement_provider:
            router.set_task_override(
                AITask.REQUIREMENT_MATCHING,
                self.ai_requirement_provider,
                self.ai_requirement_model,
            )
        if self.ai_director_provider:
            router.set_task_override(
                AITask.DIRECTOR_PLAN,
                self.ai_director_provider,
                self.ai_director_model,
            )

        return router


@lru_cache
def get_settings() -> Settings:
    """Load settings once per process. Tests construct Settings directly."""
    return Settings()
