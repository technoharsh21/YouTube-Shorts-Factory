"""AI Director generation with quality gates and source-bound validation.

The Director produces a DirectorPlan from:
- Candidate (with transcript and signals)
- Scene boundaries
- ShortRequirements
- Visual evidence (existing deterministic signals only — no VLM)

Quality gates enforce:
- Hook is present and non-generic
- Payoff is present
- Shot timestamps are strictly within the candidate window
- Shot timestamps don't overlap excessively
- Narration budget is feasible
- 9:16 composition strategy is valid

If the AI produces invalid timestamps, deterministic repair is attempted
against scene/transcript boundaries before retrying.
"""

from __future__ import annotations

import contextlib
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from ..ai.registry import DIRECTOR_PROMPT_PATH, load_prompt
from ..ai.router import AIRouter, sanitize_error
from ..ai.routing import AITask
from ..ai.schemas import extract_json_object
from ..candidates.model import Candidate
from ..candidates.requirements import ShortRequirements
from ..logging_setup import get_logger
from ..media.scenes import ScenesDocument
from .model import (
    DIRECTOR_SCHEMA_VERSION,
    CaptionPlanItem,
    CropStrategy,
    DirectorPlan,
    ShotPlan,
    ShotPurpose,
    validate_plan_timestamps,
)

log = get_logger("director.generate")

#: Upper bound on transcript text sent to the director model (chars).
MAX_CONTEXT_CHARS = 20_000

#: Upper bound on scene-boundary text sent to the director model (chars).
MAX_SCENES_CHARS = 6_000

#: Max shots in a plan (supports both short moments and 60-120s full episode recaps).
MAX_SHOTS = 25

#: Min shots in a plan.
MIN_SHOTS = 3

#: Finished Short must be this close to the candidate window (seconds). The
#: narration and caption timing are both generated against the candidate
#: window, so a plan that changes the total length desyncs picture from
#: voice — the render validator allows 0.75s on the probed file to absorb
#: frame-quantization and boundary-snapping drift on top of this plan bound.
MAX_TOTAL_ERROR_S = 0.35

#: Largest share of the window shots may absorb to close a length gap.
MAX_ABSORB_RATIO = 0.50

#: Shortest shot the repair step will accept (seconds).
MIN_SHOT_DURATION_S = 1.5

#: Min hook length (words).
MIN_HOOK_WORDS = 3

#: Max hook length (words).
MAX_HOOK_WORDS = 30

#: Max payoff length (words).
MAX_PAYOFF_WORDS = 30

#: Max ending length (words).
MAX_ENDING_WORDS = 20

#: Openings that describe the clip instead of creating curiosity (§ hook gate).
_GENERIC_HOOK_PATTERNS = re.compile(
    r"""^(?:
        here\ (?:is|we|you)
      | in\ this\ (?:scene|clip|video|moment|short)
      | this\ (?:is|scene|clip|video|moment)\ (?:is|shows|features|has|of)
      | a\ (?:clip|scene|video|moment)\ (?:from|of|is|in)
      | let\ me\ show
      | what\ we(?:'|’)?re\ (?:watching|seeing)
    )""",
    re.IGNORECASE | re.VERBOSE,
)


@dataclass
class DirectorOutcome:
    """Result of one Director generation attempt."""

    plan: DirectorPlan | None = None
    error: str | None = None
    attempts: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)


# ────────────────────────────────────────────────────────────────────────────
# Payload building
# ────────────────────────────────────────────────────────────────────────────


def _build_transcript_payload(candidate: Candidate) -> dict[str, Any]:
    """Extract timing info from the candidate's transcript text."""
    # The candidate.text is a plain transcript excerpt. We pass timing as
    # available from the candidate itself. Real word timestamps would come
    # from the full transcript document — for the director we use candidate
    # boundaries as the authoritative window.
    return {
        "candidate_id": candidate.candidate_id,
        "start_s": round(candidate.start_s, 3),
        "end_s": round(candidate.end_s, 3),
        "duration_s": round(candidate.duration_s, 3),
        "text": candidate.text,
        "signals": (
            {
                "visual_interest": candidate.signals.visual_interest,
                "subject_presence": candidate.signals.subject_presence,
                "face_presence": candidate.signals.face_presence,
                "motion_score": candidate.signals.motion_score,
                "subject_count_max": candidate.signals.subject_count_max,
            }
            if candidate.signals else {}
        ),
    }


