"""Routed narration generation using AIRouter (Phase 13).

Wraps generate_narration with router integration:
- Routes NARRATION_GENERATION tasks through AIRouter
- Handles fallback chains
- Records health, telemetry, provenance
- Preserves all validation semantics from narration/generate.py
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from ..candidates.model import Candidate
from ..candidates.requirements import ShortRequirements
from ..logging_setup import get_logger
from ..narration.generate import (
    NarrationOutcome,
    _build_payload,
    editorial_guidance,
    min_word_budget,
    recap_word_rates,
    retry_feedback_prompt,
    series_ending_errors,
    target_word_budget,
    viral_hook_word_rates,
    word_budget,
)
from ..narration.model import NarrationScript, NarrationSegment, count_words
from ..narration.timing import estimate_duration_s
from .registry import (
    ANIME_RECAP_PROMPT_PATH,
    EPISODIC_SERIES_PROMPT_PATH,
    HINGLISH_FUNNY_PROMPT_PATH,
    KARMA_DOWNFALL_PROMPT_PATH,
    NARRATE_PROMPT_PATH,
    SUSPENSE_MYSTERY_PROMPT_PATH,
    VIRAL_HOOK_PROMPT_PATH,
    load_prompt,
)
from .router import (
    AIRouter,
    sanitize_error,
)
from .routing import (
    AITask,
)
from .schemas import NarrationResponse, extract_json_object

log = get_logger("ai.routed_narration")

MAX_PROMPT_CHARS = 24_000


def generate_narration_routed(
    candidate: Candidate,
    requirements: ShortRequirements,
    router: AIRouter,
    *,
    words_per_minute: float = 150.0,
    max_words_per_minute: float = 190.0,
    segment_gap_s: float = 0.3,
    max_retries: int = 2,
    visual_scenes: list[dict[str, Any]] | None = None,
    initial_errors: list[str] | None = None,
) -> NarrationOutcome:
    """Generate narration using router-selected provider with fallback chains.

    This is the Phase 13 replacement for narration.generate.generate_narration
    that uses AIRouter. It preserves all validation semantics.
    """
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
        if not requirements.language.startswith("hi"):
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
        words_per_minute, max_words_per_minute = recap_word_rates(
            words_per_minute, max_words_per_minute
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
        prompt = load_prompt(NARRATE_PROMPT_PATH)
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

    last_errors: list[str] = [e for e in (initial_errors or []) if e]
    is_short_retry = any("narration too short" in e.lower() for e in last_errors)
    last_draft: NarrationResponse | None = None
    collected: NarrationResponse | None = None
    attempts = 0

    # Route the task
    routing_result = router.route(AITask.NARRATION_GENERATION)
    primary = routing_result.selected
    fallback_chain = routing_result.fallback_chain

    # Build all providers in order
    all_providers: list[tuple[str, str]] = []
    all_providers.append((primary.provider, primary.model))
    for fb in fallback_chain:
        all_providers.append((fb.provider, fb.model))

    current_provider = primary.provider
    fallback_level = 0

    # Try each provider
    for prov_name, _prov_model in all_providers:
        for attempt in range(1, max_retries + 2):
            attempts += 1
            user = base_user + retry_feedback_prompt(last_errors, last_draft)

            # Get provider
            llm = router._registry.llm_providers.get(prov_name)
            if llm is None:
                last_errors = [f"provider {prov_name} not available"]
                last_draft = None
                break

            try:
                raw = llm.complete(system, user)
                router.record_success(prov_name)
            except Exception as exc:  # noqa: BLE001
                category = router.classify_error(exc)
                router.record_failure(prov_name, category)
                sanitized = sanitize_error(str(exc))
                last_errors = [f"provider error: {sanitized}"]
                last_draft = None
                log.warning(
                    "narration provider call failed",
                    extra={"context": {"attempt": attempt, "error": sanitized}},
                )
                if router.should_retry(category, attempt):
                    continue
                break

            # Parse
            try:
                obj = extract_json_object(raw)
                collected = NarrationResponse.model_validate(obj)
            except (ValueError, TypeError) as exc:
                last_errors = [f"output invalid: {exc}"]
                last_draft = None
                continue

            # Validate
            errors: list[str] = []
            if collected.candidate_id != candidate.candidate_id:
                errors.append(
                    f"candidate_id mismatch: expected {candidate.candidate_id!r}, "
                    f"got {collected.candidate_id!r}"
                )
            if not collected.segments:
                errors.append("no segments in response")
            for seg in collected.segments:
                if len(seg.text.split()) == 0:
                    errors.append(f"segment {seg.segment_id} has no words")
            total_words = sum(len(s.text.split()) for s in collected.segments)
            if total_words > budget:
                errors.append(
                    f"narration too long: {total_words} words exceed the "
                    f"{budget}-word budget for this "
                    f"{candidate.duration_s:.1f}s window — rewrite SHORTER, "
                    "keeping only the strongest lines"
                )
            target_words = target_word_budget(candidate, words_per_minute)
            min_words = (
                max(10, int(target_words * 0.60))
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
                        f"the final segment ({last_seg.segment_id}) "
                        "ends on an unfinished half-clause "
                        f"({last_text[-15:]!r}) — write a complete, grammatically sound sentence"
                    )
            last_errors = errors
            last_draft = collected if errors else None
            if not errors:
                break

        if collected is not None and not last_errors:
            break
        current_provider = prov_name
        fallback_level += 1

    if collected is None or last_errors:
        return NarrationOutcome(
            error=(
                f"no valid narration after {attempts} attempt(s): "
                + (last_errors[0] if last_errors else "unknown")
            ),
            attempts=attempts,
            metadata={
                "prompt_id": prompt.id,
                "prompt_version": prompt.version,
                "provider": current_provider,
                "model": primary.model,
                "words_per_minute": words_per_minute,
                "routing_version": routing_result.routing_version,
            },
        )

    # Normalize: recompute word counts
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
        provider=current_provider,
        model=primary.model,
        origin="generated",
        words_per_minute=words_per_minute,
        created_at=datetime.now(UTC),
    )

    return NarrationOutcome(
        script=script,
        attempts=attempts,
        metadata={
            "editorial_policy": "match-scene-v1",
            "prompt_id": prompt.id,
            "prompt_version": prompt.version,
            "provider": current_provider,
            "model": primary.model,
            "words_per_minute": words_per_minute,
            "segment_gap_s": segment_gap_s,
            "routing_version": routing_result.routing_version,
        },
    )
