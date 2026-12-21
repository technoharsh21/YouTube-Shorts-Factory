"""Narration generation pipeline (Phase 4).

LLM text → JSON extraction → pydantic schema → business validation →
normalization → caller persists

Mirrors the evaluation pipeline in ai/evaluation.py. The model never controls
timing; word counts and durations are recomputed from segment text, never
trusted from the model output.
"""

from __future__ import annotations

import json
import math
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from ..ai.providers import LLMProvider, ProviderError
from ..ai.registry import (
    ANIME_RECAP_PROMPT_PATH,
    EPISODIC_SERIES_PROMPT_PATH,
    HINGLISH_FUNNY_PROMPT_PATH,
    KARMA_DOWNFALL_PROMPT_PATH,
    NARRATE_PROMPT_PATH,
    SUSPENSE_MYSTERY_PROMPT_PATH,
    VIRAL_HOOK_PROMPT_PATH,
    PromptSpec,
    load_prompt,
)
from ..ai.schemas import NarrationResponse, extract_json_object
from ..candidates.model import Candidate
from ..candidates.requirements import ShortRequirements
from ..generation import language_display
from ..logging_setup import get_logger
from .model import NarrationScript, NarrationSegment, count_words
from .timing import estimate_duration_s

log = get_logger("narration.generate")

#: Upper bound on transcript text sent to the narration model (chars).
MAX_PROMPT_CHARS = 24_000


def editorial_guidance(requirements: ShortRequirements) -> str:
    guidance = (
        " Editorial policy match-scene-v1 takes precedence over style examples: "
        "match the actual scene's emotional tone. Use humor only for comedic material; "
        "do not force roasting, absurdity, panic, cliffhangers or replay loops into "
        "serious scenes. Keep all claims grounded in the transcript. End with a "
        "complete sentence and a supported payoff. Never invent a future episode."
        " Open with a scene-specific event or conflict, not a stock 'If you think' intro."
    )
    context = requirements.series_context
    if context:
        guidance += (
            f" This is part {context.part} of {context.total_parts}. "
            "Use previous_excerpt only to reconnect with established context; "
            "next_excerpt is private planning context, not a spoiler or new event "
            "that may be narrated as happening in this clip."
        )
        if context.part == context.total_parts:
            guidance += " This is the FINAL PART: deliver closure; do not promise another part."
        else:
            guidance += " Bridge to the next part only when its supplied excerpt supports it."
    if requirements.language.startswith("hi") and (requirements.tone or "").lower() not in (
        "hinglish",
        "hinglish_funny",
    ):
        guidance += (
            " STRICT PURE HINDI RULE: Write 100% in natural Hindi using Devanagari script (हिन्दी) only. "
            "Do NOT mix English words, Hinglish slang, or Latin letters (A-Z, a-z). "
            "Transliterate all character names, gadgets, and proper nouns into Devanagari "
            "(e.g. 'रिक', 'मॉर्टी'), and use natural Hindi words instead of English loanwords."
        )
    elif requirements.language.lower().startswith("gu"):
        guidance += (
            " GUJARATI NATURAL SPOKEN PODCAST RULE (NEVER SOUND LIKE GOOGLE TRANSLATE): "
            "Write 100% in natural, everyday spoken Gujarati script (ગુજરાતી) the way a real "
            "Gujarati podcaster or storyteller speaks in person — calm, warm, and conversational. "
            "NEVER use stiff, bookish, or literal translated Gujarati. "
            "Avoid textbook/formal words like 'માધ્યમથી', 'શક્ય બનશે', 'આસાનીથી', 'પ્રેમભર્યો', "
            "'જરૂરી છે', or 'આપણી પાસે... હોય તો જ તે'. Instead, use natural spoken Gujarati "
            "connectors and endings like 'હોય ને', 'સમજો', 'એટલે', 'પણ', 'તો પછી', 'મળી જાય', "
            "'હોવો જોઈએ', and short, breathable sentences with natural pauses. "
            "Transliterate common modern/English words naturally into Gujarati script "
            "(e.g., 'મેનિફેસ્ટેશન', 'ક્લેરિટી', 'ઝોમેટો') so the voiceover flows smoothly."
        )
    return guidance


