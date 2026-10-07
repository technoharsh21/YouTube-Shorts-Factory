"""Custom instruction / requirement matching against VLM semantic evidence (Phase 12).

Compares structured VLM evidence against user requirements to produce a
requirement_match_score. This is NOT asking the VLM to choose Shorts — it is
comparing structured claims against structured requirements.

No hallucination of "main character" unless the application has an explicit
subject mapping.
"""

from __future__ import annotations

from .model import VisualSemanticEvidence

# ----------------------------------------------------------------------
# Known action / event keywords
# ----------------------------------------------------------------------


# Maps requirement keywords to semantic claim patterns
_SUBJECT_PATTERNS: dict[str, list[str]] = {
    "person": ["person", "man", "woman", "child", "people", "crowd"],
    "dog": ["dog", "puppy", "canine"],
    "cat": ["cat", "kitten", "feline"],
    "car": ["car", "vehicle", "automobile", "truck"],
    "crowd": ["crowd", "people", "audience", "group"],
    "robot": ["robot", "android", "droid", "machine"],
}

_ACTION_PATTERNS: dict[str, list[str]] = {
    "arguing": ["argues", "argument", "disagreement", "conflict", "debate"],
    "running": ["runs", "running", "sprints", "jogs"],
    "falling": ["falls", "falling", "tripped", "stumbles"],
    "entering": ["enters", "entering", "comes in", "walks in", "enters room"],
    "surprised": ["surprised", "surprise", "shocked", "amazed", "startled"],
    "funny": ["laughs", "funny", "humor", "comedy", "comedic", "joke"],
    "reaction": ["reacts", "reaction", "responds", "response", "facial expression"],
    "pointing": ["points", "pointing", "gesture"],
    "talking": ["talks", "talking", "speaking", "conversation"],
    "driving": ["drives", "driving", "driving car", "driving vehicle"],
    "eating": ["eats", "eating", "food", "consuming"],
    "dancing": ["dances", "dancing", "dance", "moves rhythmically"],
}

_TONE_PATTERNS: dict[str, list[str]] = {
    "humorous": ["humorous", "funny", "comedic", "comedy", "laughs", "joke"],
    "dramatic": ["dramatic", "drama", "intense", "serious", "tense"],
    "emotional": ["emotional", "sad", "happy", "joy", "tears", "crying"],
    "action": ["action", "fast", "dynamic", "exciting"],
    "calm": ["calm", "peaceful", "quiet", "relaxed"],
    "tense": ["tense", "nervous", "anxious", "worried"],
    "neutral": ["neutral", "normal", "standard"],
}


def match_requirement(
    requirement: str,
    evidence: VisualSemanticEvidence,
) -> tuple[float, str, float]:
    """Compare a requirement string against VLM semantic evidence.

    Returns (score, reason, confidence).

    The score is 0..1 representing how well the evidence matches the requirement.
    Confidence reflects how certain we are in the match (based on claim confidences).
    """
    if not requirement.strip():
        return 1.0, "no requirement specified", 1.0

    req_lower = requirement.lower()
    tokens = set(req_lower.split())
    matched_clues: list[str] = []
    total_claim_confidence = 0.0
    claim_count = 0

    # Check subject matches
    for keyword, patterns in _SUBJECT_PATTERNS.items():
        if keyword in req_lower:
            for subject in evidence.subjects:
                if any(p in subject.label.lower() for p in patterns):
                    matched_clues.append(f"subject={subject.label}")
                    total_claim_confidence += subject.confidence
                    claim_count += 1
                    break

    # Check action/event matches
    for keyword, patterns in _ACTION_PATTERNS.items():
        if keyword in req_lower:
            for action in evidence.actions:
                if any(p in action.label.lower() for p in patterns):
                    matched_clues.append(f"action={action.label}")
                    total_claim_confidence += action.confidence
                    claim_count += 1
            for event in evidence.visual_events:
                if any(p in event.label.lower() for p in patterns):
                    matched_clues.append(f"event={event.label}")
                    total_claim_confidence += event.confidence
                    claim_count += 1

    # Check tone matches
    for keyword, patterns in _TONE_PATTERNS.items():
        if keyword in req_lower and evidence.tone and any(
            p in evidence.tone.label.lower() for p in patterns
        ):
            matched_clues.append(f"tone={evidence.tone.label}")
            total_claim_confidence += evidence.tone.confidence
            claim_count += 1

    # Check setting matches
    if evidence.setting:
        setting_label = evidence.setting.label.lower()
        setting_keywords = {
            "indoor", "outdoor", "office", "street",
            "room", "beach", "forest", "kitchen",
        }
        for kw in tokens:
            if kw in setting_keywords and kw in setting_label:
                matched_clues.append(f"setting={evidence.setting.label}")
                total_claim_confidence += evidence.setting.confidence
                claim_count += 1
                break

    # Check object matches
    object_keywords = {"dog", "cat", "car", "book", "phone", "computer", "food", "drink"}
    for keyword in tokens:
        if keyword in object_keywords:
            for obj in evidence.objects:
                if keyword in obj.label.lower():
                    matched_clues.append(f"object={obj.label}")
                    total_claim_confidence += obj.confidence
                    claim_count += 1

    if not matched_clues:
        return 0.0, f"no semantic evidence matches requirement: {requirement!r}", 0.3

    avg_confidence = total_claim_confidence / claim_count if claim_count > 0 else 0.3
    # Score based on how many aspects matched
    score = min(1.0, len(matched_clues) / 3.0)  # 3+ aspects = full score

    reason = "; ".join(matched_clues[:5])  # Top 5 clues
    if len(matched_clues) > 5:
        reason += f" (+{len(matched_clues) - 5} more)"

    return round(score, 3), reason, round(avg_confidence, 3)


def match_batch(
    requirements: list[str],
    evidence_list: list[VisualSemanticEvidence],
) -> list[tuple[float, str, float]]:
    """Match multiple requirements against multiple evidence objects."""
    if len(requirements) != len(evidence_list):
        raise ValueError(
            f"requirements ({len(requirements)}) and evidence ({len(evidence_list)}) "
            "must have the same length"
        )
    return [
        match_requirement(req, ev)
        for req, ev in zip(requirements, evidence_list, strict=True)
    ]
