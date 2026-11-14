"""Generate bounded proposals where the transcript has no overlapping text."""

from __future__ import annotations

from pathlib import Path

from ..media.scenes import ScenesDocument
from ..media.transcript import TranscriptDocument
from .requirements import normalize_timeline_cuts
from .windows import WindowCandidate, WindowConfig


def propose_visual_windows(
    scenes: ScenesDocument, transcript: TranscriptDocument, config: WindowConfig,
) -> list[WindowCandidate]:
    """Return scene-aligned proposals; visual interest has not yet been measured."""
    if (scenes.source_sha256 != transcript.source_sha256
            or scenes.source_duration_s is None or transcript.source_duration_s is None):
        return []
    limit = min(scenes.source_duration_s, transcript.source_duration_s)
    cuts = normalize_timeline_cuts(
        config.timeline_cuts, config.intro_skip_s, config.outro_skip_s, limit,
    )
    ordered = sorted(scenes.scenes, key=lambda scene: (scene.start, scene.end, scene.id))
    result: list[WindowCandidate] = []
    i = 0
    while i < len(ordered) and len(result) < 100:
        first = ordered[i]
        if first.end <= first.start or first.end > limit:
            i += 1
            continue
        if first.end - first.start > config.max_duration_s:
            start = first.start
            while start + config.min_duration_s <= first.end and len(result) < 100:
                end = min(first.end, start + config.target_duration_s)
                if (end - start >= config.min_duration_s
                        and not any(start < cut.end_s and end > cut.start_s for cut in cuts)
                        and not any(start < seg.end and end > seg.start
                                    for seg in transcript.segments)):
                    result.append(WindowCandidate(
                        start_s=start, end_s=end, scene_ids=[first.id],
                        generation_config={"proposal": "visual_scene_window",
                                           "visual_evidence": "unmeasured"},
                    ))
                start = end
            i += 1
            continue
        j = i
        chosen = None
        while j < len(ordered):
            scene = ordered[j]
            if (scene.end > limit or scene.end <= scene.start
                    or (j > i and abs(scene.start - ordered[j - 1].end) > 0.05)
                    or scene.end - first.start > config.max_duration_s):
                break
            if any(first.start < cut.end_s and scene.end > cut.start_s for cut in cuts):
                break
            if any(first.start < segment.end and scene.end > segment.start
                   for segment in transcript.segments):
                break
            if scene.end - first.start >= config.min_duration_s:
                chosen = j
                if scene.end - first.start >= config.target_duration_s:
                    break
            j += 1
        if chosen is None:
            i += 1
            continue
        selected = ordered[i:chosen + 1]
        result.append(WindowCandidate(
            start_s=first.start, end_s=selected[-1].end,
            scene_ids=[scene.id for scene in selected],
            generation_config={"proposal": "visual_scene_window", "visual_evidence": "unmeasured"},
        ))
        i = chosen + 1
    return result


def measure_visual_change(video_path: Path, start_s: float, end_s: float) -> float | None:
    """Measure mean frame difference locally at four bounded sample points.

    This detects visual change, not the meaning or quality of a scene.
    """
    import cv2  # noqa: PLC0415

    if not video_path.is_file() or end_s <= start_s:
        return None
    capture = cv2.VideoCapture(str(video_path))
    try:
        if not capture.isOpened():
            return None
        frames = []
        for fraction in (0.1, 0.35, 0.6, 0.85):
            capture.set(cv2.CAP_PROP_POS_MSEC, 1000 * (start_s + fraction * (end_s - start_s)))
            ok, frame = capture.read()
            if not ok or frame is None:
                return None
            frames.append(cv2.cvtColor(cv2.resize(frame, (160, 90)), cv2.COLOR_BGR2GRAY))
        differences = [float(cv2.absdiff(a, b).mean()) / 255.0
                       for a, b in zip(frames, frames[1:], strict=False)]
        return round(sum(differences) / len(differences), 6)
    except cv2.error:
        return None
    finally:
        capture.release()