def series_ending_errors(text: str, requirements: ShortRequirements) -> list[str]:
    context = requirements.series_context
    if (context and context.part == context.total_parts
            and requirements.language.startswith("en")
            and re.search(
                rf"\b(next part|to be continued|part\s+{context.total_parts + 1})\b",
                text, re.IGNORECASE)):
        return ["the final series part must deliver closure, not promise another part"]
    return []


@dataclass
class NarrationOutcome:
    """Result of one narration generation attempt."""

    script: NarrationScript | None = None
    error: str | None = None
    attempts: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)


def word_budget(candidate: Candidate, max_words_per_minute: float) -> int:
    """Max words that still fit the window at the fastest admissible TTS rate.

    Mirrors what ``timing.apply_timing`` will try before raising.
    """
    return math.floor(candidate.duration_s * max_words_per_minute / 60.0)


def min_word_budget(candidate: Candidate, words_per_minute: float) -> int:
    """Minimum acceptable word count aligned with the video duration guard.

    ``_get_effective_recap_duration`` extends any narrated video to at least
    85 % of ``candidate.duration_s`` so the video never collapses to a stub.
    The word-count floor must match: words < 85 % of target produce a TTS
    clip shorter than the video, leaving audible silence at the end.

    Floor per clip type:
    - episode_recap        → 85 % (aligned with the 85 % video-duration guard)
    - <15 s micro-clips    → 20 % (very short; any real narration is fine)
    - 15–45 s short clips  → 85 % (match the 85 % video-duration guard)
    - ≥45 s longer clips   → 85 % (same guard; previously too low, causing silence)
    """
    if candidate.generation_method == "episode_recap":
        # 85 % floor — aligned with the 85 % video-duration guard in
        # _get_effective_recap_duration so recaps never leave a silent tail.
        return max(20, math.floor(target_word_budget(candidate, words_per_minute) * 0.85))
    if candidate.duration_s < 15.0:
        return max(1, math.floor(candidate.duration_s * (words_per_minute / 60.0) * 0.20))
    # 85 % floor for all clips ≥15 s — aligned with the 85 % video-duration
    # guard in _get_effective_recap_duration so narration always covers the
    # rendered video length without leaving a silent tail.
    return max(10, math.floor(target_word_budget(candidate, words_per_minute) * 0.85))


def target_word_budget(candidate: Candidate, words_per_minute: float) -> int:
    """Target word count for continuous narration naturally covering the moment."""
    effective_dur = max(5.0, candidate.duration_s - 0.6)
    return max(10, round(effective_dur * (words_per_minute / 60.0)))


def recap_word_rates(
    words_per_minute: float,
    max_words_per_minute: float,
    *,
    is_default: bool = False,
    language: str = "en",
) -> tuple[float, float]:
    """Use a listenable recap budget when global narration rates are at their defaults.

    Hindi Devanagari reads slower than English, so Hindi recaps get a
    calibrated 135/160 wpm pace instead of the English 175/205 wpm pace.
    """
    if words_per_minute == 150.0 or is_default:
        lang = language.lower()
        if lang.startswith("hi"):
            return 135.0, 160.0
        if lang.startswith("gu"):
            return 110.0, 130.0
        return 175.0, 205.0
    return words_per_minute, max_words_per_minute


def hindi_word_rates(words_per_minute: float, max_words_per_minute: float) -> tuple[float, float]:
    """Hindi Devanagari reads slower than English — calibrate WPM budget accordingly.

    Hindi TTS at the same length-scale produces longer audio than English because
    Devanagari words are denser. Using English WPM budgets causes the LLM to write
    too many words, resulting in narration that runs faster than the subtitle display
    or overflows the candidate window.

    Default Hindi rate: 120 wpm (target), 145 wpm (max).
    If the user has manually configured a custom WPM (not the default 150), honour it.
    """
    if words_per_minute == 150.0:
        return 120.0, 145.0
    # Scale proportionally if user configured a non-default rate
    scale = words_per_minute / 150.0
    return round(120.0 * scale, 2), round(145.0 * scale, 2)


def gujarati_word_rates(words_per_minute: float, max_words_per_minute: float) -> tuple[float, float]:
    """Gujarati neural TTS articulates at a calm, measured pace — calibrate WPM budget.

    Using English WPM (150-205) causes the LLM to write ~50-65% too many Gujarati words,
    forcing post-TTS atempo speedup that ruins the calm podcast/explainer tone.

    Default Gujarati rate: 105 wpm (target), 125 wpm (max).
    """
    if words_per_minute == 150.0:
        return 105.0, 125.0
    scale = words_per_minute / 150.0
    return round(105.0 * scale, 2), round(125.0 * scale, 2)


