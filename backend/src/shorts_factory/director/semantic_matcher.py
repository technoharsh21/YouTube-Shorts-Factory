"""Semantic scene and transcript matcher for Episode Recap multi-shot assembly.

Aligns each voiceover narration segment with the exact chronological scene in the
source video where those events/dialogue occurred, snapping cuts to camera scene boundaries.
"""

from __future__ import annotations

import re
import uuid
from typing import TYPE_CHECKING, Any

from ..candidates.requirements import normalize_timeline_cuts
from ..media.scenes import ScenesDocument
from ..media.transcript import TranscriptDocument
from ..narration.model import NarrationScript
from .model import (
    DIRECTOR_SCHEMA_VERSION,
    CropStrategy,
    DirectorPlan,
    ShotPlan,
    ShotPurpose,
)

if TYPE_CHECKING:
    from ..candidates.model import Candidate

_STOP_WORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "if",
        "then",
        "so",
        "as",
        "at",
        "by",
        "for",
        "in",
        "of",
        "on",
        "to",
        "with",
        "is",
        "was",
        "were",
        "are",
        "be",
        "been",
        "being",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        "this",
        "that",
        "these",
        "those",
        "he",
        "she",
        "it",
        "they",
        "him",
        "her",
        "his",
        "its",
        "their",
        "them",
        "what",
        "which",
        "who",
        "when",
        "where",
        "why",
        "how",
        "just",
        "all",
        "each",
        "every",
        "both",
        "few",
        "more",
        "most",
        "some",
        "such",
        "no",
        "nor",
        "not",
        "only",
        "own",
        "same",
        "than",
        "too",
        "very",
        "can",
        "will",
        "would",
        "should",
        "could",
        # Hindi common stop words
        "के",
        "है",
        "हैं",
        "था",
        "थी",
        "थे",
        "का",
        "की",
        "को",
        "में",
        "पर",
        "से",
        "और",
        "भी",
        "तो",
        "ने",
        "एक",
        "यह",
        "वह",
        "जो",
        "कर",
        "दिया",
        "लिया",
    }
)

_WORD_RE = re.compile(r"\b[\w\u0900-\u097F]+\b")


def _tokenize(text: str) -> set[str]:
    words = _WORD_RE.findall(text.lower())
    return {w for w in words if len(w) > 1 and w not in _STOP_WORDS}


def _snap_to_nearest_scene(
    target_s: float,
    scenes: ScenesDocument | None,
    min_s: float,
    max_s: float,
    tolerance_s: float = 4.0,
) -> float:
    """Snap a timestamp to the nearest scene start boundary if within tolerance."""
    target_s = max(min_s, min(max_s, target_s))
    if not scenes or not scenes.scenes:
        return target_s

    best_start = target_s
    min_dist = float("inf")
    for sc in scenes.scenes:
        if sc.start >= min_s and sc.start <= max_s:
            dist = abs(sc.start - target_s)
            if dist < min_dist and dist <= tolerance_s:
                min_dist = dist
                best_start = sc.start

    return best_start


