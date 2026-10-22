"""VLM Scene Indexer for Video Episodes and Highlight Sequences.

Uses Vision-Language Models (Gemini Vision / Qwen-VL) to visually index video keyframes,
extracting visual summaries, character actions, emotional mood, and visual hook scores.
Caches results in artifacts for zero-cost subsequent reuse.
"""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from ..config import Settings, get_settings
from ..logging_setup import get_logger
from ..media.ffmpeg import FFmpegService
from ..media.scenes import SceneItem, ScenesDocument
from .providers import VLMProvider, make_vlm_provider

log = get_logger("vlm.scene_indexer")

VLM_SCENE_INDEX_SCHEMA_VERSION = 1


class VLMSceneItem(BaseModel):
    """Visual semantic analysis of a single camera scene."""

    scene_id: str
    start_s: float
    end_s: float
    duration_s: float
    keyframe_timestamp_s: float
    visual_summary: str
    characters: list[str] = Field(default_factory=list)
    visual_mood: str = "neutral"  # e.g. comedy, action, drama, tension, calm
    action_intensity: float = Field(default=5.0, ge=0.0, le=10.0)
    is_visual_hook: bool = False
    hook_reason: str = ""
    evidence_frame_path: str | None = None


class VLMSceneIndexDocument(BaseModel):
    """Artifact document storing structured visual scene analysis for a source video."""

    schema_version: int = VLM_SCENE_INDEX_SCHEMA_VERSION
    source_sha256: str
    source_id: str
    project_id: str
    model: str
    created_at: datetime
    scenes: list[VLMSceneItem]

    def get_scene(self, scene_id: str) -> VLMSceneItem | None:
        for sc in self.scenes:
            if sc.scene_id == scene_id:
                return sc
        return None

    def find_scenes_covering(self, start_s: float, end_s: float) -> list[VLMSceneItem]:
        """Return all indexed scenes overlapping the given time window."""
        return [sc for sc in self.scenes if sc.end_s > start_s and sc.start_s < end_s]

    def get_best_hook_scene(
        self,
        start_s: float = 0.0,
        end_s: float = float("inf"),
    ) -> VLMSceneItem | None:
        """Find the scene with the highest visual hook / action intensity within bounds."""
        candidates = self.find_scenes_covering(start_s, end_s)
        if not candidates:
            return None
        # Prioritize explicit visual hooks, then highest action intensity
        return max(
            candidates,
            key=lambda sc: (10.0 if sc.is_visual_hook else 0.0) + sc.action_intensity,
        )


def _encode_image_to_base64_url(image_path: Path) -> str:
    with image_path.open("rb") as f:
        encoded = base64.b64encode(f.read()).decode("utf-8")
    return f"data:image/jpeg;base64,{encoded}"


def extract_scene_keyframes(
    video_path: Path,
    scenes: list[SceneItem],
    output_dir: Path,
    *,
    max_scenes: int = 35,
    frame_width: int = 640,
    jpeg_quality: int = 4,
    ffmpeg: FFmpegService | None = None,
) -> list[tuple[SceneItem, float, Path]]:
    """Extract lightweight midpoint keyframe images for scenes, bounded to max_scenes."""
    output_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg_svc = ffmpeg or FFmpegService()
    results: list[tuple[SceneItem, float, Path]] = []

    # If scenes exceed max_scenes, sample evenly across the episode
    if len(scenes) > max_scenes:
        step = len(scenes) / max_scenes
        selected_scenes = [scenes[int(i * step)] for i in range(max_scenes)]
    else:
        selected_scenes = scenes

    for sc in selected_scenes:
        midpoint_s = round((sc.start + sc.end) / 2.0, 3)
        frame_path = output_dir / f"kf_{sc.id}_{midpoint_s:.2f}s.jpg"
        if not frame_path.exists():
            args = [
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                f"{midpoint_s:.3f}",
                "-i",
                str(video_path),
                "-vframes",
                "1",
                "-vf",
                f"scale={frame_width}:-2",
                "-q:v",
                str(jpeg_quality),
                "-y",
                str(frame_path),
            ]
            try:
                ffmpeg_svc.run(ffmpeg_svc.ffmpeg_path, args, timeout_s=30.0)
            except Exception as exc:
                log.warning(
                    "failed to extract keyframe for scene",
                    extra={"scene_id": sc.id, "error": str(exc)},
                )
                continue
        if frame_path.exists():
            results.append((sc, midpoint_s, frame_path))

    return results