def viral_hook_word_rates(
    words_per_minute: float,
    max_words_per_minute: float,
) -> tuple[float, float]:
    """Use a slightly slower narration pace for English viral_hook moments.

    Viral-hook commentary leaves breathing room for original dialogue, so the
    default 170 WPM budget can over-require words on ~35s clips.
    """
    if words_per_minute in (150.0, 170.0):
        return 145.0, 180.0
    return words_per_minute, max_words_per_minute


def recommended_segment_count(duration_s: float) -> str:
    """Recommended segment count based on moment duration."""
    if duration_s < 15.0:
        return "1 to 2 short segments (within the total word budget)"
    if duration_s <= 35.0:
        return "3 to 4 segments (each 18-24 words)"
    if duration_s <= 65.0:
        return "4 to 6 segments (each 20-25 words)"
    if duration_s <= 85.0:
        return "6 to 8 segments (each 20-25 words)"
    if duration_s <= 110.0:
        return "8 to 10 segments (each 22-26 words)"
    return "10 to 13 segments (each 22-28 words)"


def retry_feedback_prompt(
    last_errors: list[str],
    previous_draft: NarrationResponse | None = None,
) -> str:
    """Format validation feedback (and previous draft when available) for a retry attempt."""
    if not last_errors:
        return ""
    msg = (
        "\n\nYour previous response FAILED validation:\n- "
        + "\n- ".join(last_errors[:10])
    )
    if previous_draft is not None and previous_draft.segments:
        msg += (
            "\n\nYour previous draft was:\n"
            + previous_draft.model_dump_json()
            + "\nExpand or adjust that draft to fix every issue above, "
            "and respond with ONLY the updated JSON object."
        )
    else:
        msg += "\nFix every issue and respond with ONLY the JSON object."
    if any("narration too short" in e.lower() for e in last_errors):
        msg += (
            " It is OKAY to add extra commentary, context, setup, and reactions "
            "across the segments — prioritize meeting the minimum word count over brevity."
        )
    return msg


def _build_payload(
    candidate: Candidate,
    requirements: ShortRequirements,
    words_per_minute: float,
    max_words_per_minute: float,
    visual_scenes: list[dict[str, Any]] | None = None,
) -> str:
    """Build the candidate JSON for the narration prompt.

    The AI needs the transcript, context, explicit min/target/max word budgets
    derived from candidate duration and TTS speech rates.
    """
    budget = word_budget(candidate, max_words_per_minute)
    target_words = min(budget, target_word_budget(candidate, words_per_minute))
    min_words = min_word_budget(candidate, words_per_minute)
    seg_count = recommended_segment_count(candidate.duration_s)
    payload = {
        "candidate": {
            "candidate_id": candidate.candidate_id,
            "duration_s": round(candidate.duration_s, 3),
            "language": requirements.language,
            "tone": requirements.tone or "neutral",
            "min_words": min_words,
            "target_words": target_words,
            "max_words": budget,
            "target_segments": seg_count,
            "duration_instruction": (
                f"This video is {candidate.duration_s:.0f}s long. "
                f"Write {seg_count} (~{target_words} words)."
            ),
            "transcript": candidate.text,
            "visual_scenes": visual_scenes or [],
        },
        "requirements": {
            "tone": requirements.tone or "",
            # Human-readable ("Hindi (hi)") so the model never has to guess
            # what an ISO code means for the OUTPUT language.
            "language": language_display(requirements.language),
            "target_language_code": requirements.language,
            "subject": requirements.subject or "",
            "topic": requirements.topic or "",
            "series_badge": getattr(requirements, "series_badge", "")
            or getattr(candidate, "series_badge", ""),
            "production_style": getattr(requirements, "production_style", ""),
            "custom_instruction": (
                f"Write all narration text strictly in {language_display(requirements.language)}. "
                + "If the transcript is in a foreign language (Japanese, French, Spanish, "
                "etc.), translate the story into the requested target language. "
                + (requirements.custom_instruction or "")
            ).strip(),
        },
    }
    return json.dumps(payload, ensure_ascii=False, indent=1)


