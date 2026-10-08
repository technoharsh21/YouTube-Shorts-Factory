"""Routed narration generation using AIRouter (Phase 13).

Wraps generate_narration with router integration:
- Routes NARRATION_GENERATION tasks through AIRouter
- Handles fallback chains
- Records health, telemetry, provenance
- Preserves all validation semantics from narration/generate.py
"""

from __future__ import annotations

import json
import math
import uuid
from datetime import UTC, datetime

from ..candidates.model import Candidate
from ..candidates.requirements import ShortRequirements
from ..logging_setup import get_logger
from ..narration.generate import NarrationOutcome, word_budget
from ..narration.model import NarrationScript, NarrationSegment, count_words
from ..narration.timing import estimate_duration_s
from .registry import NARRATE_PROMPT_PATH, load_prompt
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


def _build_payload(
    candidate: Candidate,
    requirements: ShortRequirements,
    words_per_minute: float,
    max_words_per_minute: float,
) -> str:
    """Build the candidate JSON for the narration prompt."""
    budget = math.ceil(candidate.duration_s * max_words_per_minute / 60.0)
    payload = {
        "candidate": {
            "candidate_id": candidate.candidate_id,
            "duration_s": round(candidate.duration_s, 3),
            "language": requirements.language,
            "tone": requirements.tone or "neutral",
            "max_words": budget,
            "transcript": candidate.text,
        },
        "requirements": {
            "tone": requirements.tone or "",
            "language": requirements.language,
            "subject": requirements.subject or "",
            "topic": requirements.topic or "",
            "custom_instruction": requirements.custom_instruction or "",
        },
    }
    return json.dumps(payload, ensure_ascii=False, indent=1)


def generate_narration_routed(
    candidate: Candidate,
    requirements: ShortRequirements,
    router: AIRouter,
    *,
    words_per_minute: float = 150.0,
    max_words_per_minute: float = 190.0,
    segment_gap_s: float = 0.3,
    max_retries: int = 2,
) -> NarrationOutcome:
    """Generate narration using router-selected provider with fallback chains.

    This is the Phase 13 replacement for narration.generate.generate_narration
    that uses AIRouter. It preserves all validation semantics.
    """
    prompt = load_prompt(NARRATE_PROMPT_PATH)  # v2 — stronger hooks and story structure
    payload_json = _build_payload(candidate, requirements, words_per_minute, max_words_per_minute)
    budget = word_budget(candidate, max_words_per_minute)
    if len(payload_json) > MAX_PROMPT_CHARS:
        payload_json = payload_json[:MAX_PROMPT_CHARS] + "\n…truncated"

    system = (
        "You write original voiceover narration for a short-video moment. "
        "Respond ONLY with a JSON object in the exact schema given. "
        "Do not output timestamps. Do not output any field not in the schema.")
    base_user = prompt.render(
        requirements=requirements.model_dump_json(), candidate_json=payload_json)

    last_errors: list[str] = []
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
            user = base_user
            if last_errors:
                user += (
                    "\n\nYour previous response FAILED validation:\n- "
                    + "\n- ".join(last_errors[:10])
                    + "\nFix every issue and respond with ONLY the JSON object.")

            # Get provider
            llm = router._registry.llm_providers.get(prov_name)
            if llm is None:
                last_errors = [f"provider {prov_name} not available"]
                break

            try:
                raw = llm.complete(system, user)
                router.record_success(prov_name)
            except Exception as exc:  # noqa: BLE001
                category = router.classify_error(exc)
                router.record_failure(prov_name, category)
                sanitized = sanitize_error(str(exc))
                last_errors = [f"provider error: {sanitized}"]
                log.warning("narration provider call failed", extra={
                    "context": {"attempt": attempt, "error": sanitized}})
                if router.should_retry(category, attempt):
                    continue
                break

            # Parse
            try:
                obj = extract_json_object(raw)
                collected = NarrationResponse.model_validate(obj)
            except (ValueError, TypeError) as exc:
                last_errors = [f"output invalid: {exc}"]
                continue

            # Validate
            errors: list[str] = []
            if collected.candidate_id != candidate.candidate_id:
                errors.append(
                    f"candidate_id mismatch: expected {candidate.candidate_id!r}, "
                    f"got {collected.candidate_id!r}")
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
                    "keeping only the strongest lines")
            last_errors = errors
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
                + (last_errors[0] if last_errors else "unknown")),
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
    for raw_seg in collected.segments:
        words = count_words(raw_seg.text)
        norm_segments.append(
            NarrationSegment(
                segment_id=raw_seg.segment_id,
                text=raw_seg.text,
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
            sum(s.word_count for s in norm_segments), words_per_minute),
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
            "prompt_id": prompt.id,
            "prompt_version": prompt.version,
            "provider": current_provider,
            "model": primary.model,
            "words_per_minute": words_per_minute,
            "segment_gap_s": segment_gap_s,
            "routing_version": routing_result.routing_version,
        },
    )