def build_fallback_scene_index(
    scenes_doc: ScenesDocument,
    source_id: str,
    project_id: str,
    source_sha256: str,
) -> VLMSceneIndexDocument:
    """Build a baseline visual scene index without calling external VLM APIs."""
    items: list[VLMSceneItem] = []
    for sc in scenes_doc.scenes:
        dur = round(sc.end - sc.start, 3)
        midpoint = round((sc.start + sc.end) / 2.0, 3)
        items.append(
            VLMSceneItem(
                scene_id=sc.id,
                start_s=sc.start,
                end_s=sc.end,
                duration_s=dur,
                keyframe_timestamp_s=midpoint,
                visual_summary=(f"Scene cut from {sc.start:.1f}s to {sc.end:.1f}s "
                                f"(duration {dur:.1f}s)"),
                characters=[],
                visual_mood="neutral",
                action_intensity=5.0,
                is_visual_hook=False,
            )
        )
    return VLMSceneIndexDocument(
        source_sha256=source_sha256,
        source_id=source_id,
        project_id=project_id,
        model="fallback",
        created_at=datetime.now(UTC),
        scenes=items,
    )


def index_source_scenes_with_vlm(
    video_path: Path,
    scenes_doc: ScenesDocument,
    *,
    source_id: str,
    project_id: str,
    source_sha256: str,
    artifact_dir: Path | None = None,
    settings: Settings | None = None,
    vlm_provider: VLMProvider | None = None,
    max_scenes: int = 35,
) -> VLMSceneIndexDocument:
    """Index video scenes with VLM visual summaries and hook scoring.

    Caches the generated VLMSceneIndexDocument in artifact_dir/vlm_scene_index.json.
    """
    cfg = settings or get_settings()

    # 1. Check disk cache first
    cache_file = (
        artifact_dir / "vlm_scene_index.json"
        if artifact_dir
        else Path(cfg.media_root)
        / "projects"
        / project_id
        / "sources"
        / source_id
        / "artifacts"
        / "vlm_scene_index.json"
    )

    if cache_file.exists():
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            doc = VLMSceneIndexDocument.model_validate(data)
            if (
                doc.source_sha256 == source_sha256
                and doc.source_id == source_id
                and doc.model != "fallback"
            ):
                log.info(
                    "reusing cached vlm scene index",
                    extra={"source_id": source_id, "scenes": len(doc.scenes)},
                )
                return doc
        except Exception as exc:
            log.warning("failed reading cached vlm scene index", extra={"error": str(exc)})

    # If VLM is not configured or disabled, return baseline fallback
    if not cfg.vlm_enabled and vlm_provider is None:
        return build_fallback_scene_index(scenes_doc, source_id, project_id, source_sha256)
    provider_name = (
        cfg.vlm_provider if cfg.vlm_provider not in ("none", "mock", "") else cfg.ai_provider
    )
    model_name = cfg.vlm_model or cfg.ai_model
    api_key = (
        cfg.vlm_api_key.get_secret_value()
        if cfg.vlm_api_key
        else (cfg.ai_api_key.get_secret_value() if cfg.ai_api_key else None)
    )

    if not vlm_provider and (not api_key or provider_name in ("none", "mock", "")):
        log.info(
            "vlm provider not active, using baseline scene index", extra={"source_id": source_id}
        )
        return build_fallback_scene_index(scenes_doc, source_id, project_id, source_sha256)

    # 2. Extract keyframes
    frames_dir = (
        artifact_dir / "vlm_scene_frames"
        if artifact_dir
        else Path(cfg.media_root)
        / "projects"
        / project_id
        / "sources"
        / source_id
        / "vlm_scene_frames"
    )

    extracted = extract_scene_keyframes(
        video_path=video_path,
        scenes=scenes_doc.scenes,
        output_dir=frames_dir,
        max_scenes=max_scenes,
    )

    if not extracted:
        log.warning("no keyframes extracted for vlm scene indexing", extra={"source_id": source_id})
        return build_fallback_scene_index(scenes_doc, source_id, project_id, source_sha256)

    # 3. Instantiate VLM provider if not supplied
    if not vlm_provider:
        try:
            vlm_provider = make_vlm_provider(
                provider_name,
                model=model_name,
                base_url=cfg.vlm_base_url or cfg.ai_base_url,
                api_key=api_key,
                max_retries=cfg.vlm_max_retries,
            )
        except Exception as exc:
            log.warning("failed to instantiate vlm provider", extra={"error": str(exc)})
            return build_fallback_scene_index(scenes_doc, source_id, project_id, source_sha256)

    # 4. Batch keyframe analysis (up to 12 frames per batch to stay within free tier limits)
    batch_size = 12
    all_scene_items: list[VLMSceneItem] = []

    for b_idx in range(0, len(extracted), batch_size):
        chunk = extracted[b_idx : b_idx + batch_size]

        system_prompt = (
            "You are an expert anime/video visual director analyzing video keyframes "
            "for YouTube Shorts. For each keyframe provided, analyze the visual action "
            "and return a structured JSON object with a 'scenes' list. "
            "Never fabricate unseen elements. Use concise descriptions."
        )

        user_content: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": (
                    "Analyze these scene keyframes and output a JSON object with schema:\n"
                    "{\n"
                    '  "scenes": [\n'
                    "    {\n"
                    '      "scene_id": "<exact_scene_id>",\n'
                    '      "visual_summary": "<1-2 concise sentences describing visual '
                    'action, setting, humor/gag>",\n'
                    '      "characters": ["<character/subject 1>", "<character 2>"],\n'
                    '      "visual_mood": "comedy|action|drama|tension|calm|neutral",\n'
                    '      "action_intensity": <float 1.0-10.0>,\n'
                    '      "is_visual_hook": <true/false if high-impact reaction '
                    'or funny visual gag>,\n'
                    '      "hook_reason": "<brief rationale if is_visual_hook is true>"\n'
                    "    }\n"
                    "  ]\n"
                    "}\n\n"
                    "Here are the scenes and their keyframes:\n"
                ),
            }
        ]

        for sc, ts, frame_path in chunk:
            user_content.append(
                {
                    "type": "text",
                    "text": (f"Scene ID: {sc.id} (Timestamp: {ts:.1f}s, "
                             f"Scene Duration: {sc.end - sc.start:.1f}s)\n"),
                }
            )
            user_content.append(
                {
                    "type": "image_url",
                    "image_url": _encode_image_to_base64_url(frame_path),
                }
            )

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]

        try:
            raw_response = vlm_provider.analyze_images(messages, timeout_s=90.0)
            # Clean JSON markdown if wrapped in ```json ... ```
            cleaned_json = raw_response.strip()
            if cleaned_json.startswith("```"):
                lines = cleaned_json.splitlines()
                if lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].startswith("```"):
                    lines = lines[:-1]
                cleaned_json = "\n".join(lines).strip()

            parsed = json.loads(cleaned_json)
            scenes_data = parsed.get("scenes", [])
            data_by_id = {s.get("scene_id"): s for s in scenes_data if isinstance(s, dict)}

            for sc, ts, frame_path in chunk:
                info = data_by_id.get(sc.id, {})
                dur = round(sc.end - sc.start, 3)
                all_scene_items.append(
                    VLMSceneItem(
                        scene_id=sc.id,
                        start_s=sc.start,
                        end_s=sc.end,
                        duration_s=dur,
                        keyframe_timestamp_s=ts,
                        visual_summary=info.get("visual_summary") or f"Scene at {ts:.1f}s",
                        characters=info.get("characters") or [],
                        visual_mood=info.get("visual_mood") or "neutral",
                        action_intensity=float(info.get("action_intensity") or 5.0),
                        is_visual_hook=bool(info.get("is_visual_hook", False)),
                        hook_reason=str(info.get("hook_reason") or ""),
                        evidence_frame_path=str(frame_path),
                    )
                )
        except Exception as exc:
            log.warning(
                "vlm batch analysis failed, using fallback for batch",
                extra={"error": str(exc), "batch_idx": b_idx},
            )
            for sc, ts, frame_path in chunk:
                dur = round(sc.end - sc.start, 3)
                all_scene_items.append(
                    VLMSceneItem(
                        scene_id=sc.id,
                        start_s=sc.start,
                        end_s=sc.end,
                        duration_s=dur,
                        keyframe_timestamp_s=ts,
                        visual_summary=f"Scene cut at {ts:.1f}s",
                        characters=[],
                        visual_mood="neutral",
                        action_intensity=5.0,
                        is_visual_hook=False,
                        evidence_frame_path=str(frame_path),
                    )
                )

    doc = VLMSceneIndexDocument(
        source_sha256=source_sha256,
        source_id=source_id,
        project_id=project_id,
        model=model_name or "vlm",
        created_at=datetime.now(UTC),
        scenes=all_scene_items,
    )

    # 5. Persist artifact
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(doc.model_dump_json(indent=2), encoding="utf-8")
        log.info(
            "saved vlm scene index artifact",
            extra={"path": str(cache_file), "scenes_count": len(doc.scenes)},
        )
    except Exception as exc:
        log.warning("failed to persist vlm scene index artifact", extra={"error": str(exc)})

    return doc