def generate_narration(
    candidate: Candidate,
    requirements: ShortRequirements,
    provider: LLMProvider,
    *,
    provider_model: str = "",
    max_retries: int = 2,
    words_per_minute: float = 150.0,
    max_words_per_minute: float = 190.0,
    segment_gap_s: float = 0.3,
    prompt: PromptSpec | None = None,
    visual_scenes: list[dict[str, Any]] | None = None,
    initial_errors: list[str] | None = None,
) -> NarrationOutcome:
    """Generate, validate and normalize one narration script (untimed).

    The model supplies text only; word counts and the duration estimate are
    recomputed here. Segment timestamps are assigned separately by the
    timing stage (``apply_timing``) — never by this function and never by
    the model. If the final script cannot fit the candidate window the
    timing stage fails loudly so narration is regenerated with a tighter
    word budget; nothing is silently truncated.
    """
    if prompt is None:
        tone_lower = (requirements.tone or "").lower()
        gen_method = getattr(candidate, "generation_method", "")
        series_badge = getattr(requirements, "series_badge", "") or getattr(
            candidate, "series_badge", ""
        )
        prod_style = getattr(requirements, "production_style", "").lower()

        if (
            requirements.series_context is not None
            or series_badge.upper().startswith("PART")
            or "part" in series_badge.lower()
            or tone_lower in ("series", "episodic", "multi_part")
            or prod_style in ("series", "episodic")
            or gen_method in ("series", "episodic")
        ):
            prompt = load_prompt(EPISODIC_SERIES_PROMPT_PATH)
            if words_per_minute == 150.0:
                words_per_minute = 165.0
                max_words_per_minute = 195.0
        elif (
            gen_method == "viral_hook"
            or tone_lower in ("viral_hook", "viral", "high_retention", "hook_optimized")
            or prod_style == "viral_hook"
        ):
            prompt = load_prompt(VIRAL_HOOK_PROMPT_PATH)
            if not requirements.language.lower().startswith(("hi", "gu")):
                words_per_minute, max_words_per_minute = viral_hook_word_rates(
                    words_per_minute, max_words_per_minute
                )
        elif gen_method == "episode_recap" or tone_lower in (
            "anime_recap",
            "anime",
            "recap",
            "story_explainer",
        ):
            prompt = load_prompt(ANIME_RECAP_PROMPT_PATH)
            if requirements.language.lower().startswith("hi"):
                if words_per_minute == 150.0:
                    words_per_minute, max_words_per_minute = 135.0, 160.0
                else:
                    words_per_minute, max_words_per_minute = hindi_word_rates(
                        words_per_minute, max_words_per_minute
                    )
            elif requirements.language.lower().startswith("gu"):
                if words_per_minute == 150.0:
                    words_per_minute, max_words_per_minute = 110.0, 130.0
                else:
                    words_per_minute, max_words_per_minute = gujarati_word_rates(
                        words_per_minute, max_words_per_minute
                    )
            else:
                words_per_minute, max_words_per_minute = recap_word_rates(
                    words_per_minute,
                    max_words_per_minute,
                    language=requirements.language,
                )
        elif gen_method == "karma_downfall" or tone_lower in (
            "karma_downfall",
            "karma",
            "downfall",
            "greed_karma",
            "hubris",
        ):
            prompt = load_prompt(KARMA_DOWNFALL_PROMPT_PATH)
            if words_per_minute == 150.0:
                words_per_minute = 175.0
                max_words_per_minute = 205.0
        elif gen_method == "suspense_mystery" or tone_lower in (
            "suspense_mystery",
            "suspense",
            "mystery",
            "dark_secret",
            "investigation",
        ):
            prompt = load_prompt(SUSPENSE_MYSTERY_PROMPT_PATH)
            if words_per_minute == 150.0:
                words_per_minute = 165.0
                max_words_per_minute = 195.0
        elif tone_lower in (
            "hinglish_funny",
            "hinglish",
        ):
            # Explicit Hinglish Funny: Hindi+English mix for Indian audiences
            prompt = load_prompt(HINGLISH_FUNNY_PROMPT_PATH)
            if words_per_minute == 150.0:
                words_per_minute = 140.0
                max_words_per_minute = 170.0
            else:
                words_per_minute, max_words_per_minute = hindi_word_rates(
                    words_per_minute, max_words_per_minute
                )
        else:
            prompt = load_prompt(NARRATE_PROMPT_PATH)
            # Apply Hindi-specific WPM budget for any Hindi-language narration
            # (not just Hinglish/funny tone) — prevents fast narration and
            # subtitle/audio desync when user explicitly selects Hindi output.
            if requirements.language.lower().startswith("hi"):
                words_per_minute, max_words_per_minute = hindi_word_rates(
                    words_per_minute, max_words_per_minute
                )
            elif requirements.language.lower().startswith("gu"):
                words_per_minute, max_words_per_minute = gujarati_word_rates(
                    words_per_minute, max_words_per_minute
                )
        # Ensure non-hinglish_funny Hindi/Gujarati branches (series, viral_hook, karma_downfall,
        # suspense_mystery) also respect Indic speech-rate limits so narrate matches _h_time.
        if (
            requirements.language.lower().startswith("hi")
            and prompt.id != "moment-narration/hinglish-funny"
            and words_per_minute > 145.0
        ):
            words_per_minute, max_words_per_minute = hindi_word_rates(
                words_per_minute, max_words_per_minute
            )
        elif (
            requirements.language.lower().startswith("gu")
            and words_per_minute > 125.0
        ):
            words_per_minute, max_words_per_minute = gujarati_word_rates(
                words_per_minute, max_words_per_minute
            )
    payload_json = _build_payload(
        candidate, requirements, words_per_minute, max_words_per_minute, visual_scenes
    )
    budget = word_budget(candidate, max_words_per_minute)
    if len(payload_json) > MAX_PROMPT_CHARS:
        payload_json = payload_json[:MAX_PROMPT_CHARS] + "\n…truncated"

    system = (
        "You write original voiceover narration for a short-video moment. "
        "Respond ONLY with a JSON object in the exact schema given. "
        "Do not output timestamps. Do not output any field not in the schema."
    ) + editorial_guidance(requirements)
    if visual_scenes:
        system += (
            " Match the narration to the supplied visual_scenes in chronological order. "
            "Describe the visible actions and reactions as they happen; use the transcript "
            "for spoken facts and names. Do not narrate a different event or invent visuals."
        )
    base_user = prompt.render(
        requirements=requirements.model_dump_json(), candidate_json=payload_json
    )

    outcome = NarrationOutcome()
    last_errors: list[str] = [e for e in (initial_errors or []) if e]
    is_short_retry = any("narration too short" in e.lower() for e in last_errors)
    last_draft: NarrationResponse | None = None
    collected: NarrationResponse | None = None

    for attempt in range(1, max_retries + 2):
        user = base_user + retry_feedback_prompt(last_errors, last_draft)
        outcome.attempts = attempt
        try:
            raw = provider.complete(system, user)
        except ProviderError as exc:
            last_errors = [f"provider error: {exc}"]
            last_draft = None
            log.warning(
                "narration provider call failed", extra={"attempt": attempt, "error": str(exc)}
            )
            continue

        try:
            obj = extract_json_object(raw)
            collected = NarrationResponse.model_validate(obj)
        except (ValueError, TypeError) as exc:
            last_errors = [f"output invalid: {exc}"]
            last_draft = None
            continue

        errors: list[str] = []
        if collected.candidate_id != candidate.candidate_id:
            log.warning(
                "narration candidate_id mismatch normalized",
                extra={"expected": candidate.candidate_id, "got": collected.candidate_id},
            )
            collected = collected.model_copy(update={"candidate_id": candidate.candidate_id})
        if not collected.segments:
            errors.append("no segments in response")
        for seg in collected.segments:
            if len(seg.text.split()) == 0:
                errors.append(f"segment {seg.segment_id} has no words")
        total_words = sum(len(seg.text.split()) for seg in collected.segments)
        if total_words > budget:
            errors.append(
                f"narration too long: {total_words} words exceed the "
                f"{budget}-word budget for this "
                f"{candidate.duration_s:.1f}s window — rewrite SHORTER, "
                "keeping only the strongest lines"
            )
        target_words = target_word_budget(candidate, words_per_minute)
        min_words = (
            max(10, math.floor(target_words * 0.60))
            if is_short_retry
            else min_word_budget(candidate, words_per_minute)
        )
        if total_words < min_words:
            deficit = min_words - total_words
            errors.append(
                f"narration too short: {total_words} words is too brief for a "
                f"{candidate.duration_s:.1f}s video (minimum {min_words} words, "
                f"target {target_words} words) — add at least {deficit} more words "
                "across the commentary/context segments to cover the full duration"
            )
        if collected.segments:
            last_seg = collected.segments[-1]
            last_text = last_seg.text.strip()
            errors.extend(series_ending_errors(last_text, requirements))
            if last_text.endswith(("...", "…")):
                errors.append(
                    f"the final segment ({last_seg.segment_id}) must be a complete sentence "
                    "and must not trail off with ellipses (...) — provide a complete "
                    "final punchline or closing line"
                )
            elif any(
                last_text.lower().endswith(w)
                for w in (" that", " of", " because", " which is why", " and", " with")
            ):
                errors.append(
                    f"the final segment ({last_seg.segment_id}) ends on an unfinished half-clause "
                    f"({last_text[-15:]!r}) — write a complete, grammatically sound sentence"
                )
        last_errors = errors
        last_draft = collected if errors else None
        if not errors:
            break

    if collected is None or last_errors:
        return NarrationOutcome(
            error=(
                f"no valid narration after {outcome.attempts} attempt(s): "
                + (last_errors[0] if last_errors else "unknown")
            ),
            attempts=outcome.attempts,
            metadata={
                "prompt_id": prompt.id,
                "prompt_version": prompt.version,
                "provider": provider.name,
                "model": provider_model or provider.name,
                "words_per_minute": words_per_minute,
            },
        )

    # Normalize: recompute word counts, discard any timing the model invented.
    norm_segments: list[NarrationSegment] = []
    for i, raw_seg in enumerate(collected.segments):
        cleaned_text = raw_seg.text.strip()
        if i == len(collected.segments) - 1:
            while cleaned_text.endswith((".", "…")):
                cleaned_text = cleaned_text.rstrip(".…").strip()
            if cleaned_text and not cleaned_text.endswith(("!", "?", ".")):
                cleaned_text += "."
        words = count_words(cleaned_text)
        norm_segments.append(
            NarrationSegment(
                segment_id=raw_seg.segment_id,
                text=cleaned_text,
                role=raw_seg.role,
                relative_start_s=0.0,
                relative_end_s=0.0,
                word_count=words,
            )
        )

    script = NarrationScript(
        script_id=f"narr_{uuid.uuid4().hex[:12]}",
        candidate_id=candidate.candidate_id,
        project_id=candidate.project_id,
        source_id=candidate.source_id,
        language=requirements.language,
        tone=requirements.tone or "",
        narration_disabled=False,
        segments=norm_segments,
        full_text=" ".join(s.text for s in norm_segments),
        word_count=sum(s.word_count for s in norm_segments),
        estimated_duration_s=estimate_duration_s(
            sum(s.word_count for s in norm_segments), words_per_minute
        ),
        candidate_duration_s=candidate.duration_s,
        prompt_id=prompt.id,
        prompt_version=prompt.version,
        provider=provider.name,
        model=provider_model or provider.name,
        origin="generated",
        words_per_minute=words_per_minute,
        created_at=datetime.now(UTC),
    )

    outcome.script = script
    outcome.metadata = {
        "editorial_policy": "match-scene-v1",
        "prompt_id": prompt.id,
        "prompt_version": prompt.version,
        "provider": provider.name,
        "model": provider_model or provider.name,
        "words_per_minute": words_per_minute,
        "segment_gap_s": segment_gap_s,
    }
    return outcome


def disabled_narration(
    candidate: Candidate,
    requirements: ShortRequirements,
    prompt: PromptSpec | None = None,
) -> NarrationScript:
    """Return an honest 'disabled' script when narration_preference=original_audio."""
    return NarrationScript(
        script_id=f"narr_{uuid.uuid4().hex[:12]}",
        candidate_id=candidate.candidate_id,
        project_id=candidate.project_id,
        source_id=candidate.source_id,
        language=requirements.language,
        tone=requirements.tone or "",
        narration_disabled=True,
        segments=[],
        full_text="",
        word_count=0,
        estimated_duration_s=0.0,
        candidate_duration_s=candidate.duration_s,
        prompt_id=prompt.id if prompt else "",
        prompt_version=prompt.version if prompt else None,
        provider="",
        model="",
        origin="disabled",
        words_per_minute=None,
        created_at=datetime.now(UTC),
    )
