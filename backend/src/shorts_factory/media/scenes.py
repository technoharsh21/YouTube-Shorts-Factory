"""Scene (shot) detection.

Deterministic: PySceneDetect content detector only — no AI in Phase 2.
The detector sits behind a Protocol so tests can inject fakes and the real
scenedetect import stays lazy.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Literal, Protocol

from pydantic import BaseModel, Field, model_validator

from ..logging_setup import get_logger
from .hashing import stable_fingerprint

log = get_logger("media.scenes")

SCENES_SCHEMA_VERSION: Final = 1


class SceneError(RuntimeError):
    pass


class SceneItem(BaseModel):
    id: str = Field(min_length=1)
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    duration: float = Field(ge=0)
    start_frame: int | None = None
    end_frame: int | None = None

    @model_validator(mode="after")
    def _check(self) -> SceneItem:
        if self.end < self.start:
            raise ValueError(f"scene {self.id}: end before start")
        if abs(self.duration - (self.end - self.start)) > 0.01:
            raise ValueError(f"scene {self.id}: duration inconsistent with bounds")
        return self


class ScenesDocument(BaseModel):
    schema_version: Literal[1] = SCENES_SCHEMA_VERSION
    source_sha256: str = Field(min_length=64, max_length=64)
    detector: str = "content"
    threshold: float
    min_scene_len: int
    source_duration_s: float | None = Field(default=None, ge=0)
    created_at: datetime
    scenes: list[SceneItem] = Field(default_factory=list)

    def to_json_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


@dataclass(frozen=True)
class RawScene:
    start: float
    end: float
    start_frame: int | None = None
    end_frame: int | None = None


class SceneDetector(Protocol):
    def config_fingerprint(self) -> str: ...

    def detect(self, video_path: Path) -> list[RawScene]: ...


class PySceneDetectDetector:
    """Content-detector wrapper (threshold/min-scene-len configurable)."""

    def __init__(self, threshold: float, min_scene_len: int) -> None:
        self._threshold = threshold
        self._min_scene_len = min_scene_len

    def config_fingerprint(self) -> str:
        return stable_fingerprint(
            {
                "detector": "content",
                "threshold": self._threshold,
                "min_scene_len": self._min_scene_len,
            }
        )

    def detect(self, video_path: Path) -> list[RawScene]:
        try:
            from scenedetect import detect  # type: ignore[import-untyped]
            from scenedetect.detectors import (  # type: ignore[import-untyped]
                ContentDetector,
            )
        except ImportError as exc:  # pragma: no cover
            raise SceneError("scenedetect is not installed") from exc
        try:
            scene_list = detect(
                str(video_path),
                ContentDetector(
                    threshold=self._threshold,
                    min_scene_len=self._min_scene_len,
                ),
                show_progress=False,
            )
        except Exception as exc:  # noqa: BLE001
            raise SceneError(f"scene detection failed: {exc}") from exc
        scenes: list[RawScene] = []
        for start_tc, end_tc in scene_list:
            start_frame = start_tc.get_frames()
            end_frame = end_tc.get_frames()
            scenes.append(
                RawScene(
                    start=float(start_tc.get_seconds()),
                    end=float(end_tc.get_seconds()),
                    start_frame=int(start_frame),
                    # get_frames of an end FrameTimecode is exclusive end frame
                    end_frame=int(end_frame),
                )
            )
        log.info(
            "scene detection complete",
            extra={"context": {"video": video_path.name, "scenes": len(scenes)}},
        )
        return scenes


def build_scenes_document(
    raw: list[RawScene],
    *,
    source_sha256: str,
    threshold: float,
    min_scene_len: int,
    source_duration_s: float | None = None,
    created_at: datetime | None = None,
) -> ScenesDocument:
    """Normalize raw scene boundaries into the validated versioned schema."""
    from datetime import UTC

    items = [
        SceneItem(
            id=f"scene_{i:04d}",
            start=s.start,
            end=s.end,
            duration=max(0.0, s.end - s.start),
            start_frame=s.start_frame,
            end_frame=s.end_frame,
        )
        for i, s in enumerate(raw)
    ]
    return ScenesDocument(
        source_sha256=source_sha256,
        threshold=threshold,
        min_scene_len=min_scene_len,
        source_duration_s=source_duration_s,
        created_at=created_at or datetime.now(UTC),
        scenes=items,
    )