def _build_scenes_payload(scenes: ScenesDocument | None) -> list[dict[str, Any]]:
    """Serialize scene boundaries for the director prompt."""
    if scenes is None:
        return []
    return [
        {
            "scene_id": s.id,
            "start": round(s.start, 3),
            "end": round(s.end, 3),
            "duration": round(s.duration, 3),
        }
        for s in scenes.scenes
        if s.start >= 0  # only scenes within source
    ]


def _build_context(candidate: Candidate) -> dict[str, Any]:
    """Build the source-context dict for the director prompt."""
    source_info = candidate.generation_config.get("source_info", {})
    return {
        "source_aspect_ratio": source_info.get("aspect_ratio", "16:9"),
        "source_duration_s": source_info.get("duration_s", 0),
    }


def _build_payload_parts(
    candidate: Candidate,
    scenes: ScenesDocument | None,
) -> tuple[str, str, str]:
    """Build the bounded data blocks injected into the director prompt.

    Input is deliberately bounded (§31): only the candidate window, its
    transcript and signals, plus scene boundaries — never the whole movie.
    """
    candidate_json = json.dumps(
        _build_transcript_payload(candidate), ensure_ascii=False, indent=1
    )
    scenes_json = json.dumps(_build_scenes_payload(scenes), ensure_ascii=False, indent=1)
    context_json = json.dumps(_build_context(candidate), ensure_ascii=False, indent=1)
    if len(candidate_json) > MAX_CONTEXT_CHARS:
        candidate_json = candidate_json[:MAX_CONTEXT_CHARS] + "\n…truncated"
    if len(scenes_json) > MAX_SCENES_CHARS:
        scenes_json = scenes_json[:MAX_SCENES_CHARS] + "\n…truncated"
    return candidate_json, scenes_json, context_json


# ────────────────────────────────────────────────────────────────────────────
# Quality gates
# ────────────────────────────────────────────────────────────────────────────


def _count_words(text: str) -> int:
    return len(re.findall(r"\S+", text))


def _quality_gate_hook(hook: str) -> list[str]:
    """Validate the hook meets editorial standards."""
    errors: list[str] = []
    words = _count_words(hook)
    if words < MIN_HOOK_WORDS:
        errors.append(f"hook too short: {words} words, minimum {MIN_HOOK_WORDS}")
    if words > MAX_HOOK_WORDS:
        errors.append(f"hook too long: {words} words, maximum {MAX_HOOK_WORDS}")
    if _GENERIC_HOOK_PATTERNS.match(hook):
        errors.append(
            f"hook is generic/describer: {hook[:60]!r} — "
            "rewrite to create curiosity, not describe"
        )
    return errors


def _quality_gate_payoff(payoff: str) -> list[str]:
    """Validate the payoff exists and is substantive."""
    errors: list[str] = []
    words = _count_words(payoff)
    if words < 3:
        errors.append(f"payoff too short: {words} words")
    if words > MAX_PAYOFF_WORDS:
        errors.append(f"payoff too long: {words} words, maximum {MAX_PAYOFF_WORDS}")
    return errors


def _quality_gate_ending(ending: str) -> list[str]:
    """Validate the ending exists and is substantive."""
    errors: list[str] = []
    words = _count_words(ending)
    if words < 2:
        errors.append(f"ending too short: {words} words")
    if words > MAX_ENDING_WORDS:
        errors.append(f"ending too long: {words} words, maximum {MAX_ENDING_WORDS}")
    return errors


