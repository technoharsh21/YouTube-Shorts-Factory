"""Per-request generation configuration (single Shorts + batches).

A ``GenerationConfig`` is the typed, validated form of the options exposed
by the "Generate Short" / "New batch" configuration step. It exists so ONE
configuration surface drives both flows and actually reaches the render:

* duration fields merge into the stored ``requirements`` (the same
  ``ShortRequirements`` fields batch already uses — no second duration
  mechanism);
* every other field merges into the process ``Settings`` **per short** via
  :meth:`GenerationConfig.apply_to`, so the existing pipeline stages
  (director, narration, TTS, mix, render, captions) pick the choices up
  through the exact code paths they already honor — nothing is re-implemented.

Unset fields stay ``None`` and inherit the server default configuration,
which keeps existing behavior byte-identical when no config is supplied.

The config is persisted inside the short's ``requirements`` JSON under the
``"generation"`` key (``ShortRequirements`` ignores extra keys, so
fingerprints and validation of the historical fields are untouched). The
render/TTS/mix fingerprints already cover the knobs this config changes
(piper model + length scale, mix levels, render profile identity, captions),
so a changed config can never silently reuse a stale cached artifact.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .candidates.requirements import SeriesContext, TimelineCut

if TYPE_CHECKING:
    from .config import Settings

#: Key under which a GenerationConfig dict is stored inside requirements JSON.
GENERATION_KEY = "generation"


class GenerationConfigError(ValueError):
    """Config references an unknown preset/voice or is otherwise unusable."""


class GenerationConfig(BaseModel):
    """Validated generation options for one Short or one batch.

    All fields optional; ``None`` = inherit the server-side default.
    Mirrored (labels, ranges, defaults) by the web UI form component.
    """

    # ── Duration (same semantics as BatchRequirements / ShortRequirements) ──
    # Upper bound matches ShortRequirements (a Short, by definition, is
    # ≤180s — stored requirements must stay ShortRequirements-valid).
    min_duration_s: float | None = Field(default=None, gt=0, le=180)
    max_duration_s: float | None = Field(default=None, gt=0, le=180)
    intro_skip_s: float | None = Field(default=None, ge=0)
    outro_skip_s: float | None = Field(default=None, ge=0)
    timeline_cuts: list[TimelineCut] | None = None

    # ── Video style (render profile subsystem — presets are the vocabulary) ──
    #: Named render preset name (see render/profile.PRESETS): controls
    #: captions, framing/layout, audio ducking and pacing defaults.
    render_profile: str | None = None
    #: Framing layout strategy; see render_framing literals below.
    render_framing: (
        Literal[
            "centered",
            "smart",
            "full_bleed",
            "blurred_background",
            "top_bottom",
            "presentation",
            "card",
            "custom_template",
            "window_60",
        ]
        | None
    ) = None
    #: Custom background framing template UUID and cutout window overrides.
    bg_template_id: str | None = None
    bg_window_x: int | None = None
    bg_window_y: int | None = None
    bg_window_w: int | None = None
    bg_window_h: int | None = None
    render_encoder: Literal["cpu", "nvenc", "auto"] | None = None
    #: Explicit caption on/off. Applied ONLY on top of the style: presets
    #: carry their own caption choice; this override wins when set.
    captions_enabled: bool | None = None

    # ── Narration (voice, speed, commentary style) ──────────────────────
    #: Piper voice id (file stem under ``piper_voices_dir``, e.g.
    #: "en_US-ryan-high"). Resolved against the voices directory at the API
    #: boundary — unknown voices are a 422, never a silent fallback.
    narration_voice: str | None = None
    pronunciation_rules: dict[str, str] | None = Field(default=None, max_length=20)
    #: Language the narration script (and therefore the burned captions)
    #: must be written in — e.g. "en", "hi". Merged into the short's stored
    #: ``requirements.language``, which the narration + director prompts
    #: already read. Unset keeps the historical "en".
    output_language: str | None = Field(default=None, pattern=r"^[a-z]{2,3}(-[A-Za-z]{2,4})?$")
    #: Speaking-rate multiplier: 1.0 = normal, 1.25 = 25% faster. Mapped to
    #: Piper ``--length-scale`` (inverse) AND the timing words-per-minute so
    #: narration budget and audio stay coherent.
    speech_rate: float | None = Field(default=None, ge=0.5, le=2.0)
    #: Commentary style / tone fed to the narration prompt (requirement
    #: field — same ``tone`` batch already exposes).
    tone: str | None = None
    custom_instruction: str | None = None
    #: "narrated" = AI voiceover; "original_audio" = source dialogue only.
    narration_preference: Literal["any", "narrated", "original_audio"] | None = None

    # ── Hindi Companion & Bilingual Metadata ─────────────────────────────
    #: When True (the system default for new shorts), automatically generate
    #: a parallel Hindi companion short alongside this one.  The companion
    #: uses Hinglish narration, the best available Hindi voice, and bilingual
    #: metadata.  Set to False only to suppress the companion explicitly.
    generate_hindi_companion: bool | None = None
    #: When True, generate Hinglish bilingual metadata (Hindi+English mixed
    #: title/description, dual-language tags).  Auto-set to True for Hindi
    #: companion shorts; can also be set for any Hindi video explicitly.
    bilingual_metadata: bool | None = None

    # ── Audio balance (same knobs as the global audio mix settings) ─────
    source_audio_volume: float | None = Field(default=None, ge=0, le=1)
    narration_audio_volume: float | None = Field(default=None, ge=0, le=2)

    # ── Generation options ────────────────────────────────────────────────
    #: AI Director editorial planning on/off (default = server setting).
    ai_director_enabled: bool | None = None
    transition_selection: list[str] | None = Field(default=None, min_length=1, max_length=39)
    effect_selection: list[str] | None = Field(default=None, min_length=1, max_length=10)
    #: Channel branding watermark burn on/off and opacity override (0.05 - 1.0).
    watermark_enabled: bool | None = None
    watermark_opacity: float | None = Field(default=None, ge=0.05, le=1.0)
    watermark_x: int | None = Field(default=None, ge=0, le=1920)
    watermark_y: int | None = Field(default=None, ge=0, le=1920)
    watermark_w: int | None = Field(default=None, ge=20, le=1080)

    # ── Viral Retention & Pacing (Hook Banner, Series Badge, Style, BGM) ─
    #: Top hook headline text burned into video safe area (e.g. "WAIT TILL THE END 💀").
    hook_headline: str | None = None
    #: Duration of the top hook headline banner in seconds (None = persistent for full video).
    hook_headline_duration_s: float | None = Field(default=None, ge=1.0, le=180.0)
    #: Hook headline X on the 1080x1920 reference canvas (center anchor).
    hook_x: int | None = Field(default=None, ge=0, le=1080)
    #: Vertical placement Y for hook headline (px from top of 1080x1920 reference).
    hook_y: int | None = Field(default=None, ge=0, le=1920)
    #: Vertical placement Y for subtitles block (px from top of 1080x1920 reference).
    caption_y: int | None = Field(default=None, ge=0, le=1920)
    #: Series/episodic badge (e.g. "PART 1", "EP 04").
    series_badge: str | None = None
    series_context: SeriesContext | None = None
    #: Series badge X on the 1080x1920 reference canvas (top-left anchor).
    series_badge_x: int | None = Field(default=None, ge=0, le=1080)
    #: Vertical placement Y for series badge (px from top of 1080x1920 reference).
    series_badge_y: int | None = Field(default=None, ge=0, le=1920)
    #: Production style preset ("viral_hook", "story_drama", "anime_recap", "episode_recap").
    production_style: str | None = None
    #: Background music track or preset path (e.g. "suspense", "upbeat", or relative file).
    bgm_track: str | None = None
    #: Background music volume multiplier (0.0 to 1.0).
    bgm_volume: float | None = Field(default=None, ge=0.0, le=1.0)
    #: Anti-copyright audio defense (suppresses original OST, isolates voice, shifts acoustic hash).
    anti_copyright_shield: bool | None = None
    #: Anti-fingerprint zoom scale / punch-in (e.g. 1.06 = 106% zoom).
    zoom_scale: float | None = Field(default=None, ge=1.0, le=2.0)
    #: Whether to apply subtle anti-fingerprint zoom (1.06x).
    zoom_effect: bool | None = None
    #: Playback speed factor (applied when using original audio, e.g. 1.03x).
    video_speed: float | None = Field(default=None, ge=0.5, le=2.0)
    #: Color grading toggle (default: +5% contrast, +5% saturation).
    color_grade_enabled: bool | None = None
    #: Custom contrast multiplier (default 1.05 when color grade enabled).
    contrast: float | None = Field(default=None, ge=0.5, le=2.0)
    #: Custom saturation multiplier (default 1.05 when color grade enabled).
    saturation: float | None = Field(default=None, ge=0.5, le=2.0)

    @field_validator("pronunciation_rules")
    @classmethod
    def _pronunciation_rules(cls, rules: dict[str, str] | None) -> dict[str, str] | None:
        if rules is None:
            return None
        normalized: dict[str, str] = {}
        for name, spoken in rules.items():
            name, spoken = name.strip(), spoken.strip()
            if (not name or not spoken or len(name) > 80 or len(spoken) > 80
                    or any(ord(char) < 32 for char in name + spoken)):
                raise ValueError(
                    "pronunciation names and spellings must be 1–80 printable characters")
            if any(existing.casefold() == name.casefold() for existing in normalized):
                raise ValueError("duplicate pronunciation name")
            normalized[name] = spoken
        return normalized

    @model_validator(mode="after")
    def _coherent(self) -> GenerationConfig:
        if (
            self.min_duration_s is not None
            and self.max_duration_s is not None
            and self.min_duration_s >= self.max_duration_s
        ):
            raise ValueError(
                f"min_duration_s ({self.min_duration_s}) must be < "
                f"max_duration_s ({self.max_duration_s})"
            )
        if self.render_profile:
            from .render.profile import RenderProfileError, get_preset

            try:
                get_preset(self.render_profile)
            except RenderProfileError as exc:
                raise ValueError(str(exc)) from exc
        return self

    # ── Requirement merge (duration + editorial intent) ─────────────────

    def merged_requirements(self, base: dict[str, Any]) -> dict[str, Any]:
        """Return ``base`` requirements with this config applied.

        Duration/tone/custom_instruction overwrite the top-level fields the
        candidate/narration subsystems already read; the full config rides
        along under :data:`GENERATION_KEY` for the pipeline's settings merge.
        """
        merged = dict(base)
        updates: dict[str, Any] = {}
        if self.min_duration_s is not None:
            updates["min_duration_s"] = self.min_duration_s
        if self.max_duration_s is not None:
            updates["max_duration_s"] = self.max_duration_s
        if self.intro_skip_s is not None:
            updates["intro_skip_s"] = self.intro_skip_s
        if self.outro_skip_s is not None:
            updates["outro_skip_s"] = self.outro_skip_s
        if self.timeline_cuts is not None:
            updates["timeline_cuts"] = [c.model_dump() for c in self.timeline_cuts]
        if self.tone is not None:
            updates["tone"] = self.tone
        if self.custom_instruction is not None:
            updates["custom_instruction"] = self.custom_instruction
        if self.narration_preference is not None:
            updates["narration_preference"] = self.narration_preference
        if self.hook_headline is not None:
            updates["hook_headline"] = self.hook_headline
        if self.hook_headline_duration_s is not None:
            updates["hook_headline_duration_s"] = self.hook_headline_duration_s
        if self.hook_x is not None:
            updates["hook_x"] = self.hook_x
        if self.hook_y is not None:
            updates["hook_y"] = self.hook_y
        if self.caption_y is not None:
            updates["caption_y"] = self.caption_y
        if self.series_badge is not None:
            updates["series_badge"] = self.series_badge
        if self.series_context is not None:
            updates["series_context"] = self.series_context.model_dump(mode="json")
        if self.series_badge_x is not None:
            updates["series_badge_x"] = self.series_badge_x
        if self.series_badge_y is not None:
            updates["series_badge_y"] = self.series_badge_y
        if self.production_style is not None:
            updates["production_style"] = self.production_style
        if self.bgm_track is not None:
            updates["bgm_track"] = self.bgm_track
        if self.bgm_volume is not None:
            updates["bgm_volume"] = self.bgm_volume
        if self.anti_copyright_shield is not None:
            updates["anti_copyright_shield"] = self.anti_copyright_shield
        if self.zoom_scale is not None:
            updates["zoom_scale"] = self.zoom_scale
        if self.zoom_effect is not None:
            updates["zoom_effect"] = self.zoom_effect
        if self.video_speed is not None:
            updates["video_speed"] = self.video_speed
        if self.color_grade_enabled is not None:
            updates["color_grade_enabled"] = self.color_grade_enabled
        if self.contrast is not None:
            updates["contrast"] = self.contrast
        if self.saturation is not None:
            updates["saturation"] = self.saturation
        if self.output_language is not None:
            updates["language"] = self.output_language
        elif self.narration_voice and self.narration_voice.startswith("hi"):
            updates["language"] = "hi"
        elif self.narration_voice and self.narration_voice.startswith("gu"):
            updates["language"] = "gu"
        elif self.narration_voice and self.narration_voice.startswith("en"):
            updates["language"] = "en"
        if self.bilingual_metadata is not None:
            updates["bilingual_metadata"] = self.bilingual_metadata
        if self.generate_hindi_companion is not None:
            updates["generate_hindi_companion"] = self.generate_hindi_companion
        # Keep min/max coherent when only one bound is provided — the stored
        # requirements must stay ShortRequirements-valid (min < max).
        if "min_duration_s" in updates and "max_duration_s" not in updates:
            cur_max = float(merged.get("max_duration_s", 60.0))
            if updates["min_duration_s"] >= cur_max:
                updates["max_duration_s"] = min(updates["min_duration_s"] * 2, 179.9)
        if "max_duration_s" in updates and "min_duration_s" not in updates:
            cur_min = float(merged.get("min_duration_s", 15.0))
            if updates["max_duration_s"] <= cur_min:
                updates["min_duration_s"] = updates["max_duration_s"] / 2
        merged.update(updates)
        merged[GENERATION_KEY] = self.model_dump(mode="json", exclude_none=True)
        return merged

    # ── Settings merge (the knobs that actually reach the render) ───────

    def apply_to(self, settings: Settings) -> Settings:
        """Return a copy of ``settings`` with this config's set fields.

        Pure data operation (no validation side-effects): every target
        field is already range-validated by pydantic here or by the
        Settings/profile validators on use.
        """
        update: dict[str, Any] = {}
        if self.render_profile:
            update["render_profile"] = self.render_profile
        if self.render_framing is not None:
            update["render_framing"] = self.render_framing
            update["render_framing_override"] = self.render_framing
        elif self.bg_template_id is not None:
            update["render_framing"] = "custom_template"
            update["render_framing_override"] = "custom_template"
        if self.bg_template_id is not None:
            update["bg_template_id"] = self.bg_template_id
        if self.bg_window_x is not None:
            update["bg_window_x"] = self.bg_window_x
        if self.bg_window_y is not None:
            update["bg_window_y"] = self.bg_window_y
        if self.bg_window_w is not None:
            update["bg_window_w"] = self.bg_window_w
        if self.bg_window_h is not None:
            update["bg_window_h"] = self.bg_window_h
        if self.render_encoder is not None:
            update["render_encoder"] = self.render_encoder
        if self.captions_enabled is not None:
            update["render_caption_override"] = self.captions_enabled
        selected_voice = self.narration_voice
        if (
            not selected_voice
            and self.output_language
            and self.narration_preference != "original_audio"
        ):
            language = self.output_language.split("-", 1)[0]
            matches = [
                v for v in available_voices(settings)
                if v.language == language or language in v.supported_languages
            ]
            if not matches:
                raise GenerationConfigError(
                    f"no installed narration voice for language {self.output_language!r}"
                )
            quality_rank = {"high": 0, "medium": 1, "low": 2, "x-low": 3}
            matches.sort(key=lambda v: (not v.is_default, quality_rank.get(v.quality, 4), v.id))
            selected_voice = matches[0].id

        if selected_voice:
            voice = resolve_voice_model(settings, selected_voice)
            update["tts_provider"] = voice.provider
            if voice.provider == "chatterbox":
                update["chatterbox_reference_audio"] = voice.path
            elif voice.provider == "edge_tts":
                update["edge_tts_voice"] = voice.id
            else:
                update["piper_model"] = voice.path
                # Drop a global sidecar so Piper re-derives the selected voice's config.
                update["piper_config"] = None
        if self.speech_rate is not None:
            # Piper length-scale is a duration multiplier (inverse of rate).
            update["piper_length_scale"] = round(1.0 / self.speech_rate, 4)
            # Keep the deterministic timing budget in step with the actual
            # audio speed, else narration may not fit the window.
            update["narration_words_per_minute"] = round(
                settings.narration_words_per_minute * self.speech_rate, 2
            )
            update["narration_max_words_per_minute"] = round(
                settings.narration_max_words_per_minute * self.speech_rate, 2
            )
        if self.source_audio_volume is not None:
            update["source_audio_volume"] = self.source_audio_volume
        if self.narration_audio_volume is not None:
            update["narration_audio_volume"] = self.narration_audio_volume
        if self.ai_director_enabled is not None:
            update["ai_director_enabled"] = self.ai_director_enabled
        if self.watermark_enabled is not None:
            update["watermark_enabled"] = self.watermark_enabled
        if self.watermark_opacity is not None:
            update["watermark_opacity"] = self.watermark_opacity
        if self.watermark_x is not None:
            update["watermark_x"] = self.watermark_x
        if self.watermark_y is not None:
            update["watermark_y"] = self.watermark_y
        if self.watermark_w is not None:
            update["watermark_width"] = self.watermark_w
        if not update:
            return settings
        return settings.model_copy(update=update)


# ────────────────────────────────────────────────────────────────────────────
# Voice discovery / resolution
# ────────────────────────────────────────────────────────────────────────────


class VoiceInfo(BaseModel):
    """One selectable narration voice (paths are server-local)."""

    id: str
    label: str
    is_default: bool = False
    #: Base language code of the voice ("en", "hi", ...) — from the voice
    #: sidecar, falling back to the id prefix (``hi_IN-…`` → ``hi``).
    language: str = ""
    supported_languages: list[str] = Field(default_factory=list)
    provider: str = "piper"
    #: Piper voice quality parsed from the id suffix (high/medium/low).
    quality: str = ""
    #: Server-local model file. Excluded from API responses (never exposed).
    path: Path | None = Field(default=None, exclude=True)


def available_voices(settings: Settings) -> list[VoiceInfo]:
    """Installed Piper voices and configured local voice clones."""
    voices: dict[str, VoiceInfo] = {}
    default_path = str(settings.piper_model) if settings.piper_model else None
    root = settings.piper_voices_dir
    if not root.is_absolute():
        root = Path.cwd() / root
    candidates: list[Path] = []
    if root.is_dir():
        candidates.extend(sorted(root.glob("*.onnx")))
    if default_path:
        p = Path(default_path)
        if p.is_file() and p not in candidates:
            candidates.append(p)
    for path in candidates:
        vid = path.stem  # e.g. en_US-ryan-high (from en_US-ryan-high.onnx)
        voices[vid] = VoiceInfo(
            id=vid,
            label=_voice_label(path, vid),
            language=_voice_language(path, vid),
            quality=_voice_quality(vid),
            path=path.resolve(),
            is_default=(
                not settings.chatterbox_reference_audio.is_file()
                and default_path is not None
                and str(path.resolve()) == str(Path(default_path).resolve())
            ),
        )
    clone_path = settings.chatterbox_reference_audio
    if not clone_path.is_absolute():
        clone_path = Path.cwd() / clone_path
    if clone_path.is_file():
        voices["rohan-updated"] = VoiceInfo(
            id="rohan-updated",
            label="Rohan Updated",
            is_default=True,
            supported_languages=["en", "hi"],
            provider="chatterbox",
            path=clone_path.resolve(),
        )
    import importlib.util

    if importlib.util.find_spec("edge_tts") is not None:
        voices["gu-IN-NiranjanNeural"] = VoiceInfo(
            id="gu-IN-NiranjanNeural",
            label="Niranjan (Male, Gujarati)",
            language="gu",
            supported_languages=["gu"],
            provider="edge_tts",
            quality="high",
        )
        voices["gu-IN-DhwaniNeural"] = VoiceInfo(
            id="gu-IN-DhwaniNeural",
            label="Dhwani (Female, Gujarati)",
            language="gu",
            supported_languages=["gu"],
            provider="edge_tts",
            quality="high",
        )
    return sorted(voices.values(), key=lambda v: v.id)


def _voice_sidecar_doc(path: Path) -> dict[str, Any]:
    """Parsed ``<voice>.onnx.json`` sidecar ({} when missing/unparsable)."""
    meta = path.with_suffix("").with_suffix(".onnx.json")
    try:
        import json

        doc = json.loads(meta.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) else {}
    except Exception:  # noqa: BLE001 — metadata is best-effort
        return {}


def _voice_language(path: Path, vid: str) -> str:
    doc = _voice_sidecar_doc(path)
    lang = doc.get("language")
    if isinstance(lang, str) and lang:
        return lang.split("_", 1)[0].split("-", 1)[0].lower()
    # Fallback: Piper voice ids start with the language ("hi_IN-x-medium").
    head = vid.split("_", 1)[0].split("-", 1)[0]
    return head.lower() if 2 <= len(head) <= 3 else ""


def _voice_quality(vid: str) -> str:
    low = vid.lower()
    for q in ("high", "medium", "low", "x_low"):
        if low.endswith(q):
            return "x-low" if q == "x_low" else q
    return ""


KNOWN_VOICE_LABELS: dict[str, str] = {
    "hi_IN-pratham-medium": "Pratham (Male, Hindi)",
    "hi_IN-rohan-medium": "Rohan (Male, Hindi)",
    "hi_IN-priyamvada-medium": "Priyamvada (Female, Hindi)",
    "en_US-ryan-high": "Ryan (Male, English - High Quality)",
    "en_US-lessac-medium": "Lessac (Female, English)",
}


def _voice_label(path: Path, vid: str) -> str:
    if vid in KNOWN_VOICE_LABELS:
        return KNOWN_VOICE_LABELS[vid]
    doc = _voice_sidecar_doc(path)
    try:
        spec = doc.get("audio", {}).get("speaker", {})
        name = spec.get("name")
        if not name:
            dataset = doc.get("dataset")
            if dataset and isinstance(dataset, str):
                name = dataset.capitalize()
        if not name and "-" in vid:
            parts = vid.split("-")
            if len(parts) >= 2:
                name = parts[1].capitalize()
        name = name or vid
        qual = ""
        if "high" in vid.lower():
            qual = " (high quality)"
        elif "medium" in vid.lower():
            qual = " (medium)"
        return f"{name.replace('_', ' ')}{qual}"
    except Exception:  # noqa: BLE001 — label is cosmetic, never fatal
        return vid


def resolve_voice_model(settings: Settings, voice_id: str) -> VoiceInfo:
    """Resolve a voice id to an existing on-disk model, loudly.

    Raises :class:`GenerationConfigError` for unknown ids — the API turns
    that into a 422 so a typo can never silently keep the old voice.
    """
    if not voice_id or Path(voice_id).name != voice_id:
        raise GenerationConfigError(f"invalid narration voice id {voice_id!r}")
    for v in available_voices(settings):
        if v.id == voice_id:
            return v
    raise GenerationConfigError(
        f"unknown narration voice {voice_id!r}; available: "
        + ", ".join(v.id for v in available_voices(settings))
        or "none"
    )


# ────────────────────────────────────────────────────────────────────────────
# Language display names
# ────────────────────────────────────────────────────────────────────────────

#: Base language code → human name. Covers the Piper voices we ship/offer;
#: unknown codes fall back to the bare code (the LLM prompt still gets a
#: machine-readable value).
LANGUAGE_NAMES: dict[str, str] = {
    "en": "English",
    "hi": "Hindi",
    "mr": "Marathi",
    "gu": "Gujarati",
    "bn": "Bengali",
    "ta": "Tamil",
    "te": "Telugu",
    "kn": "Kannada",
    "ml": "Malayalam",
    "pa": "Punjabi",
    "ur": "Urdu",
    "ar": "Arabic",
    "de": "German",
    "es": "Spanish",
    "fr": "French",
    "it": "Italian",
    "pt": "Portuguese",
    "ru": "Russian",
    "ja": "Japanese",
    "zh": "Chinese",
}


def language_label(code: str) -> str:
    """Human name for a base language code ("hi" → "Hindi"); raw if unknown."""
    return LANGUAGE_NAMES.get(code.lower(), code)


def language_display(code: str) -> str:
    """Prompt-friendly display ("hi" → "Hindi (hi)") — unambiguous for LLMs."""
    name = language_label(code)
    return f"{name} ({code})" if name != code else code


# ────────────────────────────────────────────────────────────────────────────
# Requirements → config (pipeline side)
# ────────────────────────────────────────────────────────────────────────────


def generation_from_requirements(requirements: dict[str, Any] | None) -> GenerationConfig | None:
    """Parse the stored generation config from a short's requirements.

    Invalid stored configs fail LOUD at stage time (raise) rather than
    silently rendering with defaults — the API boundary validates first, so
    this only fires for hand-edited DB rows.
    """
    raw = (requirements or {}).get(GENERATION_KEY)
    if not raw:
        return None
    return GenerationConfig.model_validate(raw)