def build_semantic_recap_director_plan(
    candidate: Candidate,
    script: NarrationScript,
    transcript: TranscriptDocument | None,
    scenes: ScenesDocument | None,
    *,
    project_id: str,
    source_id: str,
    vlm_scene_index: Any | None = None,
) -> DirectorPlan:
    """Build a multi-shot DirectorPlan by semantically matching narration to the episode."""
    plan_id = f"dir_sem_{uuid.uuid4().hex[:10]}"
    total_window = max(1.0, candidate.end_s - candidate.start_s)
    segments = script.segments
    if not segments:
        raise ValueError("Narration script has no segments to match")

    cuts = normalize_timeline_cuts(candidate.generation_config.get("timeline_cuts", []))
    allowed_ranges = [(candidate.start_s, candidate.end_s)]
    for cut in cuts:
        remaining = []
        for left, right in allowed_ranges:
            if cut.end_s <= left or cut.start_s >= right:
                remaining.append((left, right))
            else:
                if left < cut.start_s:
                    remaining.append((left, cut.start_s))
                if cut.end_s < right:
                    remaining.append((cut.end_s, right))
        allowed_ranges = remaining

    total_duration_s = sum(
        max(
            1.0,
            (getattr(seg, "relative_end_s", 0.0) or getattr(seg, "end_s", 0.0))
            - (getattr(seg, "relative_start_s", 0.0) or getattr(seg, "start_s", 0.0)),
        )
        if (getattr(seg, "relative_end_s", 0.0) or getattr(seg, "end_s", 0.0))
        > (getattr(seg, "relative_start_s", 0.0) or getattr(seg, "start_s", 0.0))
        else 5.0
        for seg in segments
    )

    t_segs = (
        [
            s
            for s in transcript.segments
            if s.end >= candidate.start_s and s.start <= candidate.end_s
        ]
        if transcript and transcript.segments
        else []
    )

    vlm_scenes = (
        vlm_scene_index.find_scenes_covering(candidate.start_s, candidate.end_s)
        if vlm_scene_index and hasattr(vlm_scene_index, "find_scenes_covering")
        else []
    )

    shots: list[ShotPlan] = []
    cursor_source_s = candidate.start_s
    num_segs = len(segments)

    for i, seg in enumerate(segments):
        st_s = getattr(seg, "relative_start_s", 0.0) or getattr(seg, "start_s", 0.0)
        en_s = getattr(seg, "relative_end_s", 0.0) or getattr(seg, "end_s", 0.0)
        shot_dur = (
            round(en_s - st_s, 3) if en_s > st_s else round(candidate.duration_s / num_segs, 3)
        )
        shot_dur = max(2.0, shot_dur)
        eligible = [(left, right) for left, right in allowed_ranges
                    if right - left >= shot_dur]
        if not eligible:
            raise ValueError("no unexcluded source interval can fit a narration shot")

        # 1. Fallback time: proportional chronological slice across the episode
        prop_ratio = i / max(1, num_segs - 1)
        fallback_target_s = candidate.start_s + prop_ratio * max(0.0, total_window - shot_dur)

        # 2. Semantic matching: Dialogue Transcript + VLM Visual Scene Summaries
        seg_tokens = _tokenize(seg.text)
        best_t_start: float | None = None
        best_score = 0.0

        # 2a. Match against dialogue transcript
        if seg_tokens and t_segs:
            for ts in t_segs:
                t_tokens = _tokenize(ts.text)
                if not t_tokens:
                    continue
                intersection = len(seg_tokens & t_tokens)
                if intersection == 0:
                    continue

                # Jaccard + chronological progress weighting
                jaccard = intersection / len(seg_tokens | t_tokens)
                # Forward progress bonus (prefers scenes happening after the previous shot)
                chrono_bonus = 1.25 if ts.start >= cursor_source_s - 5.0 else 0.75
                # Proximity to expected narrative timeline percentage
                dist_penalty = max(0.2, 1.0 - (abs(ts.start - fallback_target_s) / total_window))
                score = jaccard * chrono_bonus * dist_penalty

                if score > best_score:
                    best_score = score
                    best_t_start = ts.start

        # Match visual scene summaries, including action without dialogue.
        if seg_tokens and vlm_scenes:
            for vsc in vlm_scenes:
                visual_text = f"{vsc.visual_summary} {' '.join(vsc.characters)} {vsc.visual_mood}"
                v_tokens = _tokenize(visual_text)
                if not v_tokens:
                    continue
                v_intersection = len(seg_tokens & v_tokens)
                if v_intersection == 0:
                    continue

                v_jaccard = v_intersection / len(seg_tokens | v_tokens)
                v_chrono_bonus = 1.30 if vsc.start_s >= cursor_source_s - 5.0 else 0.70
                v_dist_penalty = max(
                    0.25, 1.0 - (abs(vsc.start_s - fallback_target_s) / total_window)
                )
                # Visual hook bonus for hook segment
                hook_bonus = 1.20 if (seg.role == "hook" and vsc.is_visual_hook) else 1.0
                v_score = v_jaccard * v_chrono_bonus * v_dist_penalty * hook_bonus * 1.15

                if v_score > best_score:
                    best_score = v_score
                    best_t_start = vsc.start_s

        # Select target start timestamp (semantic match if score > 0.05 else proportional fallback)
        raw_start_s = (
            best_t_start if (best_t_start is not None and best_score >= 0.05) else fallback_target_s
        )

        # 3. Snap to nearest camera scene cut
        left, right = min(eligible, key=lambda interval: abs(
            max(interval[0], min(raw_start_s, interval[1] - shot_dur)) - raw_start_s))
        snapped_start_s = _snap_to_nearest_scene(
            raw_start_s,
            scenes,
            min_s=left,
            max_s=right - shot_dur,
        )

        snapped_end_s = round(min(candidate.end_s, snapped_start_s + shot_dur), 3)
        actual_dur = round(snapped_end_s - snapped_start_s, 3)
        if actual_dur < shot_dur and snapped_start_s > candidate.start_s:
            # Shift back to preserve full shot duration if at boundary
            snapped_start_s = round(max(candidate.start_s, snapped_end_s - shot_dur), 3)

        cursor_source_s = snapped_start_s + shot_dur

        purpose = (
            ShotPurpose.HOOK
            if seg.role == "hook" or i == 0
            else ShotPurpose.PAYOFF
            if seg.role == "payoff" or i == num_segs - 2
            else ShotPurpose.ENDING
            if seg.role == "ending" or i == num_segs - 1
            else ShotPurpose.ACTION
        )

        shots.append(
            ShotPlan(
                shot_id=f"shot_{i + 1}",
                source_start_s=snapped_start_s,
                source_end_s=round(snapped_start_s + shot_dur, 3),
                purpose=purpose,
                narration_segment_id=seg.segment_id,
                emphasis="keyword" if purpose in (ShotPurpose.HOOK, ShotPurpose.PAYOFF) else "none",
                transition_out="dissolve" if i == num_segs - 2 else "",
                punch_in_scale=(
                    1.25
                    if purpose is ShotPurpose.HOOK
                    else 1.25
                    if purpose is ShotPurpose.PAYOFF
                    else 1.15
                    if i % 2 == 1
                    else 1.05
                    if purpose is ShotPurpose.ENDING
                    else 1.0
                ),
                rationale=f"Semantic recap visual for {seg.segment_id} ({seg.role})",
            )
        )

    return DirectorPlan(
        schema_version=DIRECTOR_SCHEMA_VERSION,
        plan_id=plan_id,
        candidate_id=candidate.candidate_id,
        project_id=project_id,
        source_id=source_id,
        candidate_start_s=candidate.start_s,
        candidate_end_s=candidate.end_s,
        hook=segments[0].text if segments else "Hook",
        story_arc=f"Full episode recap covering {total_window:.0f}s story in {num_segs} scenes.",
        payoff=segments[-2].text if len(segments) > 1 else "Payoff",
        ending=segments[-1].text if segments else "Ending",
        shots=shots,
        caption_plan=[],
        narration_aligned=True,
        default_crop=CropStrategy.PRESENTATION,
        planned_duration_s=round(total_duration_s, 3),
    )
