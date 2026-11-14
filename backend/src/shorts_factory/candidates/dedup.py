"""Deterministic temporal deduplication — IoU + containment. No LLM.

Two candidate strategies share this module:

1. ``suppress_overlapping`` (pre-AI, cost control): before paying for AI
   evaluation, collapse windows whose temporal IoU exceeds the threshold
   and keep ONE representative per cluster chosen by a deterministic
   heuristic (strongest signals first, then earliest start — tie-breaks
   are total, so the choice is reproducible).
2. ``suppress_after_scoring`` (post-score): same math, keeper chosen by
   final_score.

The losing candidates are NOT deleted — they get
``status="duplicate"`` + a machine-readable reason (spec §15).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .model import Candidate


def temporal_iou(a: Candidate, b: Candidate) -> float:
    inter = max(0.0, min(a.end_s, b.end_s) - max(a.start_s, b.start_s))
    union = (a.end_s - a.start_s) + (b.end_s - b.start_s) - inter
    return inter / union if union > 0 else 0.0


def containment(a: Candidate, b: Candidate) -> float:
    """Fraction of the SMALLER candidate contained in the other."""
    smaller = min(a.end_s - a.start_s, b.end_s - b.start_s)
    if smaller <= 0:
        return 0.0
    inter = max(0.0, min(a.end_s, b.end_s) - max(a.start_s, b.start_s))
    return inter / smaller


@dataclass(frozen=True)
class DedupConfig:
    iou_threshold: float = 0.6
    containment_threshold: float = 0.85


def _overlaps(a: Candidate, b: Candidate, cfg: DedupConfig) -> bool:
    return temporal_iou(a, b) >= cfg.iou_threshold or containment(a, b) >= cfg.containment_threshold


def _deterministic_strength(c: Candidate) -> tuple[float, float, float, float]:
    """Pre-AI keeper heuristic: tuple compared descending; total order."""
    s = c.signals
    if s is None:
        return (0.0, 0.0, 0.0, -c.start_s)
    fit = s.duration_fit if s.duration_fit is not None else 0.0
    dens = s.transcript_density if s.transcript_density is not None else 0.0
    align = s.scene_boundary_alignment if s.scene_boundary_alignment is not None else 0.0
    return (fit, dens, align, -c.start_s)


def suppress_overlapping(
    candidates: list[Candidate],
    cfg: DedupConfig,
    *,
    score_key: str = "deterministic",
) -> int:
    """Cluster overlapping candidates, keep one per cluster, mark rest.

    ``score_key``: "deterministic" (pre-AI heuristic) or "final_score"
    (post-scoring). Mutates candidates in place; returns dup count.
    """
    if score_key == "final_score":

        def key(c: Candidate) -> tuple[float, float]:
            fs = c.final_score if c.final_score is not None else float("-inf")
            return (fs, -c.start_s)
    else:

        def key(c: Candidate) -> tuple[float, float, float, float]:  # type: ignore[misc]
            return _deterministic_strength(c)

    # Union-find style greedy clustering, deterministic order:
    # process candidates strongest-first so the first seen of a cluster
    # is the keeper.
    order = sorted(candidates, key=lambda c: (*key(c), c.candidate_id), reverse=True)
    keepers: list[Candidate] = []
    dup_count = 0
    for c in order:
        conflict = next((k for k in keepers if _overlaps(c, k, cfg)), None)
        if conflict is None:
            keepers.append(c)
        else:
            c.status = "duplicate"
            c.rejection_reason = (
                f"duplicate_of:{conflict.candidate_id} "
                f"iou={temporal_iou(c, conflict):.3f} "
                f"containment={containment(c, conflict):.3f}"
            )
            dup_count += 1
    return dup_count


def compute_overlap_ratios(candidates: list[Candidate]) -> None:
    """Fill signals.overlap_ratio = max IoU against any other live
    candidate. In place; raw evidence for the score breakdown."""
    live = [c for c in candidates if c.signals is not None]
    for c in live:
        assert c.signals is not None
        ratios = [
            temporal_iou(c, other)
            for other in live
            if other.candidate_id != c.candidate_id and other.status != "duplicate"
        ]
        c.signals.overlap_ratio = max(ratios) if ratios else 0.0


STOP_WORDS = {
    "a",
    "about",
    "above",
    "after",
    "again",
    "against",
    "all",
    "am",
    "an",
    "and",
    "any",
    "are",
    "aren",
    "as",
    "at",
    "be",
    "because",
    "been",
    "before",
    "being",
    "below",
    "between",
    "both",
    "but",
    "by",
    "can",
    "could",
    "did",
    "do",
    "does",
    "doing",
    "down",
    "during",
    "each",
    "few",
    "for",
    "from",
    "further",
    "had",
    "has",
    "have",
    "having",
    "he",
    "her",
    "here",
    "hers",
    "herself",
    "him",
    "himself",
    "his",
    "how",
    "i",
    "if",
    "in",
    "into",
    "is",
    "it",
    "its",
    "itself",
    "just",
    "me",
    "more",
    "most",
    "my",
    "myself",
    "no",
    "nor",
    "not",
    "now",
    "of",
    "off",
    "on",
    "once",
    "only",
    "or",
    "other",
    "our",
    "ours",
    "ourselves",
    "out",
    "over",
    "own",
    "same",
    "she",
    "should",
    "so",
    "some",
    "such",
    "than",
    "that",
    "the",
    "their",
    "theirs",
    "them",
    "themselves",
    "then",
    "there",
    "these",
    "they",
    "this",
    "those",
    "through",
    "to",
    "too",
    "under",
    "until",
    "up",
    "very",
    "was",
    "we",
    "were",
    "what",
    "when",
    "where",
    "which",
    "while",
    "who",
    "whom",
    "why",
    "with",
    "you",
    "your",
    "yours",
    "yourself",
    "yourselves",
    "oh",
    "boy",
    "yeah",
    "hey",
    "aah",
    "ahh",
    "ooh",
    "uh",
    "um",
    "go",
    "away",
}


def normalize_text_tokens(text: str, filter_stops: bool = True) -> list[str]:
    """Tokenize and normalize text for dialogue matching."""
    if not text:
        return []
    tokens = re.findall(r"\b\w+\b", text.lower())
    if filter_stops:
        return [t for t in tokens if len(t) >= 2 and t not in STOP_WORDS]
    return [t for t in tokens if len(t) >= 2]


def transcript_text_similarity(text_a: str, text_b: str) -> float:
    """Computes dialogue transcript containment and Jaccard similarity on content words.
    Returns the maximum of containment and Jaccard on filtered content words.
    Returns 0.0 if either text has < 3 content words or intersection < 3 words.
    """
    toks_a = set(normalize_text_tokens(text_a, filter_stops=True))
    toks_b = set(normalize_text_tokens(text_b, filter_stops=True))
    if len(toks_a) < 3 or len(toks_b) < 3:
        return 0.0
    inter = len(toks_a & toks_b)
    if inter < 3:
        return 0.0
    containment = inter / min(len(toks_a), len(toks_b))
    jaccard = inter / len(toks_a | toks_b)
    if min(len(toks_a), len(toks_b)) < 0.5 * max(len(toks_a), len(toks_b)):
        return jaccard
    return max(containment, jaccard)


@dataclass(frozen=True)
class ExistingSceneRange:
    short_id: str
    source_id: str
    source_sha256: str
    start_s: float
    end_s: float
    status: str
    candidate_id: str = ""
    title: str | None = None
    is_uploaded: bool = False
    is_approved: bool = False
    text: str = ""
    project_id: str = ""


def candidate_overlaps_scene(
    start_s: float,
    end_s: float,
    p_start: float,
    p_end: float,
    threshold: float = 0.40,
    cand_text: str = "",
    scene_text: str = "",
    text_threshold: float = 0.50,
) -> tuple[bool, float]:
    """Check if [start_s, end_s] overlaps >= threshold (containment or IoU) with [p_start, p_end]
    OR if dialogue transcript matches >= text_threshold.
    """
    inter = max(0.0, min(end_s, p_end) - max(start_s, p_start))
    smaller = min(end_s - start_s, p_end - p_start)
    union = (end_s - start_s) + (p_end - p_start) - inter
    temporal_metric = 0.0
    if smaller > 0 and union > 0:
        containment_val = inter / smaller
        iou_val = inter / union
        temporal_metric = max(containment_val, iou_val)

    if temporal_metric >= threshold:
        return True, temporal_metric

    if cand_text and scene_text:
        text_sim = transcript_text_similarity(cand_text, scene_text)
        if text_sim >= text_threshold:
            return True, text_sim

    return False, temporal_metric


def get_existing_scene_ranges(
    db: Any,
    *,
    source_id: str | None = None,
    source_sha256: str | None = None,
    exclude_short_id: str | None = None,
    current_project_id: str | None = None,
    include_ranked_candidates: bool = False,
    include_episode_recaps: bool = False,
) -> list[ExistingSceneRange]:
    """Query existing created shorts, approved reviews, uploaded YouTube scenes,
    and optionally ranked/selected candidates from other projects for a source.
    Episode-wide recap candidates are excluded from clip-scene comparisons:
    their macro window would otherwise overlap every usable moment.
    Matches across projects using source_sha256 (or source_id) so that if the same video
    was imported into multiple projects, previously created/approved/uploaded scenes are detected.
    """
    if db is None:
        return []

    resolved_sha256 = source_sha256
    with db.connect() as conn:
        if not resolved_sha256 and source_id:
            row = conn.execute(
                "SELECT sha256 FROM source_videos WHERE id = ?", (source_id,)
            ).fetchone()
            if row and row["sha256"]:
                resolved_sha256 = str(row["sha256"])

        clauses = ["(s.status NOT IN ('failed', 'cancelled') OR yu.status = 'uploaded')"]
        if not include_episode_recaps:
            clauses.append("c.generation_method != 'episode_recap'")
        params: list[Any] = []

        if resolved_sha256 and source_id:
            clauses.append("(c.source_sha256 = ? OR sv.sha256 = ? OR s.source_id = ?)")
            params.extend([resolved_sha256, resolved_sha256, source_id])
        elif resolved_sha256:
            clauses.append("(c.source_sha256 = ? OR sv.sha256 = ?)")
            params.extend([resolved_sha256, resolved_sha256])
        elif source_id:
            clauses.append("s.source_id = ?")
            params.append(source_id)

        if exclude_short_id:
            clauses.append("s.id != ?")
            params.append(exclude_short_id)

        where_sql = " AND ".join(clauses)
        sql = f"""
            SELECT
                s.id AS short_id,
                s.source_id AS source_id,
                s.project_id AS project_id,
                c.id AS candidate_id,
                COALESCE(c.source_sha256, sv.sha256, '') AS source_sha256,
                CASE WHEN json_extract(s.meta_json, '$.boundary_refinement.status') = 'refined'
                    AND json_extract(s.meta_json, '$.boundary_refinement.candidate_id') = c.id
                    THEN json_extract(s.meta_json, '$.boundary_refinement.start_s')
                    ELSE c.start_s END AS start_s,
                CASE WHEN json_extract(s.meta_json, '$.boundary_refinement.status') = 'refined'
                    AND json_extract(s.meta_json, '$.boundary_refinement.candidate_id') = c.id
                    THEN json_extract(s.meta_json, '$.boundary_refinement.end_s')
                    ELSE c.end_s END AS end_s,
                COALESCE(CASE WHEN
                    json_extract(s.meta_json, '$.boundary_refinement.status') = 'refined'
                    AND json_extract(s.meta_json, '$.boundary_refinement.candidate_id') = c.id
                    THEN json_extract(s.meta_json, '$.boundary_refinement.text')
                    ELSE c.text END, '') AS text,
                s.status AS short_status,
                yu.status AS upload_status,
                yu.title AS upload_title,
                json_extract(s.meta_json, '$.review.status') AS review_status
            FROM shorts s
            JOIN candidates c ON c.id = s.candidate_id
            LEFT JOIN source_videos sv ON sv.id = s.source_id
            LEFT JOIN youtube_upload yu ON yu.short_id = s.id AND yu.status = 'uploaded'
            WHERE {where_sql}
            ORDER BY s.created_at ASC
        """
        rows = conn.execute(sql, params).fetchall()

        cand_rows: list[Any] = []
        if include_ranked_candidates and resolved_sha256 and current_project_id:
            cand_clauses = [
                "c.source_sha256 = ?",
                "c.status IN ('selected', 'ranked')",
                "c.project_id != ?",
            ]
            cand_params = [resolved_sha256, current_project_id]
            cand_where = " AND ".join(cand_clauses)
            cand_sql = f"""
                SELECT
                    c.id AS candidate_id,
                    c.source_id AS source_id,
                    c.project_id AS project_id,
                    c.source_sha256 AS source_sha256,
                    c.start_s AS start_s,
                    c.end_s AS end_s,
                    COALESCE(c.text, '') AS text,
                    c.status AS cand_status
                FROM candidates c
                WHERE {cand_where}
                ORDER BY c.created_at ASC
            """
            cand_rows = conn.execute(cand_sql, cand_params).fetchall()

    seen: set[tuple[str, float, float]] = set()
    result: list[ExistingSceneRange] = []
    seen_cand_ids: set[str] = set()

    for r in rows:
        key = (r["short_id"], float(r["start_s"]), float(r["end_s"]))
        if key in seen:
            continue
        seen.add(key)
        if r["candidate_id"]:
            seen_cand_ids.add(r["candidate_id"])
        result.append(
            ExistingSceneRange(
                short_id=r["short_id"],
                source_id=r["source_id"],
                source_sha256=r["source_sha256"],
                candidate_id=r["candidate_id"],
                start_s=float(r["start_s"]),
                end_s=float(r["end_s"]),
                status=r["short_status"],
                title=r["upload_title"],
                is_uploaded=(r["upload_status"] == "uploaded"),
                is_approved=(r["review_status"] == "approved"),
                text=r["text"] or "",
                project_id=r["project_id"] or "",
            )
        )

    for cr in cand_rows:
        if cr["candidate_id"] in seen_cand_ids:
            continue
        seen_cand_ids.add(cr["candidate_id"])
        result.append(
            ExistingSceneRange(
                short_id="",
                source_id=cr["source_id"],
                source_sha256=cr["source_sha256"],
                candidate_id=cr["candidate_id"],
                start_s=float(cr["start_s"]),
                end_s=float(cr["end_s"]),
                status=cr["cand_status"],
                title=None,
                is_uploaded=False,
                is_approved=False,
                text=cr["text"] or "",
                project_id=cr["project_id"] or "",
            )
        )

    return result


def existing_episode_recap(
    db: Any, *, source_id: str, source_sha256: str | None, language: str,
) -> str | None:
    """Return an existing active/published recap for this source and language."""
    source_clause = "(s.source_id = ? OR sv.sha256 = ?)" if source_sha256 else "s.source_id = ?"
    params: tuple[str, ...] = (
        (source_id, source_sha256, language[:2].lower())
        if source_sha256 else (source_id, language[:2].lower())
    )
    with db.connect() as conn:
        row = conn.execute(
            f"SELECT s.id FROM shorts s "
            "JOIN candidates c ON c.id = s.candidate_id "
            "JOIN source_videos sv ON sv.id = s.source_id "
            "LEFT JOIN youtube_upload yu ON yu.short_id = s.id AND yu.status = 'uploaded' "
            f"WHERE {source_clause} AND c.generation_method = 'episode_recap' "
            "AND (s.status NOT IN ('failed', 'cancelled') OR yu.status = 'uploaded') "
            "AND lower(substr(COALESCE(json_extract(s.requirements_json, '$.output_language'), "
            "json_extract(s.requirements_json, '$.language'), 'en'), 1, 2)) = ? "
            "LIMIT 1",
            params,
        ).fetchone()
    return str(row["id"]) if row else None


def check_candidate_scene_overlap(
    cand_start_s: float,
    cand_end_s: float,
    existing_scenes: list[ExistingSceneRange],
    threshold: float = 0.40,
    cand_text: str = "",
    text_threshold: float = 0.50,
) -> tuple[bool, ExistingSceneRange | None, float]:
    """Check temporal overlap or dialogue similarity against existing scenes."""
    for scene in existing_scenes:
        overlaps, metric = candidate_overlaps_scene(
            cand_start_s,
            cand_end_s,
            scene.start_s,
            scene.end_s,
            threshold=threshold,
            cand_text=cand_text,
            scene_text=scene.text,
            text_threshold=text_threshold,
        )
        if overlaps:
            return True, scene, metric
    return False, None, 0.0


def suppress_previously_created_candidates(
    candidates: list[Candidate],
    existing_scenes: list[ExistingSceneRange],
    threshold: float = 0.40,
    text_threshold: float = 0.50,
) -> int:
    """Marks any candidate overlapping >= threshold temporally or >= text_threshold in dialogue text
    with an existing scene as status='duplicate' with a clear rejection_reason.
    Mutates candidates in place.
    """
    if not existing_scenes:
        return 0
    suppressed = 0
    for c in candidates:
        if c.status in ("duplicate", "rejected"):
            continue
        is_dup, match, metric = check_candidate_scene_overlap(
            c.start_s,
            c.end_s,
            existing_scenes,
            threshold=threshold,
            cand_text=c.text,
            text_threshold=text_threshold,
        )
        if is_dup and match is not None:
            c.status = "duplicate"
            if match.is_uploaded:
                tag = f"uploaded video {match.short_id}"
            elif match.is_approved:
                tag = f"approved short {match.short_id}"
            elif match.short_id:
                tag = f"short {match.short_id}"
            else:
                tag = f"candidate {match.candidate_id} (project {match.project_id})"
            c.rejection_reason = (
                f"previously_created_scene: overlaps/matches {int(metric * 100)}% with {tag}"
                + (f" ('{match.title}')" if match.title else "")
            )
            suppressed += 1
    return suppressed