def _quality_gate_shots(
    shots: list[dict[str, Any]],
    candidate_start: float,
    candidate_end: float,
) -> list[str]:
    """Validate shot timestamps against source boundaries."""
    errors: list[str] = []
    if len(shots) < MIN_SHOTS:
        errors.append(f"too few shots: {len(shots)}, minimum {MIN_SHOTS}")
    if len(shots) > MAX_SHOTS:
        errors.append(f"too many shots: {len(shots)}, maximum {MAX_SHOTS}")

    for i, shot in enumerate(shots):
        shot_id = shot.get("shot_id", f"s{i+1}")
        ss = shot.get("source_start_s")
        se = shot.get("source_end_s")
        if ss is None or se is None:
            errors.append(f"shot {shot_id}: missing source_start_s or source_end_s")
            continue
        try:
            ss = float(ss)
            se = float(se)
        except (TypeError, ValueError):
            errors.append(f"shot {shot_id}: non-numeric timestamps")
            continue
        if ss < candidate_start - 1e-4:
            errors.append(
                f"shot {shot_id}: source_start_s {ss:.3f} < "
                f"candidate_start_s {candidate_start:.3f}"
            )
        if se > candidate_end + 1e-4:
            errors.append(
                f"shot {shot_id}: source_end_s {se:.3f} > "
                f"candidate_end_s {candidate_end:.3f}"
            )
        if se <= ss:
            errors.append(
                f"shot {shot_id}: non-positive duration "
                f"({ss:.3f}–{se:.3f})"
            )

    # Chronological, non-overlapping: re-showing the same seconds confuses
    # the beat structure the narration is built on.
    prev_id = ""
    prev_end = 0.0
    for shot in shots:
        raw_start = shot.get("source_start_s")
        raw_end = shot.get("source_end_s")
        if raw_start is None or raw_end is None:
            continue
        try:
            ss = float(raw_start)
            se = float(raw_end)
        except (TypeError, ValueError):
            continue
        shot_id = str(shot.get("shot_id", ""))
        if ss < prev_end - 0.05:
            errors.append(
                f"shots {prev_id} and {shot_id} overlap "
                f"({prev_end:.3f} > {ss:.3f}) — each moment plays once"
            )
        prev_id, prev_end = shot_id or prev_id, max(prev_end, se)
    return errors


def _quality_gate_duration(
    planned_s: float,
    candidate_s: float,
) -> list[str]:
    """The shot list must total the candidate window (voice-over length)."""
    diff = abs(planned_s - candidate_s)
    if diff > MAX_TOTAL_ERROR_S:
        return [
            f"shots total {planned_s:.2f}s but the narration is "
            f"{candidate_s:.2f}s long: the shots MUST cover the whole "
            f"candidate window (within {MAX_TOTAL_ERROR_S}s). Re-allocate "
            "screen time between your shots — do not shorten the Short."
        ]
    return []


def _quality_gate(
    raw: dict[str, Any],
    candidate_start: float,
    candidate_end: float,
    candidate_duration: float,
) -> list[str]:
    """Run all quality gates. Returns list of error messages."""
    errors: list[str] = []
    errors += _quality_gate_hook(raw.get("hook", ""))
    errors += _quality_gate_payoff(raw.get("payoff", ""))
    errors += _quality_gate_ending(raw.get("ending", ""))
    errors += _quality_gate_shots(
        raw.get("shots", []),
        candidate_start,
        candidate_end,
    )
    errors += _quality_gate_duration(
        raw.get("planned_duration_s", 0),
        candidate_duration,
    )
    return errors


# ────────────────────────────────────────────────────────────────────────────
# Deterministic repair
# ────────────────────────────────────────────────────────────────────────────


