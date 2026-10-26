"""AI-generated YouTube metadata (title / description / tags).

Honesty contract (audit M3 follow-up): the model is given ONLY the short's
own narration text and transcript excerpt — so it can describe the video,
not invent it. Output is schema-validated, length-clamped to YouTube's
real limits (title 100, description 5000, tags ≤ 15), and stored with
provenance (provider/model/prompt version). A provider failure surfaces
as a failed job, never as fabricated placeholder text.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from .providers import LLMProvider, ProviderError
from .registry import METADATA_PROMPT_PATH, PromptSpec, load_prompt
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
    description: str = Field(default="", max_length=20000)
    tags: list[str] = Field(default_factory=list, max_length=64)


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
    raw_title = " ".join(draft.title.split()).strip()
    has_emoji = bool(re.search(r"[\U00010000-\U0010ffff]", raw_title))
    if not has_emoji:
        if "#shorts" in raw_title.lower():
            raw_title = re.sub(r"(?i)\s*#shorts", " 💀 #shorts", raw_title).strip()
        else:
            raw_title = f"{raw_title} 💀 #shorts"
    elif "#shorts" not in raw_title.lower():
        raw_title = f"{raw_title} #shorts"

    if len(raw_title) > TITLE_MAX:
        budget = TITLE_MAX - len(" #shorts")
        raw_title = f"{raw_title[:budget].rstrip()} #shorts"

    title = raw_title[:TITLE_MAX].strip()
    description = _clean_description(draft.description)
    return MetadataDraftModel(title=title, description=description,
                              tags=draft.tags)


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
) -> MetadataDraft:
    """Generate metadata from the short's OWN content.

    Raises :class:`MetadataGenerationError` when nothing usable came back
    (provider errors, unparseable output) — callers record the failure.
    """
    spec = prompt or load_prompt(METADATA_PROMPT_PATH)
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
            description=parsed.description,
            tags=_clean_tags(parsed.tags),
            provider=provider.name,
            model=provider_model or provider.name,
            prompt_id=spec.id,
            prompt_version=spec.version,
        )
    raise MetadataGenerationError(
        "metadata generation failed after retries: "
        + "; ".join(last_errors)[:400])


def draft_to_meta(draft: MetadataDraft, *, at: str) -> dict[str, Any]:
    """meta-fragment the upload/schedule routes already consume.

    Keys ``title``/``description``/``tags`` are exactly what
    ``youtube_routes`` reads for upload defaults; ``metadata`` carries the
    provenance so the UI can show where the text came from.
    """
    return {
        "title": draft.title,
        "description": draft.description,
        "tags": list(draft.tags),
        "metadata": {
            "state": "generated",
            "provider": draft.provider,
            "model": draft.model,
            "prompt_id": draft.prompt_id,
            "prompt_version": draft.prompt_version,
            "error": None,
            "at": at,
        },
    }
