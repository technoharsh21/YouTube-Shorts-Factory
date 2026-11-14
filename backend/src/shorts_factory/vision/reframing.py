"""Deterministic subject-aware reframing plan (spec Parts 13–17, 20).

Pipeline: detections → tracks → per-sample subject centers → per-scene
smoothing → integer source-pixel crop keyframes → ``ReframingPlan``.

Guarantees:
- **Exact aspect**: the crop window always matches the output aspect ratio
  exactly (largest even-pixel window that fits) — the foreground is never
  stretched or squashed.
- **In bounds**: every crop is clamped so ``0 ≤ x`` and ``x + w ≤ W`` (and
  same for y). Verified again by ``validate_plan`` before rendering.
- **Scene-cut aware**: smoothing is computed per scene segment; centers are
  never interpolated across a cut's smoothing window — at a cut the target
  re-anchors on the new segment's subject (or recenters when absent).
- **Geometry only**: the plan carries numbers, never FFmpeg commands or
  executable paths. The renderer validates and builds its own argv.

Selection formula (deterministic): among tracks with at least
``min_track_frames`` points, the winner maximizes

    score = 0.45·persistence + 0.20·size_norm + 0.15·mean_conf
            + 0.20·class_priority

where persistence = points/analyzed_frames, size_norm is the signals.py
piecewise normalization of the median box area, and class_priority is
``face=1.0, person=0.7, motion=0.4``. Ties → lowest track id (earlier
appearance). No subject at a sample → that keyframe targets frame center.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import mean, median

from ..media.hashing import stable_fingerprint
from .model import (
    ReframeKeyframe,
    ReframingPlan,
    ReframingUnavailable,
    TrackPoint,
    VisionAnalysis,
    validate_plan,
)
from .signals import size_norm

CLASS_PRIORITY = {"face": 1.0, "person": 0.7, "motion": 0.4}


@dataclass(frozen=True)
class ReframingConfig:
    """Smoothing/selection knobs (fingerprinted for reuse)."""

    #: Max crop-center travel per second, as a fraction of the source
    #: frame (cx in width-fractions, cy in height-fractions).
    max_center_velocity: float = 0.25
    #: EMA weight for the new observation (0 = hold, 1 = no smoothing).
    ema_alpha: float = 0.6
    #: A track needs at least this many points to be selectable.
    min_track_frames: int = 2

    def fingerprint(self) -> dict[str, float | int]:
        return {
            "max_center_velocity": self.max_center_velocity,
            "ema_alpha": self.ema_alpha,
            "min_track_frames": self.min_track_frames,
        }


def aspect_crop_window(
    src_w: int, src_h: int, out_w: int, out_h: int
) -> tuple[int, int]:
    """Largest even-pixel window inside the source with the *exact* output
    aspect. Raises ReframingUnavailable when the source is too small."""
    g = math.gcd(out_w, out_h)
    rw, rh = out_w // g, out_h // g
    k = min(src_h // rh, src_w // rw)
    while k > 0 and ((rw * k) % 2 or (rh * k) % 2):
        k -= 1
    if k <= 0:
        raise ReframingUnavailable(
            f"source {src_w}x{src_h} too small for "
            f"{out_w}x{out_h} aspect crop")
    return rw * k, rh * k


def select_track(
    points: list[TrackPoint], analyzed_frames: int, min_frames: int
) -> list[TrackPoint] | None:
    """Best track per the documented selection formula, or None."""
    by_id: dict[str, list[TrackPoint]] = {}
    for p in points:
        by_id.setdefault(p.track_id, []).append(p)
    best: tuple[float, int, list[TrackPoint]] | None = None
    for track_id, pts in sorted(by_id.items()):
        if len(pts) < min_frames:
            continue
        persistence = len(pts) / max(1, analyzed_frames)
        size = size_norm(median(p.box.area for p in pts))
        conf = mean(p.confidence for p in pts)
        priority = CLASS_PRIORITY.get(pts[0].class_name, 0.3)
        score = (0.45 * persistence + 0.20 * size
                 + 0.15 * conf + 0.20 * priority)
        try:
            id_num = int(track_id.lstrip("t") or "0")
        except ValueError:
            id_num = 0
        key = (score, -id_num)
        if best is None or key > (best[0], best[1]):
            best = (score, -id_num, pts)
    return None if best is None else best[2]


def _ema(
    values: list[float], alpha: float, max_step: float
) -> list[float]:
    """EMA with hard per-step bound (deterministic smoothing, Part 16)."""
    if not values:
        return []
    out = [values[0]]
    for v in values[1:]:
        target = alpha * v + (1 - alpha) * out[-1]
        delta = target - out[-1]
        if abs(delta) > max_step:
            delta = max_step if delta > 0 else -max_step
        out.append(out[-1] + delta)
    return out


def scene_at(
    t: float, bounds: list[tuple[float, float, str]]
) -> str | None:
    """Scene id containing timestamp t ([] bounds → None = one segment)."""
    for start, end, sid in bounds:
        if start - 1e-6 <= t < end - 1e-6:
            return sid
    return None


def piecewise_linear_expr(
    pairs: list[tuple[float, int]], max_val: int, *, scene_breaks: set[int] | None = None,
) -> str:
    """FFmpeg-eval expression for an integer piecewise-linear function of
    ``t`` (relative seconds): hold before first keyframe, hold after last.

    Pure string builder — the caller (renderer) embeds it in its OWN crop
    filter inside an argument array. Values are already pixel-clamped.
    """
    if not pairs:
        raise ValueError("piecewise_linear_expr requires >= 1 pair")
    expr = str(pairs[-1][1])
    for i in range(len(pairs) - 1, 0, -1):
        t1, v1 = pairs[i]
        t0, v0 = pairs[i - 1]
        span = t1 - t0
        interp = (str(v0) if scene_breaks and i in scene_breaks else str(v1) if span <= 0 else
                  f"{v0}+({v1}-{v0})*(t-{t0:.6f})/{span:.6f}")
        expr = f"if(lt(t,{t1:.6f}),{interp},{expr})"
    if len(pairs) > 1:
        # Hold the first value before the first keyframe (no extrapolation).
        expr = f"if(lt(t,{pairs[0][0]:.6f}),{pairs[0][1]},{expr})"
    return f"clip({expr},0,{max_val})"


def plan_from_analysis(
    analysis: VisionAnalysis,
    *,
    source_width: int,
    source_height: int,
    output_width: int,
    output_height: int,
    scene_bounds: list[tuple[float, float, str]],
    cfg: ReframingConfig,
) -> ReframingPlan:
    """Build + validate the crop plan for one analyzed candidate window.

    Raises ReframingUnavailable (caller → centered fallback) when no
    eligible subject track exists. Raises ReframingPlanError on invalid
    geometry (never renders).
    """
    crop_w, crop_h = aspect_crop_window(
        source_width, source_height, output_width, output_height)

    frames = sorted(analysis.frames, key=lambda f: f.timestamp_s)
    if not frames:
        raise ReframingUnavailable("analysis has no frames")

    frame_scenes = {f.frame_id: scene_at(f.timestamp_s, scene_bounds) for f in frames}
    pt_by_frame: dict[str, TrackPoint] = {}
    for scene_id in dict.fromkeys(frame_scenes.values()):
        frame_ids = {frame_id for frame_id, sid in frame_scenes.items() if sid == scene_id}
        chosen = select_track(
            [point for point in analysis.tracks if point.frame_id in frame_ids],
            analyzed_frames=len(frame_ids), min_frames=cfg.min_track_frames,
        )
        if chosen:
            pt_by_frame.update({point.frame_id: point for point in chosen})
    if not pt_by_frame:
        raise ReframingUnavailable(
            "no subject track meets min_track_frames — centered fallback")

    # Target center per analyzed sample: selected track if present,
    # otherwise frame center (measured absence → centered, not guessed).
    targets: list[tuple[float, float, float, str | None]] = []
    for f in frames:
        p = pt_by_frame.get(f.frame_id)
        cx, cy = p.box.center if p is not None else (0.5, 0.5)
        targets.append(
            (f.timestamp_s, cx, cy, scene_at(f.timestamp_s, scene_bounds)))

    # Smooth per scene segment — never across a cut (Part 17).
    smoothed: list[tuple[float, float, float]] = []
    i = 0
    while i < len(targets):
        j = i
        while j + 1 < len(targets) and targets[j + 1][3] == targets[i][3]:
            j += 1
        seg = targets[i:j + 1]
        if len(seg) >= 2 and 0.0 < cfg.ema_alpha < 1.0:
            dt = (seg[-1][0] - seg[0][0]) / (len(seg) - 1)
            step = cfg.max_center_velocity * dt
            sx = _ema([s[1] for s in seg], cfg.ema_alpha, step)
            sy = _ema([s[2] for s in seg], cfg.ema_alpha, step)
        else:
            sx = [s[1] for s in seg]
            sy = [s[2] for s in seg]
        for idx, (t, _, _, _) in enumerate(seg):
            smoothed.append((t, sx[idx], sy[idx]))
        i = j + 1

    W, H = source_width, source_height
    keyframes = [
        ReframeKeyframe(
            timestamp_s=round(t, 6),
            center_x=round(cx, 6),
            center_y=round(cy, 6),
            crop_x=max(0, min(int(round(cx * W - crop_w / 2)), W - crop_w)),
            crop_y=max(0, min(int(round(cy * H - crop_h / 2)), H - crop_h)),
            crop_w=crop_w,
            crop_h=crop_h,
            scene_id=targets[k][3],
        )
        for k, (t, cx, cy) in enumerate(smoothed)
    ]

    fingerprint = stable_fingerprint({
        "reframing_version": 2,
        "analysis": analysis.fingerprint,
        "source": [W, H],
        "output": [output_width, output_height],
        "crop": [crop_w, crop_h],
        "range": [analysis.start_s, analysis.end_s],
        "smoothing": cfg.fingerprint(),
        "keyframes": [
            [k.timestamp_s, k.crop_x, k.crop_y, k.scene_id] for k in keyframes],
    })

    plan = ReframingPlan(
        mode="tracked",
        source_width=W,
        source_height=H,
        output_width=output_width,
        output_height=output_height,
        crop_width=crop_w,
        crop_height=crop_h,
        start_s=analysis.start_s,
        end_s=analysis.end_s,
        keyframes=keyframes,
        smoothing={**cfg.fingerprint(),
                   "per_scene_segment": True},
        detector=analysis.detector.get("name", ""),
        fingerprint=fingerprint,
    )
    validate_plan(plan)
    return plan


def plan_crop_expressions(
    plan: ReframingPlan, start_s: float
) -> tuple[str, str]:
    """(x_expr, y_expr) in RELATIVE seconds for the crop filter.

    Renderer passes ``t`` = pts since its ``-ss start_s`` seek. Relative
    timestamps are clamped at 0; monotonicity is enforced by validation.
    """
    pairs_x = [(max(0.0, k.timestamp_s - start_s), k.crop_x)
               for k in plan.keyframes]
    pairs_y = [(max(0.0, k.timestamp_s - start_s), k.crop_y)
               for k in plan.keyframes]
    scene_breaks = {
        i for i in range(1, len(plan.keyframes))
        if plan.keyframes[i - 1].scene_id != plan.keyframes[i].scene_id
    }
    return (
        piecewise_linear_expr(
            pairs_x, plan.source_width - plan.crop_width, scene_breaks=scene_breaks),
        piecewise_linear_expr(
            pairs_y, plan.source_height - plan.crop_height, scene_breaks=scene_breaks),
    )
