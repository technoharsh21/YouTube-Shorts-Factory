"""Encrypted runtime settings store & live resolver.

Stores UI-managed overrides in SQLite (``app_settings``) with Fernet-encrypted
secrets so settings take effect immediately in both the API and ``ssf-worker``
without editing ``.env`` or restarting processes.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr

from .config import Settings
from .db.database import Database
from .logging_setup import get_logger

log = get_logger("settings_store")

KEY_FILENAME = "app_settings.key"

# Bootstrap / process-level fields that stay in .env (needed before DB opens
# or before FastAPI/uvicorn binds).
BOOTSTRAP_FIELDS: frozenset[str] = frozenset({
    "app_env",
    "log_level",
    "db_path",
    "media_root",
    "temp_dir",
    "api_host",
    "api_port",
    "api_cors_origins",
    "worker_id",
    "worker_poll_interval_s",
    "job_default_max_attempts",
    "render_caption_override",
    "render_framing_override",
    "allowed_source_extensions",
})

# Secret-bearing fields (Fernet-encrypted at rest in SQLite; never returned raw).
SECRET_FIELDS: frozenset[str] = frozenset({
    "ai_api_key",
    "ai_gemini_api_key",
    "vlm_api_key",
})

# Per-provider AI key mapping.
PROVIDER_KEY_FIELD: dict[str, str] = {
    "gemini": "ai_gemini_api_key",
}

SUPPORTED_AI_MODELS: dict[str, list[dict[str, str]]] = {
    "gemini": [
        {"id": "gemini-3.5-flash-lite", "label": "Gemini 3.5 Flash Lite"},
        {"id": "gemini-3.1-flash-lite", "label": "Gemini 3.1 Flash Lite"},
        {"id": "gemini-3.5-flash", "label": "Gemini 3.5 Flash"},
        {"id": "gemini-flash-lite-latest", "label": "Gemini Flash Lite (Latest)"},
        {"id": "gemini-2.5-flash", "label": "Gemini 2.5 Flash"},
        {"id": "gemini-2.5-pro", "label": "Gemini 2.5 Pro"},
        {"id": "gemini-2.0-flash", "label": "Gemini 2.0 Flash"},
        {"id": "gemini-2.0-flash-lite", "label": "Gemini 2.0 Flash Lite"},
    ],
    "none": [],
}

SUPPORTED_VLM_MODELS: dict[str, list[dict[str, str]]] = {
    "gemini": [
        {"id": "gemini-3.5-flash-lite", "label": "Gemini 3.5 Flash Lite"},
        {"id": "gemini-3.1-flash-lite", "label": "Gemini 3.1 Flash Lite"},
        {"id": "gemini-3.5-flash", "label": "Gemini 3.5 Flash"},
        {"id": "gemini-2.5-flash", "label": "Gemini 2.5 Flash"},
        {"id": "gemini-2.5-pro", "label": "Gemini 2.5 Pro"},
        {"id": "gemini-flash-lite-latest", "label": "Gemini Flash Lite (Latest)"},
        {"id": "gemini-2.0-flash", "label": "Gemini 2.0 Flash"},
    ],
    "mock": [
        {"id": "mock", "label": "Mock (Deterministic)"},
    ],
}


def _utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


def mask_secret(value: str | None) -> str | None:
    """Return a safe display mask without exposing the secret."""
    if not value:
        return None
    if len(value) >= 8:
        return f"••••{value[-4:]}"
    return "••••"


def _field_type_and_options(name: str, value: Any) -> tuple[str, list[str] | None]:
    if name in SECRET_FIELDS:
        return "secret", None
    if name == "ai_model_rpm":
        return "model_rpm_map", None
    if isinstance(value, bool):
        return "boolean", None
    if isinstance(value, (int, float)):
        return "number", None
    if name in {"caption_primary_color", "caption_outline_color", "caption_highlight_color"}:
        return "color", None
    options_map: dict[str, list[str]] = {
        "ai_provider": ["gemini", "none"],
        "vlm_provider": ["gemini", "mock"],
        "tts_provider": ["chatterbox", "piper", "edge_tts", "mock"],
        "compute_mode": ["auto", "gpu", "cpu"],
        "render_encoder": ["cpu", "nvenc", "auto"],
        "render_preset": ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"],
        "render_framing": [
            "centered", "smart", "full_bleed", "blurred_background",
            "top_bottom", "presentation", "card", "custom_template", "window_60",
        ],
        "render_profile": ["", "default_shorts", "captioned_shorts", "clean_shorts", "episode_recap"],
        "vision_detector": ["none", "basic", "haar"],
        "caption_source": ["narration", "source"],
        "caption_position": ["lower-middle", "lower-third", "bottom-bar"],
        "thumbnail_style": ["designed", "frame"],
        "transition_intensity": ["minimal", "balanced", "high"],
        "transcription_backend": ["faster-whisper", "qwen3-asr"],
        "whisper_model": [
            "tiny", "tiny.en", "base", "base.en", "small", "small.en",
            "medium", "medium.en", "large-v1", "large-v2", "large-v3",
            "turbo", "distil-large-v3",
        ],
        "whisper_device": ["cpu", "cuda", "auto"],
        "whisper_compute_type": [
            "int8", "int8_float16", "int16", "float16", "float32", "default",
        ],
    }
    if name in options_map:
        return "select", options_map[name]
    return "string", None


# Ordered UI sections for the Settings page.
SETTINGS_GROUPS: list[dict[str, Any]] = [
    {
        "id": "ai",
        "title": "AI Provider, Models & API Keys",
        "description": "Select your active AI provider, model, and store per-provider API keys securely.",
        "fields": [
            "ai_provider",
            "ai_model",
            "ai_gemini_api_key",
            "ai_eval_audio_enabled",
            "ai_director_enabled",
            "ai_max_retries",
            "ai_eval_batch_size",
            "ai_max_parallel_calls",
            "worker_max_concurrency",
            "ai_default_rpm",
            "ai_model_rpm",
            "ai_gemini_rpm",
            "ai_gemini_tpm",
            "ai_gemini_rpd",
            "ai_fallback_enabled",
            "ai_retry_backoff_base",
        ],
    },
    {
        "id": "ai_routing",
        "title": "AI Task Routing Overrides",
        "description": "Optional per-task provider/model overrides (leave blank to use the primary AI provider).",
        "fields": [
            "ai_evaluation_provider",
            "ai_evaluation_model",
            "ai_narration_provider",
            "ai_narration_model",
            "ai_vision_provider",
            "ai_vision_model",
            "ai_requirement_provider",
            "ai_requirement_model",
            "ai_director_provider",
            "ai_director_model",
            "ai_provider_priorities",
        ],
    },
    {
        "id": "tts_narration",
        "title": "Narration & TTS Voice",
        "description": "Voice synthesis provider, speaking pace, and audio mix levels.",
        "fields": [
            "tts_provider",
            "chatterbox_reference_audio",
            "piper_executable",
            "piper_model",
            "piper_config",
            "piper_voices_dir",
            "piper_length_scale",
            "piper_sentence_silence",
            "narration_words_per_minute",
            "narration_segment_gap_s",
            "narration_max_words_per_minute",
            "source_audio_volume",
            "narration_audio_volume",
        ],
    },
    {
        "id": "captions",
        "title": "Captions & Subtitles",
        "description": "Burned-in subtitle styling, safe margins, and deterministic grouping.",
        "fields": [
            "captions_enabled",
            "caption_source",
            "caption_language",
            "caption_font",
            "caption_font_dir",
            "caption_font_size",
            "caption_primary_color",
            "caption_outline_color",
            "caption_outline_width",
            "caption_highlight_color",
            "caption_bold",
            "caption_italic",
            "caption_shadow",
            "caption_karaoke",
            "caption_background",
            "caption_position",
            "caption_margin_left",
            "caption_margin_right",
            "caption_margin_top",
            "caption_margin_bottom",
            "caption_max_words",
            "caption_max_chars",
            "caption_max_lines",
            "caption_line_chars",
            "caption_min_duration_s",
            "caption_max_duration_s",
            "caption_silence_gap_s",
            "caption_max_width_ratio",
            "caption_char_width_factor",
            "caption_line_height_factor",
        ],
    },
    {
        "id": "render_thumbnails",
        "title": "Render, Thumbnails & Transitions",
        "description": "9:16 video encoding, framing, thumbnail generation, and transitions.",
        "fields": [
            "compute_mode",
            "render_encoder",
            "render_profile",
            "render_framing",
            "render_width",
            "render_height",
            "render_fps",
            "render_crf",
            "render_preset",
            "render_audio_bitrate",
            "render_gblur_sigma",
            "thumbnails_enabled",
            "thumbnail_style",
            "thumbnail_width",
            "thumbnail_height",
            "thumbnail_jpeg_quality",
            "thumbnail_max_bytes",
            "thumbnail_hook_window_s",
            "thumbnail_title_max_words",
            "thumbnail_title_max_chars",
            "thumbnail_title_font",
            "thumbnail_emoji_font",
            "transitions_enabled",
            "transition_intensity",
            "transition_upload_max_bytes",
            "transition_asset_max_duration_s",
            "transition_max_assets",
        ],
    },
    {
        "id": "candidates_transcription",
        "title": "Candidates, Transcription & Media",
        "description": "Clip windowing, deduplication, faster-whisper / Qwen3-ASR transcription, and scene detection.",
        "fields": [
            "candidate_target_duration_s",
            "candidate_min_duration_s",
            "candidate_max_duration_s",
            "candidate_overlap_s",
            "candidate_context_padding_s",
            "candidate_scene_snap_s",
            "candidate_chunk_max_segments",
            "candidate_chunk_overlap_segments",
            "candidate_dedup_iou_threshold",
            "candidate_dedup_containment_threshold",
            "transcription_backend",
            "whisper_model",
            "whisper_device",
            "whisper_compute_type",
            "whisper_language",
            "whisper_word_timestamps",
            "whisper_model_dir",
            "qwen_asr_model",
            "qwen_aligner_model",
            "qwen_asr_python",
            "transcription_language",
            "scene_threshold",
            "scene_min_scene_len",
            "ffmpeg_path",
            "ffprobe_path",
            "ffmpeg_timeout_s",
            "ffprobe_timeout_s",
        ],
    },
    {
        "id": "vision_vlm",
        "title": "Vision & VLM",
        "description": "Local motion/face detectors, smart reframing, and optional VLM semantic analysis.",
        "fields": [
            "vision_enabled",
            "vision_detector",
            "vision_sample_fps",
            "vision_max_frames",
            "vision_frame_width",
            "vision_jpeg_quality",
            "vision_min_confidence",
            "vision_track_iou_threshold",
            "vision_track_max_gap_s",
            "vision_motion_norm",
            "vision_weight_subject_presence",
            "vision_weight_subject_size",
            "vision_weight_motion",
            "vision_weight_face",
            "vision_weight_framing",
            "reframing_max_center_velocity",
            "reframing_ema_alpha",
            "reframing_min_track_frames",
            "vlm_enabled",
            "vlm_provider",
            "vlm_model",
            "vlm_base_url",
            "vlm_api_key",
            "vlm_max_frames",
            "vlm_interval_s",
            "vlm_max_image_width",
            "vlm_image_quality",
            "vlm_max_image_bytes",
            "vlm_max_total_frame_bytes",
            "vlm_max_retries",
            "vlm_timeout_s",
            "vlm_batch_size",
            "vlm_prefer_semantic_diversity",
            "vlm_semantic_diversity_bonus",
            "vlm_semantic_redundancy_penalty",
        ],
    },
]

MANAGEABLE_FIELDS: frozenset[str] = frozenset(
    field
    for group in SETTINGS_GROUPS
    for field in group["fields"]
    if field not in BOOTSTRAP_FIELDS
)


class AppSettingsRepository:
    """SQLite persistence for runtime settings with Fernet-encrypted secrets."""

    def __init__(self, db: Database, secrets_dir: Path, token_key: str | None = None) -> None:
        self._db = db
        self._secrets_dir = Path(secrets_dir)
        self._token_key = token_key
        self._fernet: Fernet | None = None

    def _fernet_instance(self) -> Fernet:
        if self._fernet is not None:
            return self._fernet
        if self._token_key:
            try:
                self._fernet = Fernet(self._token_key.encode("ascii"))
                return self._fernet
            except Exception as exc:
                raise RuntimeError("Invalid Fernet key for app_settings") from exc

        key_path = self._secrets_dir / KEY_FILENAME
        if key_path.exists():
            raw = key_path.read_bytes().strip()
        else:
            self._secrets_dir.mkdir(parents=True, exist_ok=True)
            raw = Fernet.generate_key()
            fd = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.write(fd, raw)
            finally:
                os.close(fd)
            log.info("generated app_settings encryption key", extra={"context": {"path": str(key_path)}})
        self._fernet = Fernet(raw)
        return self._fernet

    def get_all_overrides(self) -> dict[str, tuple[Any, bool]]:
        """Return ``{key: (value, is_secret)}`` for all stored overrides."""
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT key, value_json, is_secret FROM app_settings"
            ).fetchall()
        out: dict[str, tuple[Any, bool]] = {}
        for row in rows:
            key = str(row["key"])
            is_secret = bool(row["is_secret"])
            raw = json.loads(row["value_json"])
            if is_secret and isinstance(raw, str):
                try:
                    decrypted = self._fernet_instance().decrypt(raw.encode("ascii")).decode("utf-8")
                    out[key] = (decrypted, True)
                except InvalidToken:
                    log.warning("could not decrypt app_settings secret", extra={"context": {"key": key}})
                    continue
            else:
                out[key] = (raw, is_secret)
        return out

    def set_overrides(self, updates: dict[str, Any], secret_keys: set[str] | None = None) -> None:
        secret_keys = secret_keys or set()
        now = _utcnow_iso()
        with self._db.connect() as conn:
            for key, value in updates.items():
                is_secret = key in secret_keys or key in SECRET_FIELDS
                if is_secret:
                    if value is None or (isinstance(value, str) and not value.strip()):
                        conn.execute("DELETE FROM app_settings WHERE key = ?", (key,))
                        continue
                    token = self._fernet_instance().encrypt(str(value).encode("utf-8")).decode("ascii")
                    payload = json.dumps(token)
                else:
                    payload = json.dumps(value)
                conn.execute(
                    "INSERT INTO app_settings(key, value_json, is_secret, updated_at) "
                    "VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET "
                    "value_json = excluded.value_json, "
                    "is_secret = excluded.is_secret, "
                    "updated_at = excluded.updated_at",
                    (key, payload, 1 if is_secret else 0, now),
                )

    def delete_overrides(self, keys: list[str] | None = None) -> int:
        with self._db.connect() as conn:
            if not keys:
                cur = conn.execute("DELETE FROM app_settings")
                return cur.rowcount
            placeholders = ",".join("?" for _ in keys)
            cur = conn.execute(
                f"DELETE FROM app_settings WHERE key IN ({placeholders})",
                tuple(keys),
            )
            return cur.rowcount


def _repo_for(settings: Settings, db: Database) -> AppSettingsRepository:
    secrets_dir = settings.resolved_db_path().parent / "secrets"
    return AppSettingsRepository(db, secrets_dir)


def _snapshot_base(settings: Settings) -> dict[str, Any]:
    """Capture the initial (.env / code default) field values once per Settings instance."""
    snap = settings.__dict__.get("_base_snapshot")
    if isinstance(snap, dict):
        return dict(snap)
    raw: dict[str, Any] = {}
    for field_name in type(settings).model_fields:
        val = getattr(settings, field_name)
        if isinstance(val, SecretStr):
            raw[field_name] = val.get_secret_value()
        else:
            raw[field_name] = val
    settings.__dict__["_base_snapshot"] = dict(raw)
    return raw


def _serialize_field_value(val: Any) -> Any:
    if isinstance(val, Path):
        return str(val)
    if isinstance(val, tuple):
        return list(val)
    return val


def apply_db_overrides(settings: Settings, db: Database) -> Settings:
    """Merge base (.env/defaults) + DB overrides, validate, and update ``settings`` in place."""
    base = _snapshot_base(settings)
    repo = _repo_for(settings, db)
    overrides = repo.get_all_overrides()

    merged = dict(base)
    for key, (val, _) in overrides.items():
        if key in MANAGEABLE_FIELDS or key in SECRET_FIELDS:
            merged[key] = val

    # Resolve per-provider AI key into ai_api_key so existing callers work seamlessly.
    provider = str(merged.get("ai_provider") or "none").strip().lower()
    provider_key_field = PROVIDER_KEY_FIELD.get(provider)
    if provider_key_field:
        provider_key = merged.get(provider_key_field)
        if isinstance(provider_key, SecretStr):
            provider_key = provider_key.get_secret_value()
        if provider_key:
            merged["ai_api_key"] = provider_key

    validated = type(settings).model_validate(merged)
    for field_name in type(settings).model_fields:
        settings.__dict__[field_name] = getattr(validated, field_name)
    return settings


def build_settings_payload(settings: Settings, db: Database) -> dict[str, Any]:
    """Build the safe Settings API response (secrets are masked, never raw)."""
    base = _snapshot_base(settings)
    repo = _repo_for(settings, db)
    overrides = repo.get_all_overrides()
    code_defaults = Settings(_env_file=None)  # type: ignore[call-arg]

    values: dict[str, Any] = {}
    secrets: dict[str, dict[str, Any]] = {}
    defaults: dict[str, Any] = {}

    for field_name in sorted(MANAGEABLE_FIELDS):
        cur_val = getattr(settings, field_name)
        def_val = getattr(code_defaults, field_name)
        if field_name in SECRET_FIELDS:
            raw_cur = cur_val.get_secret_value() if isinstance(cur_val, SecretStr) else (str(cur_val) if cur_val else None)
            # If base .env had ai_api_key for the base provider, reflect it in that provider's key status too
            if not raw_cur and field_name == PROVIDER_KEY_FIELD.get(str(base.get("ai_provider", "")).lower()):
                base_ai_key = base.get("ai_api_key")
                if isinstance(base_ai_key, str) and base_ai_key:
                    raw_cur = base_ai_key
            source = "db" if field_name in overrides else ("env" if raw_cur else "unset")
            secrets[field_name] = {
                "configured": bool(raw_cur),
                "masked": mask_secret(raw_cur),
                "source": source,
            }
        else:
            values[field_name] = _serialize_field_value(cur_val)
            defaults[field_name] = _serialize_field_value(def_val)

    groups_meta: list[dict[str, Any]] = []
    for group in SETTINGS_GROUPS:
        fields_meta = []
        for fname in group["fields"]:
            if fname not in MANAGEABLE_FIELDS:
                continue
            def_val = getattr(code_defaults, fname)
            ftype, options = _field_type_and_options(fname, def_val)
            fields_meta.append({
                "key": fname,
                "type": ftype,
                "options": options,
                "is_secret": fname in SECRET_FIELDS,
                "overridden": fname in overrides,
            })
        groups_meta.append({
            "id": group["id"],
            "title": group["title"],
            "description": group["description"],
            "fields": fields_meta,
        })

    return {
        "values": values,
        "secrets": secrets,
        "overrides": sorted(overrides.keys()),
        "defaults": defaults,
        "groups": groups_meta,
        "ai_models": SUPPORTED_AI_MODELS,
        "vlm_models": SUPPORTED_VLM_MODELS,
    }