def _repair_shot_timestamps(
    raw_shots: list[dict[str, Any]],
    candidate_start: float,
    candidate_end: float,
    scenes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Attempt deterministic repair of invalid timestamps.

    For shots outside bounds, snap to nearest candidate boundary.
    For shots with negative duration, use scene boundaries.
    For missing timestamps, derive from nearest scene.
    """
    repaired: list[dict[str, Any]] = []

    # Build sorted scene list
    sorted_scenes = sorted(scenes, key=lambda s: s["start"])

    for i, shot in enumerate(raw_shots):
        shot = dict(shot)
        shot_id = str(shot.get("shot_id", f"s{i + 1}"))

        ss = float(shot.get("source_start_s", candidate_start + i * 2.0))
        se = float(shot.get("source_end_s", ss + 4.0))

        # Clamp to the candidate window — never render outside real material.
        clamped = False
        if ss < candidate_start:
            ss = candidate_start
            clamped = True
        if se > candidate_end:
            se = candidate_end
            clamped = True
        if clamped:
            log.info(
                "director shot timestamps clamped to candidate window",
                extra={"context": {"shot_id": shot_id, "start_s": ss, "end_s": se}},
            )

        # Ensure positive duration
        if se <= ss:
            if sorted_scenes:
                # Find nearest scene
                mid = (ss + se) / 2.0
                for sc in sorted_scenes:
                    if sc["start"] <= mid <= sc["end"]:
                        ss = sc["start"]
                        se = sc["end"]
                        break
                else:
                    se = min(ss + 4.0, candidate_end)
            else:
                se = min(ss + 4.0, candidate_end)

        # Ensure minimum shot duration
        min_dur = 1.5
        if se - ss < min_dur:
            se = min(ss + min_dur, candidate_end)

        shot["source_start_s"] = round(ss, 3)
        shot["source_end_s"] = round(se, 3)
        repaired.append(shot)

    return repaired


def _normalize_shot_totals(
    raw_shots: list[dict[str, Any]],
    candidate_start: float,
    candidate_end: float,
    candidate_duration: float | None = None,
) -> list[dict[str, Any]]:
    """Make the shot list total the candidate target duration, using real footage only.

    Narration and captions are both generated against the candidate window/duration,
    so the picture has to be exactly that long. A modest length gap is
    absorbed across the shots — extended forward into the real frames that
    follow them, or backward if they sit at the end of the window. A
    larger gap is left untouched so the quality gate rejects the plan loudly
    instead of quietly distorting the edit.
    """
    if not raw_shots:
        return raw_shots
    target = (
        candidate_duration
        if candidate_duration is not None
        else (candidate_end - candidate_start)
    )
    durations = [
        float(s["source_end_s"]) - float(s["source_start_s"]) for s in raw_shots
    ]
    total = sum(durations)
    if total <= 0:
        return raw_shots
    gap = round(target - total, 3)
    if abs(gap) <= MAX_TOTAL_ERROR_S or abs(gap) > target * MAX_ABSORB_RATIO:
        return raw_shots

    out = [dict(s) for s in raw_shots]
    sorted_indices = sorted(range(len(durations)), key=lambda i: durations[i], reverse=True)
    remaining_gap = gap

    for idx in sorted_indices:
        if abs(remaining_gap) <= MAX_TOTAL_ERROR_S:
            break
        shot = out[idx]
        ss = float(shot["source_start_s"])
        se = float(shot["source_end_s"])
        cur_dur = se - ss

        if remaining_gap > 0:
            room_after = max(0.0, candidate_end - se)
            extend_after = min(remaining_gap, room_after)
            se = round(se + extend_after, 3)
            absorbed = extend_after
            left = round(remaining_gap - extend_after, 3)
            if left > 0:
                room_before = max(0.0, ss - candidate_start)
                extend_before = min(left, room_before)
                ss = round(ss - extend_before, 3)
                absorbed += extend_before
            remaining_gap = round(remaining_gap - absorbed, 3)
        else:
            # Too long: shrink shot but keep at least MIN_SHOT_DURATION_S
            max_shrink = max(0.0, cur_dur - MIN_SHOT_DURATION_S)
            shrink = min(abs(remaining_gap), max_shrink)
            ss = round(ss + shrink, 3)
            remaining_gap = round(remaining_gap + shrink, 3)

        shot["source_start_s"] = ss
        shot["source_end_s"] = se

    log.info(
        "director shot lengths normalized to the candidate window",
        extra={"context": {"initial_gap_s": gap, "remaining_gap_s": remaining_gap}},
    )
    return out



# ────────────────────────────────────────────────────────────────────────────
# Response parsing
# ────────────────────────────────────────────────────────────────────────────


def _parse_director_response(
    raw: str,
    plan_id: str,
    candidate: Candidate,
    scenes: list[dict[str, Any]],
) -> tuple[DirectorPlan | None, list[str]]:
    """Parse and validate a raw model response into a DirectorPlan.

    Returns (plan, errors). plan is None if validation fails.
    """
    try:
        obj = extract_json_object(raw)
    except (ValueError, TypeError) as exc:
        return None, [f"output invalid JSON: {exc}"]

    # Basic field presence
    for field_name in ("hook", "story_arc", "payoff", "ending", "shots"):
        if field_name not in obj:
            return None, [f"missing required field: {field_name}"]

    shots_raw = obj.get("shots", [])
    if not isinstance(shots_raw, list):
        return None, ["shots must be a list"]

    # Deterministic repair against the candidate window + scene boundaries,
    # then normalize the total length to the narration length. Both steps move
    # boundaries only inside REAL material; anything still invalid after this
    # is rejected (never rendered).
    repaired_shots = _repair_shot_timestamps(
        shots_raw,
        candidate.start_s,
        candidate.end_s,
        scenes,
    )
    repaired_shots = _normalize_shot_totals(
        repaired_shots, candidate.start_s, candidate.end_s, candidate.duration_s
    )

    # Build ShotPlan objects
    shot_plans: list[ShotPlan] = []
    for i, s in enumerate(repaired_shots):
        try:
            raw_trans = str(s.get("transition_out", "")).strip().lower()
            trans: Literal["", "fade", "dissolve"] = (
                "fade"
                if raw_trans == "fade"
                else "dissolve"
                if raw_trans == "dissolve"
                else ""
            )
            shot = ShotPlan(
                shot_id=s.get("shot_id", f"s{i+1}"),
                source_start_s=float(s.get("source_start_s", 0)),
                source_end_s=float(s.get("source_end_s", 0)),
                purpose=ShotPurpose(s.get("purpose", "action")),
                narration_segment_id=s.get("narration_segment_id", ""),
                emphasis=s.get("emphasis", "none"),
                transition_out=trans,
                crop_strategy=CropStrategy(s.get("crop_strategy", "centered")),
                punch_in_scale=float(s.get("punch_in_scale", 1.0)),
                rationale=s.get("rationale", ""),
            )
            shot_plans.append(shot)
        except (ValueError, TypeError) as exc:
            return None, [f"shot {s.get('shot_id', i)} parse error: {exc}"]

    # Build CaptionPlanItem objects
    caption_items: list[CaptionPlanItem] = []
    for c in obj.get("caption_plan", []):
        with contextlib.suppress(ValueError, TypeError):
            # Invalid caption guidance is cosmetic — drop it, keep the plan.
            caption_items.append(
                CaptionPlanItem(
                    segment_id=c.get("segment_id", ""),
                    display_grouping=c.get("display_grouping", ""),
                    position=c.get("position", "lower-middle"),
                    emphasis=c.get("emphasis", "none"),
                )
            )

    planned_duration = float(obj.get("planned_duration_s", sum(s.duration_s for s in shot_plans)))

    try:
        plan = DirectorPlan(
            schema_version=DIRECTOR_SCHEMA_VERSION,
            plan_id=plan_id,
            candidate_id=candidate.candidate_id,
            project_id=candidate.project_id,
            source_id=candidate.source_id,
            candidate_start_s=round(candidate.start_s, 3),
            candidate_end_s=round(candidate.end_s, 3),
            hook=obj.get("hook", ""),
            story_arc=obj.get("story_arc", ""),
            payoff=obj.get("payoff", ""),
            ending=obj.get("ending", ""),
            shots=shot_plans,
            caption_plan=caption_items,
            narration_aligned=bool(obj.get("narration_aligned", False)),
            default_crop=CropStrategy(obj.get("default_crop", "centered")),
            planned_duration_s=round(planned_duration, 3),
        )
    except (ValueError, TypeError) as exc:
        return None, [f"DirectorPlan validation failed: {exc}"]

    # Final source-bound timestamp check
    ts_errors = validate_plan_timestamps(
        plan, candidate.start_s, candidate.end_s
    )
    if ts_errors:
        return None, [f"timestamp validation failed: {e}" for e in ts_errors]

    return plan, []


# ────────────────────────────────────────────────────────────────────────────
# Main generation function
# ────────────────────────────────────────────────────────────────────────────


def generate_director_plan(
    candidate: Candidate,
    requirements: ShortRequirements,
    router: AIRouter,
    *,
    scenes: ScenesDocument | None = None,
    max_retries: int = 2,
) -> DirectorOutcome:
    """Generate and validate a DirectorPlan for a candidate.

    Uses AIRouter for provider selection and fallback. Quality gates enforce
    hook strength, payoff existence, source-bounded timestamps, and shot count.
    Deterministic repair is attempted for minor timestamp violations before retry.

    Returns a DirectorOutcome with plan or error. The plan is frozen and validated.
    """
    prompt = load_prompt(DIRECTOR_PROMPT_PATH)
    candidate_json, scenes_json, context_json = _build_payload_parts(candidate, scenes)

    system = (
        "You are a short-form video editor producing a DirectorPlan. "
        "Respond ONLY with a JSON object in the exact schema given. "
        "Do not output prose, markdown, or code fences. "
        "CRITICAL: All timestamps must be real source timestamps within the "
        "candidate window."
    )
    reqs_json = (
        requirements.model_dump_json()
        if hasattr(requirements, "model_dump_json")
        else json.dumps(requirements)
    )
    base_user = prompt.render(
        requirements=reqs_json,
        candidate_json=candidate_json,
        scenes_json=scenes_json,
        context_json=context_json,
    )

    plan_id = f"dir_{uuid.uuid4().hex[:12]}"
    scenes_list = _build_scenes_payload(scenes)

    last_errors: list[str] = []
    collected: DirectorPlan | None = None
    attempts = 0
    current_provider = ""
    current_model = ""

    # Route the task
    routing_result = router.route(AITask.DIRECTOR_PLAN)
    primary = routing_result.selected
    fallback_chain = routing_result.fallback_chain

    # Build all providers in order
    all_providers: list[tuple[str, str]] = []
    all_providers.append((primary.provider, primary.model))
    for fb in fallback_chain:
        all_providers.append((fb.provider, fb.model))

    for prov_name, prov_model in all_providers:
        for attempt in range(1, max_retries + 2):
            attempts += 1
            user = base_user
            if last_errors:
                user += (
                    "\n\nYour previous response FAILED quality gates:\n- "
                    + "\n- ".join(last_errors[:10])
                    + "\nFix every issue and respond with ONLY the JSON object."
                )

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
                log.warning(
                    "director provider call failed",
                    extra={"context": {"attempt": attempts, "error": sanitized}},
                )
                if router.should_retry(category, attempt):
                    continue
                break

            # Parse
            plan, parse_errors = _parse_director_response(
                raw, plan_id, candidate, scenes_list
            )
            if parse_errors:
                last_errors = parse_errors
                continue

            # Quality gates
            assert plan is not None
            q_errors = _quality_gate(
                {
                    "hook": plan.hook,
                    "payoff": plan.payoff,
                    "ending": plan.ending,
                    "shots": [
                        {
                            "shot_id": s.shot_id,
                            "source_start_s": s.source_start_s,
                            "source_end_s": s.source_end_s,
                        }
                        for s in plan.shots
                    ],
                    "planned_duration_s": plan.planned_duration_s,
                },
                candidate.start_s,
                candidate.end_s,
                candidate.duration_s,
            )
            last_errors = q_errors
            if not q_errors:
                collected = plan
                current_provider = prov_name
                current_model = prov_model
                break

        if collected is not None:
            break

    if collected is None:
        return DirectorOutcome(
            error=(
                f"no valid DirectorPlan after {attempts} attempt(s): "
                + (last_errors[0] if last_errors else "unknown")
            ),
            attempts=attempts,
            metadata={
                "prompt_id": prompt.id,
                "prompt_version": prompt.version,
                "provider": current_provider or primary.provider,
                "model": current_model or primary.model,
                "routing_version": routing_result.routing_version,
            },
        )

    # Finalize with provenance
    final_plan = DirectorPlan(
        schema_version=collected.schema_version,
        plan_id=collected.plan_id,
        candidate_id=collected.candidate_id,
        project_id=collected.project_id,
        source_id=collected.source_id,
        candidate_start_s=collected.candidate_start_s,
        candidate_end_s=collected.candidate_end_s,
        hook=collected.hook,
        story_arc=collected.story_arc,
        payoff=collected.payoff,
        ending=collected.ending,
        shots=collected.shots,
        caption_plan=collected.caption_plan,
        narration_aligned=collected.narration_aligned,
        default_crop=collected.default_crop,
        planned_duration_s=collected.planned_duration_s,
        prompt_id=prompt.id,
        prompt_version=prompt.version,
        provider=current_provider or primary.provider,
        model=current_model or primary.model,
        execution_id=f"exec_{uuid.uuid4().hex[:12]}",
        created_at=datetime.now(UTC),
    )

    return DirectorOutcome(
        plan=final_plan,
        attempts=attempts,
        metadata={
            "prompt_id": prompt.id,
            "prompt_version": prompt.version,
            "provider": final_plan.provider,
            "model": final_plan.model,
            "execution_id": final_plan.execution_id,
            "routing_version": routing_result.routing_version,
            "fingerprint": final_plan.fingerprint(),
        },
    )


# ────────────────────────────────────────────────────────────────────────────
# Fallback when AI Director is disabled
# ────────────────────────────────────────────────────────────────────────────


def make_default_plan(candidate: Candidate) -> DirectorPlan:
    """Produce a minimal DirectorPlan when AI Director is disabled.

    Uses the full candidate window as one centered shot for standard moments,
    or a multi-shot montage across the whole timeline for recap macro-candidates.
    """
    plan_id = f"dir_{uuid.uuid4().hex[:12]}"
    total_window = max(1.0, candidate.end_s - candidate.start_s)
    target_dur = round(candidate.duration_s, 3)

    if total_window > target_dur + 0.5:
        num_shots = min(8, max(4, int(target_dur / 12.0)))
        shot_len = target_dur / num_shots
        # Safe boundary margins: keep shots inside real video stream bounds
        safe_start = candidate.start_s + min(1.0, total_window * 0.01)
        safe_end = max(safe_start + target_dur, candidate.end_s - min(3.0, total_window * 0.02))
        safe_span = max(shot_len, safe_end - safe_start)
        step = (safe_span - shot_len) / max(1, num_shots - 1)
        shots = []
        for i in range(num_shots):
            st = safe_start + i * step
            en = st + shot_len
            shots.append(
                ShotPlan(
                    shot_id=f"s{i+1}",
                    source_start_s=round(st, 3),
                    source_end_s=round(en, 3),
                    purpose=ShotPurpose.ACTION,
                    narration_segment_id="",
                    emphasis="none",
                    transition_out="",
                    crop_strategy=CropStrategy.PRESENTATION,
                    punch_in_scale=1.0,
                    rationale="Default montage shot (AI Director disabled)",
                )
            )
        planned_duration = round(sum(s.duration_s for s in shots), 3)
        default_crop = CropStrategy.PRESENTATION
    else:
        shots = [
            ShotPlan(
                shot_id="s1",
                source_start_s=round(candidate.start_s, 3),
                source_end_s=round(candidate.end_s, 3),
                purpose=ShotPurpose.ACTION,
                narration_segment_id="",
                emphasis="none",
                transition_out="",
                crop_strategy=CropStrategy.CENTERED,
                punch_in_scale=1.0,
                rationale="Default single-shot plan (AI Director disabled)",
            )
        ]
        planned_duration = target_dur
        default_crop = CropStrategy.CENTERED

    return DirectorPlan(
        schema_version=DIRECTOR_SCHEMA_VERSION,
        plan_id=plan_id,
        candidate_id=candidate.candidate_id,
        project_id=candidate.project_id,
        source_id=candidate.source_id,
        candidate_start_s=round(candidate.start_s, 3),
        candidate_end_s=round(candidate.end_s, 3),
        hook="[AI Director disabled — hook not generated]",
        story_arc="Chronological render of the candidate window.",
        payoff="[AI Director disabled — payoff not generated]",
        ending="[AI Director disabled — ending not generated]",
        shots=shots,
        caption_plan=[],
        narration_aligned=False,
        default_crop=default_crop,
        planned_duration_s=planned_duration,
        prompt_id="default",
        prompt_version=0,
        provider="none",
        model="none",
        execution_id=f"exec_default_{uuid.uuid4().hex[:8]}",
        created_at=datetime.now(UTC),
    )
