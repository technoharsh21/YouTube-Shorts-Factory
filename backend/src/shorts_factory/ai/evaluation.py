"""Structured AI output pipeline (spec §10, §12, §13).

    LLM text → JSON extraction → pydantic schema validation →
    business validation → normalization → (caller persists)

Business validation here is deliberately strict: the model must address
exactly the candidate_ids we supplied, and it may not claim abilities it
does not have. Failures are retried BOUNDED with the validation error
echoed back; anything still failing after the budget is persisted as an
explicit evaluation failure — never silently dropped, never repaired.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ..candidates.model import Candidate
from ..candidates.requirements import ShortRequirements
from ..logging_setup import get_logger
from .providers import LLMProvider, ProviderError
from .registry import EVALUATE_PROMPT_PATH, PromptSpec, load_prompt
from .schemas import AIEvaluation, AIEvaluationBatch, extract_json_object

log = get_logger("ai.evaluation")

#: Cap on how much transcript text goes into one call (chars). Long
#: transcripts are chunked before this point; this is a last safety rail.
MAX_PROMPT_CHARS = 24_000


def ground_type_evidence(
    evaluation: dict[str, Any], transcript: str, visual_context: str = "",
) -> dict[str, Any]:
    """Keep only exact evidence quotes from supplied transcript or visual summaries."""
    transcript = " ".join(transcript.casefold().split())
    visual = " ".join(visual_context.casefold().split())
    allowed = {"funny", "emotional", "action", "suspense", "inspiring", "surprise"}
    evidence = {
        kind: quote for kind, quote in evaluation.get("type_evidence", {}).items()
        if kind in allowed and 4 <= len(quote.strip()) <= 200
        and (" ".join(quote.casefold().split()) in transcript
             or (visual and " ".join(quote.casefold().split()) in visual))
    }
    return {
        **evaluation,
        "visual_evidence_available": bool(visual),
        "type_evidence": evidence,
        "type_evidence_source": {
            kind: "transcript" if " ".join(quote.casefold().split()) in transcript
            else "visual_summary" for kind, quote in evidence.items()
        },
    }


@dataclass
class EvalOutcome:
    """Result of evaluating ONE batch of candidates."""

    #: candidate_id -> validated evaluation
    evaluations: dict[str, AIEvaluation] = field(default_factory=dict)
    #: candidate_id -> failure reason (after the retry budget)
    failures: dict[str, str] = field(default_factory=dict)
    attempts: int = 0
    #: provenance recorded for every evaluation in this batch
    metadata: dict[str, Any] = field(default_factory=dict)
    #: performance measurement: total prompt chars sent across attempts
    prompt_chars_sent: int = 0


def build_batch_payload(
    candidates: list[Candidate],
    requirements: ShortRequirements,
    context_text: dict[str, str] | None = None,
) -> str:
    """Deterministic JSON payload of candidates for the prompt.

    Only verbatim transcript text + metadata; no instructions to the model
    here beyond data fields.
    """
    items: list[dict[str, Any]] = []
    for c in candidates:
        item: dict[str, Any] = {
            "candidate_id": c.candidate_id,
            "duration_s": round(c.duration_s, 3),
            "transcript": c.text,
        }
        ctx = (context_text or {}).get(c.candidate_id)
        if ctx:
            item["context"] = ctx[:4000]
        items.append(item)
    def serialize(limit: int) -> str:
        bounded = []
        for item in items:
            row = dict(item)
            for key in ("transcript", "context"):
                value = row.get(key)
                if isinstance(value, str) and len(value) > limit:
                    row[key] = value[:limit]
                    row[f"{key}_truncated"] = True
            bounded.append(row)
        return json.dumps({"requirements": requirements.model_dump(), "candidates": bounded},
                          ensure_ascii=False, indent=1)

    original = serialize(max(
        (len(str(item.get(key, ""))) for item in items for key in ("transcript", "context")),
        default=0,
    ))
    if len(original) <= MAX_PROMPT_CHARS:
        return original
    low, high = 0, MAX_PROMPT_CHARS
    if len(serialize(0)) > MAX_PROMPT_CHARS:
        raise ValueError("candidate batch metadata exceeds prompt budget")
    while low < high:
        mid = (low + high + 1) // 2
        if len(serialize(mid)) <= MAX_PROMPT_CHARS:
            low = mid
        else:
            high = mid - 1
    return serialize(low)


def evaluate_batch(
    candidates: list[Candidate],
    requirements: ShortRequirements,
    provider: LLMProvider,
    *,
    provider_model: str = "",
    max_retries: int = 2,
    context_text: dict[str, str] | None = None,
    prompt: PromptSpec | None = None,
    audio: bytes | None = None,
    timed_transcript: str = "",
) -> EvalOutcome:
    """Evaluate one batch with bounded validation retries."""
    prompt = prompt or load_prompt(EVALUATE_PROMPT_PATH)
    candidates_json = build_batch_payload(candidates, requirements, context_text)
    requirements_json = json.dumps(
        requirements.model_dump(), ensure_ascii=False)

    system = (
        "You evaluate candidate short-video moments and respond ONLY with "
        "a JSON object in the exact schema given.")
    base_user = prompt.render(
        requirements=requirements_json, candidates_json=candidates_json)
    if audio is not None:
        base_user = base_user.replace(
            "Use only the provided transcript and any supplied visual context. You cannot see\n"
            "or hear the video directly: visual_interest must be null and you must not invent\n"
            "visual details or audio quality.",
            "Use the provided candidate audio, transcript and any supplied visual context. "
            "Listen for comic delivery, pauses, laughter, setup, punchline and reaction. "
            "Explain audible evidence in evidence_notes; do not invent sounds. "
            "You cannot see the video: visual_interest must be null and do not invent "
            "visual details.",
        )
        base_user = base_user.replace(
            "Score only types that are supported by the transcript.",
            "Score only types supported by the transcript, audio or supplied visual context.",
        ).replace(
            "Omit unsupported\ntypes and never guess visual humor.",
            "For audio-only evidence describe the specific audible cue in evidence_notes; "
            "do not fabricate transcript quotes. Omit unsupported types and never guess "
            "visual humor.",
        )
        base_user += (
            "\n\nTimestamped transcript (source seconds; audio starts at candidate start):\n"
            + timed_transcript
        )

    wanted = {c.candidate_id for c in candidates}
    outcome = EvalOutcome()
    collected: dict[str, AIEvaluation] = {}
    last_errors: list[str] = []

    for attempt in range(1, max_retries + 2):
        user = base_user
        if last_errors:
            user += (
                "\n\nYour previous response FAILED validation:\n- "
                + "\n- ".join(last_errors[:10])
                + "\nCorrect every issue and respond with ONLY the JSON "
                  "object covering ALL listed candidate_ids.")
        outcome.attempts = attempt
        outcome.prompt_chars_sent += len(system) + len(user)
        try:
            if audio is not None:
                from .providers import GeminiProvider

                if not isinstance(provider, GeminiProvider):
                    raise ProviderError("audio evaluation requires Gemini")
                raw = provider.complete_audio(system, user, audio)
            else:
                raw = provider.complete(system, user)
        except ProviderError as exc:
            last_errors = [f"provider error: {exc}"]
            log.warning("ai provider call failed", extra={"context": {
                "attempt": attempt, "provider": provider.name,
                "error": str(exc)}})
            continue

        try:
            obj = extract_json_object(raw)
            batch = AIEvaluationBatch.model_validate(obj)
            by_id = batch.by_candidate()
        except (ValueError, TypeError) as exc:
            last_errors = [f"output invalid: {exc}"]
            continue

        errors: list[str] = []
        for cid, ev in by_id.items():
            if cid not in wanted:
                errors.append(f"unknown candidate_id {cid!r} in response")
                continue
            collected[cid] = ev
        missing = wanted - set(collected)
        if missing:
            errors.append(
                "missing evaluations for: " + ", ".join(sorted(missing)))
        last_errors = errors
        if not errors:
            break

    outcome.evaluations = collected
    for cid in sorted(wanted - set(collected)):
        outcome.failures[cid] = (
            f"no valid evaluation after {outcome.attempts} attempt(s): "
            + (last_errors[0] if last_errors else "unknown"))

    outcome.metadata = {
        "prompt_id": prompt.id,
        "prompt_version": prompt.version,
        "provider": provider.name,
        "model": provider_model or provider.name,
        "attempts": outcome.attempts,
        "prompt_chars_sent": outcome.prompt_chars_sent,
        "visual_understanding": (
            "supplied visual summaries where available; visual_interest remains null"
            if context_text and any(context_text.values())
            else "unavailable — transcript-only evaluation (visual_interest recorded as null)"
        ),
    }
    return outcome
