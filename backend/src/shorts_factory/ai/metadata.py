"""AI-generated YouTube metadata (title / description / tags).

Honesty contract (audit M3 follow-up): the model is given ONLY the short's
own narration text and transcript excerpt — so it can describe the video,
not invent it. Output is schema-validated, length-clamped to YouTube's
real limits (title 100, description 5000, tags ≤ 15), and stored with
provenance (provider/model/prompt version). A provider failure surfaces
as a failed job, never as fabricated placeholder text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from .providers import LLMProvider, ProviderError
from .registry import METADATA_BILINGUAL_PROMPT_PATH, METADATA_PROMPT_PATH, PromptSpec, load_prompt
from .schemas import extract_json_object

#: YouTube-side hard limits (googleapis.com/youtube/reference/rest/v3/
#: videos#resource-representations): title 100 chars, description 5000.
TITLE_MAX = 100
DESCRIPTION_MAX = 5000
TAGS_MAX_COUNT = 15
TAG_MAX_LEN = 30


class MetadataDraftModel(BaseModel):
    """Validated model output. Extra keys rejected; lengths clamped later."""

    title: str = Field(min_length=1, max_length=500)
    thumbnail_hook: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=20000)
    tags: list[str] = Field(default_factory=list, max_length=64)
    title_suggestions: list[str] = Field(default_factory=list, max_length=12)


@dataclass(frozen=True)
class MetadataDraft:
    """One clean, YouTube-shaped metadata proposal + its provenance."""

    title: str
    description: str
    tags: tuple[str, ...]
    provider: str
    model: str
    prompt_id: str
    prompt_version: int
    thumbnail_hook: str = ""
    title_suggestions: tuple[str, ...] = ()


class MetadataGenerationError(RuntimeError):
    """Generation could not produce a usable draft (never faked)."""


def _clean_tags(raw: list[str]) -> tuple[str, ...]:
    seen: dict[str, None] = {}
    for tag in raw:
        t = " ".join(str(tag).split()).lower().strip(",.;:")
        if not t or len(t) > TAG_MAX_LEN:
            continue
        seen.setdefault(t, None)
        if len(seen) >= TAGS_MAX_COUNT:
            break
    return tuple(seen)


def _clean_description(desc: str) -> str:
    """Remove artificial template section headers like 'THE HOOK:' or '1. 🔥 THE HOOK:'."""
    cleaned_lines = []
    for line in desc.splitlines():
        l = re.sub(
            r"^(?:\d+[\.\)]\s*)?(?:[^\w\s#]+\s*)?(?:THE\s+HOOK|HOOK|THE\s+STORY(?:\s*/\s*BREAKDOWN)?|THE\s+STORY|BREAKDOWN|ENGAGEMENT\s*(?:&|\+)?\s*CTA|CTA|CALL\s+TO\s+ACTION|HASHTAGS)\s*:\s*",
            "",
            line,
            flags=re.IGNORECASE,
        ).strip()
        cleaned_lines.append(l)
    text = "\n".join(cleaned_lines)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:DESCRIPTION_MAX]


def clamp_draft(draft: MetadataDraftModel) -> MetadataDraftModel:
    """Enforce YouTube limits deterministically (never trust the model)."""
    title = " ".join(draft.title.split())[:TITLE_MAX].strip()
    thumbnail_hook = " ".join(draft.thumbnail_hook.split())[:80].strip()
    description = _clean_description(draft.description)
    return MetadataDraftModel(
        title=title,
        thumbnail_hook=thumbnail_hook,
        description=description,
        tags=draft.tags,
        title_suggestions=draft.title_suggestions,
    )


def generate_metadata(
    provider: LLMProvider,
    *,
    provider_model: str = "",
    language: str,
    tone: str,
    duration_s: float,
    narration_text: str,
    transcript_text: str,
    max_retries: int = 2,
    prompt: PromptSpec | None = None,
    bilingual: bool = False,
) -> MetadataDraft:
    """Generate metadata from the short's OWN content.

    When ``bilingual=True`` (or ``language`` starts with ``"hi"``), uses the
    Hinglish bilingual prompt that produces Hindi+English mixed titles,
    Hinglish descriptions, and dual-language tags for Indian audiences.

    Raises :class:`MetadataGenerationError` when nothing usable came back
    (provider errors, unparseable output) — callers record the failure.
    """
    # Auto-select bilingual prompt for Hindi videos or when explicitly requested.
    _bilingual = bilingual or (language or "en").lower().startswith("hi")
    if prompt is None:
        spec = load_prompt(METADATA_BILINGUAL_PROMPT_PATH if _bilingual else METADATA_PROMPT_PATH)
    else:
        spec = prompt
    if not narration_text.strip():
        raise MetadataGenerationError(
            "no narration text to base metadata on — refusing to invent it")
    system = (
        "You generate YouTube metadata. Reply with exactly one JSON object."
    )
    user = spec.render(
        language=language or "en",
        tone=tone or "neutral",
        duration_s=f"{duration_s:.0f}",
        narration_text=narration_text.strip()[:8000],
        transcript_text=transcript_text.strip()[:4000] or "(no transcript)",
    )

    last_errors: list[str] = []
    for _attempt in range(max_retries + 1):
        try:
            raw = provider.complete(system, user)
        except ProviderError as exc:
            last_errors = [f"provider error: {exc}"]
            continue
        try:
            obj: dict[str, Any] = extract_json_object(raw)
            parsed = clamp_draft(MetadataDraftModel.model_validate(obj))
        except (ValueError, ValidationError) as exc:
            last_errors = [f"invalid metadata response: {exc}"]
            continue
        return MetadataDraft(
            title=parsed.title,
            thumbnail_hook=parsed.thumbnail_hook,
            description=parsed.description,
            tags=_clean_tags(parsed.tags),
            provider=provider.name,
            model=provider_model or provider.name,
            prompt_id=spec.id,
            prompt_version=spec.version,
            title_suggestions=tuple(dict.fromkeys(
                title for item in parsed.title_suggestions
                if (title := " ".join(item.split())[:TITLE_MAX].strip())
            ))[:6],
        )
    raise MetadataGenerationError(
        "metadata generation failed after retries: "
        + "; ".join(last_errors)[:400])


def generate_thumbnail_hook(
    provider: LLMProvider,
    *,
    language: str,
    narration_text: str,
) -> str:
    """Generate a punchy 3-5 word curiosity/negative thumbnail hook from narration.

    Returns ``""`` on any error so thumbnail generation can safely fall back.
    """
    if not narration_text.strip():
        return ""
    lang_label = "Hinglish (Hindi + English mix)" if (language or "").lower().startswith("hi") else "English"
    system = (
        "You write ultra-short YouTube thumbnail hooks. "
        "Reply with ONLY a JSON object: {\"thumbnail_hook\": \"...\"}."
    )
    user = (
        f"Language: {lang_label}\n"
        "Write ONE punchy 3-to-5 word thumbnail text (max 36 chars) that creates high "
        "curiosity or negative tension (warning, mistake, betrayal, shock, consequence) "
        "about this video WITHOUT spoiling the ending and WITHOUT copying the first sentence.\n\n"
        f"NARRATION:\n{narration_text.strip()[:2500]}"
    )
    try:
        raw = provider.complete(system, user)
        obj = extract_json_object(raw)
        hook = " ".join(str(obj.get("thumbnail_hook") or "").split())[:60].strip()
        return hook
    except Exception:  # noqa: BLE001 — non-fatal helper
        return ""


def draft_to_meta(draft: MetadataDraft, *, at: str) -> dict[str, Any]:
    """Build the metadata fragment consumed by generation and metadata flows.

    Keys ``title``/``description``/``tags`` are exactly what
    downstream metadata builders read; ``metadata`` carries the provenance so
    the UI can show where the text came from.
    """
    out: dict[str, Any] = {
        "title": draft.title,
        "description": draft.description,
        "tags": list(draft.tags),
        "metadata": {
            "state": "generated",
            "provider": draft.provider,
            "model": draft.model,
            "prompt_id": draft.prompt_id,
            "prompt_version": draft.prompt_version,
            "thumbnail_hook": draft.thumbnail_hook,
            "title_suggestions": list(draft.title_suggestions),
            "error": None,
            "at": at,
        },
    }
    if draft.thumbnail_hook:
        out["thumbnail_hook"] = draft.thumbnail_hook
    return out
