"""CPU-only subject detectors (spec Parts 1–2, 5–6).

Smallest useful stack, no downloads, no GPU:

- ``basic`` — frame-differencing motion regions (class ``motion``).
  Deterministic, catches any moving subject (incl. synthetic test media).
- ``haar``  — motion + bundled OpenCV Haar cascades for frontal faces
  (class ``face``) and upper bodies (class ``person``). Cascades ship inside
  the opencv-python-headless wheel (``cv2.data.haarcascades``); if a
  cascade is missing its detections are simply absent — honestly, not faked.
- ``none``  — vision effectively off (handler never analyzes).

Honesty rules:
- Haar cascades are *binary* detectors: ``confidence=1.0`` is a pass value,
  not a calibrated probability (documented in the Detection schema).
- Face detections are **presence only** — no recognition, no embedding, no
  biometric information is computed or stored, ever.
- cv2 is imported lazily inside methods (ADR-014 lazy-import pattern):
  importing this module never loads OpenCV.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from .model import Box, Detection


@dataclass(frozen=True)
class DetectorInfo:
    """Provenance identity of a detector configuration."""

    name: str
    model: str
    version: str

    def as_dict(self) -> dict[str, str]:
        return {"name": self.name, "model": self.model,
                "version": self.version}


@runtime_checkable
class SubjectDetector(Protocol):
    """Per-frame subject detector contract. ``frame`` is a BGR ndarray."""

    info: DetectorInfo

    def detect(
        self, frame: Any, timestamp_s: float, frame_id: str
    ) -> list[Detection]: ...

    def on_scene_change(self) -> None:
        """Reset internal state at a scene boundary (temporal association
        never crosses cuts)."""
        ...

    def config_fingerprint(self) -> dict[str, Any]: ...


# ---------------------------------------------------------------------------
# Motion (frame differencing) — deterministic, model-free
# ---------------------------------------------------------------------------

MOTION_CLASS = "motion"


class MotionDetector:
    """Consecutive-frame absolute difference → bounding regions.

    Formula (deterministic):
      gray → absdiff(prev) → binary mask (> threshold) → external contours
      → boundingRect, dropping regions below ``min_area_ratio`` of the frame.
      confidence = min(1, nonzero_pixels_in_region / region_area * 4).

    Stateful (holds the previous sample's gray frame) — ``on_scene_change``
    clears it so motion never spans a cut.
    """

    def __init__(self, threshold: int = 25, min_area_ratio: float = 0.004,
                 sample_fps: float = 1.0) -> None:
        self.info = DetectorInfo(
            name="motion", model="opencv-absdiff", version="1")
        self._threshold = threshold
        self._min_area_ratio = min_area_ratio
        self._sample_fps = sample_fps
        self._prev_gray: Any = None

    def detect(self, frame: Any, timestamp_s: float,
               frame_id: str) -> list[Detection]:
        import cv2  # noqa: PLC0415 — lazy (ADR-014)

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape[:2]
        detections: list[Detection] = []
        if self._prev_gray is not None:
            diff = cv2.absdiff(gray, self._prev_gray)
            mask = cv2.threshold(
                diff, self._threshold, 255, cv2.THRESH_BINARY)[1]
            contours, _ = cv2.findContours(
                mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            min_area = self._min_area_ratio * w * h
            for cnt in contours:
                x, y, cw, ch = cv2.boundingRect(cnt)
                if cw * ch < min_area:
                    continue
                if x + cw > w or y + ch > h:  # defensive: never overflow
                    continue
                nonzero = cv2.countNonZero(mask[y:y + ch, x:x + cw])
                confidence = min(1.0, nonzero / (cw * ch) * 4.0)
                try:
                    detections.append(Detection(
                        frame_id=frame_id,
                        timestamp_s=timestamp_s,
                        class_name=MOTION_CLASS,
                        confidence=round(confidence, 4),
                        box=Box(
                            x1=round(x / w, 6),
                            y1=round(y / h, 6),
                            x2=round((x + cw) / w, 6),
                            y2=round((y + ch) / h, 6),
                        ),
                        detector="motion",
                        model="opencv-absdiff",
                    ))
                except ValueError:
                    # Degenerate/clamped-out box → drop, never fabricate.
                    continue
        self._prev_gray = gray
        return detections

    def on_scene_change(self) -> None:
        self._prev_gray = None

    def config_fingerprint(self) -> dict[str, Any]:
        return {"kind": "motion", "threshold": self._threshold,
                "min_area_ratio": self._min_area_ratio}


# ---------------------------------------------------------------------------
# Haar cascades (bundled with the opencv wheel — nothing is downloaded)
# ---------------------------------------------------------------------------


class HaarDetector:
    """One bundled OpenCV Haar cascade → one class.

    ``min_size_ratio`` scales with frame height so detection sizes are
    resolution-independent (frames are already downscaled by the sampler).
    """

    def __init__(self, cascade_file: str, class_name: str,
                 min_size_ratio: float, scale_factor: float = 1.1,
                 min_neighbors: int = 5) -> None:
        self.info = DetectorInfo(
            name=f"haar_{class_name}", model=cascade_file, version="1")
        self._cascade_file = cascade_file
        self._class_name = class_name
        self._min_size_ratio = min_size_ratio
        self._scale_factor = scale_factor
        self._min_neighbors = min_neighbors
        self._cascade: Any = None
        self._loaded = False

    def _ensure_loaded(self) -> Any:
        import cv2  # noqa: PLC0415

        if not self._loaded:
            import os

            # cv2 ships no stubs for the cascades path or the classifier
            # class (generated opencv type hints omit both).
            haarcascades_dir = getattr(
                getattr(cv2, "data", None), "haarcascades", None)
            cascade_cls = getattr(cv2, "CascadeClassifier", None)
            if haarcascades_dir and cascade_cls is not None:
                path = os.path.join(haarcascades_dir, self._cascade_file)
                cascade = cascade_cls(path)
                self._cascade = None if cascade.empty() else cascade
            else:
                self._cascade = None
            self._loaded = True
        return self._cascade

    @property
    def available(self) -> bool:
        return self._ensure_loaded() is not None

    def detect(self, frame: Any, timestamp_s: float,
               frame_id: str) -> list[Detection]:
        import cv2  # noqa: PLC0415

        cascade = self._ensure_loaded()
        if cascade is None:
            # Cascade genuinely absent from this install — zero detections,
            # never fake hits.
            return []
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape[:2]
        min_px = max(16, int(h * self._min_size_ratio))
        rects = cascade.detectMultiScale(
            gray, scaleFactor=self._scale_factor,
            minNeighbors=self._min_neighbors,
            minSize=(min_px, min_px))
        detections: list[Detection] = []
        for (rx, ry, rw, rh) in rects:
            rx2, ry2 = min(int(rx) + int(rw), w), min(int(ry) + int(rh), h)
            if rx2 <= rx or ry2 <= ry:
                continue
            try:
                detections.append(Detection(
                    frame_id=frame_id,
                    timestamp_s=timestamp_s,
                    class_name=self._class_name,
                    # Binary detector: reported confidence is a pass value.
                    confidence=1.0,
                    box=Box(
                        x1=round(int(rx) / w, 6),
                        y1=round(int(ry) / h, 6),
                        x2=round(rx2 / w, 6),
                        y2=round(ry2 / h, 6),
                    ),
                    detector="haar",
                    model=self._cascade_file,
                ))
            except ValueError:
                continue
        return detections

    def on_scene_change(self) -> None:
        pass  # stateless

    def config_fingerprint(self) -> dict[str, Any]:
        return {"kind": "haar", "cascade": self._cascade_file,
                "class": self._class_name,
                "min_size_ratio": self._min_size_ratio,
                "scale_factor": self._scale_factor,
                "min_neighbors": self._min_neighbors}


class CompositeDetector:
    """Runs several detectors per frame and merges their detections."""

    def __init__(self, parts: list[Any], name: str) -> None:
        self.info = DetectorInfo(
            name=name,
            model="+".join(p.info.model for p in parts),
            version="1")
        self._parts = parts

    def detect(self, frame: Any, timestamp_s: float,
               frame_id: str) -> list[Detection]:
        out: list[Detection] = []
        for p in self._parts:
            out.extend(p.detect(frame, timestamp_s, frame_id))
        return out

    def on_scene_change(self) -> None:
        for p in self._parts:
            p.on_scene_change()

    def config_fingerprint(self) -> dict[str, Any]:
        return {"kind": "composite", "name": self.info.name,
                "parts": [p.config_fingerprint() for p in self._parts]}


def make_detector(name: str, *, sample_fps: float) -> SubjectDetector | None:
    """Config-driven factory (spec Part 2). None → vision has no detector."""
    if name == "none":
        return None
    if name == "basic":
        return MotionDetector(sample_fps=sample_fps)
    if name == "haar":
        return CompositeDetector(
            parts=[
                MotionDetector(sample_fps=sample_fps),
                HaarDetector("haarcascade_frontalface_default.xml",
                             class_name="face", min_size_ratio=0.07),
                HaarDetector("haarcascade_upperbody.xml",
                             class_name="person", min_size_ratio=0.15),
            ],
            name="haar",
        )
    raise ValueError(f"unknown vision detector: {name!r}")
