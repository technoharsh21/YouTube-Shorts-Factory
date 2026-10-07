"""Routed evaluation service using AIRouter (Phase 13).

Wraps evaluate_batch with router integration:
- Routes TEXT_EVALUATION tasks through AIRouter
- Handles fallback chains
- Records health, telemetry, provenance
- Preserves all validation semantics from evaluation.py
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any

from ..candidates.model import Candidate
from ..candidates.requirements import ShortRequirements
from ..logging_setup import get_logger
from .registry import EVALUATE_PROMPT_PATH, load_prompt
from .router import (
    AIRouter,
    compute_request_fingerprint,
    sanitize_error,
)
from .routing import (
    AIExecutionRecord,
    AIFailureCategory,
    AITask,
)
from .schemas import AIEvaluationBatch, extract_json_object

log = get_logger("ai.routed_evaluation")

MAX_PROMPT_CHARS = 24_000


@dataclass
class RoutedEvalOutcome:
    """Result of routed evaluation with full provenance.

    Compatible with EvalOutcome from evaluation.py for fallback.
    """

    evaluations: dict[str, Any] = field(default_factory=dict)
    failures: dict[str, str] = field(default_factory=dict)
    attempts: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)
    prompt_chars_sent: int = 0
    execution_record: AIExecutionRecord | None = None

    @property
    def eval_failures(self) -> dict[str, str]:
        """Alias for failures (compatibility with callers)."""
        return self.failures


def build_batch_payload(
    candidates: list[Candidate],
    requirements: ShortRequirements,
    context_text: dict[str, str] | None = None,
) -> str:
    """Deterministic JSON payload of candidates for the prompt."""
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
    payload = {
        "requirements": requirements.model_dump(),
        "candidates": items,
    }
    return json.dumps(payload, ensure_ascii=False, indent=1)


def evaluate_batch_routed(
    candidates: list[Candidate],
    requirements: ShortRequirements,
    router: AIRouter,
    *,
    context_text: dict[str, str] | None = None,
    max_retries: int = 2,
) -> RoutedEvalOutcome:
    """Evaluate candidates using router-selected provider with fallback chains.

    This is the Phase 13 replacement for evaluate_batch that uses AIRouter.
    It preserves all validation semantics from the original evaluation.py.
    """
    prompt = load_prompt(EVALUATE_PROMPT_PATH)
    candidates_json = build_batch_payload(candidates, requirements, context_text)
    if len(candidates_json) > MAX_PROMPT_CHARS:
        candidates_json = candidates_json[:MAX_PROMPT_CHARS] + "\n…truncated"
    requirements_json = json.dumps(requirements.model_dump(), ensure_ascii=False)

    system = (
        "You evaluate candidate short-video moments and respond ONLY with "
        "a JSON object in the exact schema given.")
    base_user = prompt.render(
        requirements=requirements_json, candidates_json=candidates_json)

    wanted = {c.candidate_id for c in candidates}
    outcome = RoutedEvalOutcome()
    collected: dict[str, Any] = {}
    last_errors: list[str] = []
    execution_id = f"exec_{uuid.uuid4().hex[:12]}"

    # Route the task
    routing_result = router.route(AITask.TEXT_EVALUATION)
    primary = routing_result.selected
    fallback_chain = routing_result.fallback_chain

    # Build all providers in order (primary + fallback)
    all_providers: list[tuple[str, str, AIRouter]] = []
    all_providers.append((primary.provider, primary.model, router))

    # Track fallback level
    fallback_level = 0
    current_provider_name = primary.provider

    for fb in fallback_chain:
        all_providers.append((fb.provider, fb.model, router))
        fallback_level += 1

    # Try each provider in sequence
    provider_tried = False
    for prov_name, _prov_model, prov_router in all_providers:
        if provider_tried:
            # Move to fallback provider
            current_provider_name = prov_name
            provider_tried = False  # Reset for retry on this provider

        for attempt in range(1, max_retries + 2):
            outcome.attempts += 1
            user = base_user
            if last_errors:
                user += (
                    "\n\nYour previous response FAILED validation:\n- "
                    + "\n- ".join(last_errors[:10])
                    + "\nCorrect every issue and respond with ONLY the JSON "
                      "object covering ALL listed candidate_ids.")
            outcome.prompt_chars_sent += len(system) + len(user)

            # Get provider
            llm = prov_router._registry.llm_providers.get(prov_name)
            if llm is None:
                last_errors = [f"provider {prov_name} not available"]
                log.warning("provider not available", extra={"provider": prov_name})
                break  # Move to next provider

            try:
                raw = llm.complete(system, user)
                prov_router.record_success(prov_name)
            except Exception as exc:  # noqa: BLE001
                category = prov_router.classify_error(exc)
                prov_router.record_failure(prov_name, category)

                sanitized = sanitize_error(str(exc))
                last_errors = [f"provider error: {sanitized}"]
                log.warning("ai provider call failed", extra={
                    "context": {
                        "attempt": attempt,
                        "provider": prov_name,
                        "category": category.value,
                        "error": sanitized,
                    }})

                # Check if we should fallback
                if prov_router.should_fallback(category) and not provider_tried:
                    # First failure on primary: retry it first
                    provider_tried = True
                    if prov_router.should_retry(category, attempt):
                        continue
                    break  # Fallback to next provider
                elif prov_router.should_retry(category, attempt):
                    continue
                else:
                    break

            # Parse response
            try:
                obj = extract_json_object(raw)
                batch = AIEvaluationBatch.model_validate(obj)
                by_id = batch.by_candidate()
            except (ValueError, TypeError) as exc:
                last_errors = [f"output invalid: {exc}"]
                log.warning("parse failed", extra={"error": str(exc)[:200]})
                continue

            # Validate
            errors: list[str] = []
            for cid, ev in by_id.items():
                if cid not in wanted:
                    errors.append(f"unknown candidate_id {cid!r} in response")
                    continue
                collected[cid] = ev
            missing = wanted - set(collected)
            if missing:
                errors.append("missing evaluations for: " + ", ".join(sorted(missing)))
            last_errors = errors
            if not errors:
                break

        if set(collected) == wanted:
            break  # All candidates evaluated

    outcome.evaluations = collected
    for cid in sorted(wanted - set(collected)):
        outcome.failures[cid] = (
            f"no valid evaluation after {outcome.attempts} attempt(s): "
            + (last_errors[0] if last_errors else "unknown"))

    outcome.metadata = {
        "prompt_id": prompt.id,
        "prompt_version": prompt.version,
        "provider": current_provider_name,
        "model": primary.model,
        "attempts": outcome.attempts,
        "prompt_chars_sent": outcome.prompt_chars_sent,
        "routing_version": routing_result.routing_version,
        "fallback_chain_length": len(fallback_chain),
        "visual_understanding": "unavailable — transcript-only evaluation "
                                "(visual_interest recorded as null)",
    }

    outcome.execution_record = AIExecutionRecord(
        execution_id=execution_id,
        task=AITask.TEXT_EVALUATION,
        provider=current_provider_name,
        model=primary.model,
        attempt=outcome.attempts,
        fallback_level=min(fallback_level, len(fallback_chain)),
        started_at="",
        completed_at="",
        latency_ms=None,
        status="success" if not outcome.failures else "failed",
        failure_category=None if not outcome.failures else AIFailureCategory.UNKNOWN,
        sanitized_error=next(iter(outcome.failures.values()), None) if outcome.failures else None,
        request_fingerprint=compute_request_fingerprint(
            AITask.TEXT_EVALUATION,
            current_provider_name,
            primary.model,
            prompt.id,
            prompt.version,
        ),
        result_fingerprint="",
    )

    return outcome
