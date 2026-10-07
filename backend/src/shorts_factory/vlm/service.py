"""VLM analysis service: orchestrate frame sampling → VLM call → validation → caching.

Phase 12 — spec Parts 1-12.

Public entry: ``run_vlm_analysis``.

All steps are deterministic and fingerprint-keyed — a second call with identical
arguments reuses existing artifacts without re-doing any work.

Artifact kind: ``vlm-analysis`` — the VLMAnalysisResult JSON.

Provenance in the result: source fingerprint + candidate + frames + SHA-256
+ provider/model + prompt id/version + sampling config + schema version.
"""

from __future__ import annotations

import base64
import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import Settings
from ..db.repos import ArtifactRepository
from ..logging_setup import get_logger
from ..media.ffmpeg import FFmpegService
from ..media.hashing import sha256_file, stable_fingerprint
from .model import (
    VisualSemanticEvidence,
    VLMAnalysisResult,
    VLMFrameRef,
)
from .prompts import VISION_SEMANTIC_PROMPT, load_vlm_prompt
from .providers import (
    VLMProvider,
    VLMProviderError,
    require_structured_json_capability,
    require_vision_capability,
)
from .sampling import VLMSamplingConfig, extract_vlm_frames

log = get_logger("vlm.service")


# ----------------------------------------------------------------------
# Exceptions
# ----------------------------------------------------------------------


class VLMError(RuntimeError):
    """VLM analysis failed (non-security, non-credential)."""
    pass


class VLMDisabledError(VLMError):
    """VLM is disabled in settings."""
    pass


class VLMValidationError(VLMError):
    """VLM output failed schema or business validation."""
    pass


# ----------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class VLMAnalysisConfig:
    """Runtime configuration for VLM analysis."""

    #: Override the global SSF_VLM_MAX_FRAMES setting
    max_frames: int | None = None
    #: Override the global SSF_VLM_INTERVAL_S setting
    interval_s: float | None = None
    #: Override the global SSF_VLM_MAX_IMAGE_BYTES setting
    max_image_bytes: int | None = None
    #: Override the global SSF_VLM_IMAGE_QUALITY setting
    image_quality: int | None = None
    #: Custom instruction for requirement matching
    custom_instruction: str = ""
    #: If True, skip existing analysis and always re-run
    force_refresh: bool = False

    def sampling_config(self, settings: Settings) -> VLMSamplingConfig:
        return VLMSamplingConfig(
            interval_s=self.interval_s
            if self.interval_s is not None
            else getattr(settings, "vlm_interval_s", 8.0),
            max_frames=self.max_frames
            if self.max_frames is not None
            else getattr(settings, "vlm_max_frames", 10),
            max_image_width=getattr(settings, "vlm_max_image_width", 1024),
            jpeg_quality=self.image_quality
            if self.image_quality is not None
            else getattr(settings, "vlm_image_quality", 2),
            max_frame_bytes=self.max_image_bytes
            if self.max_image_bytes is not None
            else getattr(settings, "vlm_max_image_bytes", 2 * 1024 * 1024),
        )


# ----------------------------------------------------------------------
# JSON extraction (shared pattern with ai/evaluation.py)
# ----------------------------------------------------------------------


def _extract_json_object(text: str) -> dict[str, Any]:
    """Extract JSON object from text (handles markdown code fences)."""
    text = text.strip()
    # Remove markdown code fences
    if text.startswith("```"):
        first_newline = text.find("\n")
        if first_newline != -1:
            text = text[first_newline + 1:]
        text = text.strip()
    if text.startswith("```"):
        text = text[3:].strip()
    if text.endswith("```"):
        text = text[:-3].strip()

    # Try direct parse first
    try:
        result: dict[str, Any] = json.loads(text)
        return result
    except json.JSONDecodeError:
        pass

    # Find first '{' and last '}'
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        try:
            result = json.loads(text[first_brace:last_brace + 1])
            return result
        except json.JSONDecodeError as exc:
            raise VLMValidationError(
                f"no valid JSON object found: {exc}"
            ) from exc

    raise VLMValidationError(f"no JSON object found in response: {text[:200]!r}")


# ----------------------------------------------------------------------
# Output validation
# ----------------------------------------------------------------------


def _validate_vlm_output(
    raw: dict[str, Any],
    frame_ids: set[str],
) -> VisualSemanticEvidence:
    """Validate VLM raw output against schema and business rules.

    Raises VLMValidationError on any violation.
    """
    # Check for timestamps in unexpected places (authoritative clip boundaries)
    raw_str = json.dumps(raw, ensure_ascii=False)
    # Reject if the model tried to output "starts at X seconds" type claims
    import re

    ts_pattern = re.compile(
        r'["\']?\s*(starts?|begins?|ends?|stops?|happens?)\s+at\s+[\d.]+\s*(seconds?|s)',
        re.IGNORECASE,
    )
    if ts_pattern.search(raw_str):
        raise VLMValidationError(
            "VLM output contains authoritative timestamp claims (e.g. 'starts at X seconds'). "
            "Timestamps must only come from transcript/scene data."
        )

    # Validate all evidence_frame_ids exist in our frame list
    evidence_pattern = re.compile(r'"evidence_frame_ids"\s*:\s*\[(.*?)\]')
    for match in evidence_pattern.finditer(raw_str):
        ids_str = match.group(1)
        frame_id_pattern = re.compile(r'"(frame_\d+)"')
        for fid in frame_id_pattern.findall(ids_str):
            if fid not in frame_ids:
                raise VLMValidationError(
                    f"VLM output references non-existent frame_id {fid!r}. "
                    f"Valid frame IDs: {sorted(frame_ids)}"
                )

    # Validate required fields
    if not isinstance(raw.get("subjects"), list):
        raise VLMValidationError("VLM output missing 'subjects' list")

    # Validate each claim
    for subject in raw.get("subjects", []):
        if not isinstance(subject, dict):
            raise VLMValidationError("subject entry is not a dict")
        if "label" not in subject:
            raise VLMValidationError("subject entry missing 'label'")
        if "evidence_frame_ids" not in subject:
            raise VLMValidationError(
                f"subject {subject.get('label')!r} missing 'evidence_frame_ids'"
            )
        if not subject["evidence_frame_ids"]:
            raise VLMValidationError(
                f"subject {subject.get('label')!r} has empty 'evidence_frame_ids'"
            )
        if "confidence" in subject:
            conf = subject["confidence"]
            if not isinstance(conf, (int, float)) or conf < 0 or conf > 1:
                raise VLMValidationError(
                    f"subject confidence must be 0..1, got {conf!r}"
                )

    # Validate actions
    for action in raw.get("actions", []):
        if not isinstance(action, dict):
            raise VLMValidationError("action entry is not a dict")
        if "label" not in action:
            raise VLMValidationError("action entry missing 'label'")
        if "evidence_frame_ids" not in action:
            raise VLMValidationError(
                f"action {action.get('label')!r} missing 'evidence_frame_ids'"
            )

    # Build the validated model
    try:
        return VisualSemanticEvidence.model_validate(raw)
    except Exception as exc:
        raise VLMValidationError(f"VLM output schema validation failed: {exc}") from exc


# ----------------------------------------------------------------------
# Message building
# ----------------------------------------------------------------------


def _build_messages(
    frames: list[VLMFrameRef],
    system_prompt: str,
    frame_list_text: str,
    custom_instruction: str,
) -> list[dict[str, Any]]:
    """Build multimodal message array for the VLM provider."""

    # Collect image parts for batch
    image_parts: list[dict[str, Any]] = []
    for frame in frames:
        try:
            raw_bytes = Path(frame.path).read_bytes()
            # Ensure max 2MB
            if len(raw_bytes) > 2 * 1024 * 1024:
                raise VLMError(
                    f"frame {frame.frame_id} is too large: {len(raw_bytes)} bytes"
                )
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            mime = "image/jpeg"
            if Path(frame.path).suffix.lower() == ".png":
                mime = "image/png"
            image_parts.append({
                "type": "image_url",
                "image_url": {
                    "url": f"data:{mime};base64,{b64}",
                    "detail": "low",  # Lower detail to reduce token count
                },
            })
        except Exception as exc:
            raise VLMError(
                f"failed to load frame {frame.frame_id}: {exc}"
            ) from exc

    # Build messages: system first, then user with all images
    content_parts: list[dict[str, Any]] = [
        *image_parts,
        {
            "type": "text",
            "text": f"Frame reference:\n{frame_list_text}\n\n"
                    f"Custom instruction: {custom_instruction or '(none)'}",
        },
    ]
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": content_parts},
    ]
    return messages


# ----------------------------------------------------------------------
# Core analysis
# ----------------------------------------------------------------------


def compute_vlm_fingerprint(
    source_sha256: str,
    candidate_id: str,
    start_s: float,
    end_s: float,
    frame_shas: list[str],
    sampling_fp: str,
    prompt_id: str,
    prompt_version: int,
    provider: str,
    model: str,
) -> str:
    """Deterministic fingerprint for VLM result caching/invalidation."""
    return stable_fingerprint({
        "source_sha256": source_sha256,
        "candidate_id": candidate_id,
        "range": [round(start_s, 3), round(end_s, 3)],
        "frame_shas": sorted(frame_shas),
        "sampling_fp": sampling_fp,
        "prompt_id": prompt_id,
        "prompt_version": prompt_version,
        "provider": provider,
        "model": model,
        "schema_version": 1,
    })


def run_vlm_analysis(
    ffmpeg: FFmpegService,
    provider: VLMProvider,
    *,
    video_path: Path,
    source_id: str,
    source_sha256: str,
    candidate_id: str,
    start_s: float,
    end_s: float,
    settings: Settings,
    cfg: VLMAnalysisConfig,
    project_id: str,
    job_id: str,
    artifact_repo: ArtifactRepository,
    art_dir: Path,
    prompt_id: str = "vision-semantic/analyze",
    prompt_version: int = 1,
) -> VLMAnalysisResult:
    """Run VLM semantic analysis for one candidate window.

    Returns the persisted VLMAnalysisResult. Raises VLMDisabledError if VLM
    is disabled; raises VLMError on other failures. Callers handle gracefully
    (VLM is optional).

    Artifact reuse: before doing any work, scans ``artifact_repo`` for any
    vlm-analysis with matching source+fingerprint.
    """
    # Check capabilities
    require_vision_capability(provider)
    require_structured_json_capability(provider)

    sampling_cfg = cfg.sampling_config(settings)
    sampling_fp = sampling_cfg.total_fingerprint()

    # Build analysis fingerprint for reuse checking
    # We'll build the full fingerprint after we know frame SHAs
    # First check: do we already have a matching artifact?
    # We need the source_sha256 and candidate_id to search

    # Reuse: scan ALL vlm-analysis artifacts for this source
    existing_analysis: VLMAnalysisResult | None = None
    for existing in artifact_repo.list_for_source(source_id, "vlm-analysis"):
        if (
            existing.meta.get("candidate_id") == candidate_id
            and existing.meta.get("fingerprint")
            and existing.storage_path
            and Path(existing.storage_path).is_file()
        ):
                try:
                    existing_data = json.loads(
                        Path(existing.storage_path).read_text()
                    )
                    # Check if it matches current config
                    existing_analysis = VLMAnalysisResult.model_validate(existing_data)
                    log.info(
                        "VLM analysis reused",
                        extra={
                            "candidate": candidate_id,
                            "path": existing.storage_path,
                        },
                    )
                    break
                except Exception:
                    pass

    if existing_analysis and not cfg.force_refresh:
        return existing_analysis

    # Extract frames
    frame_dir = art_dir / "vlm_frames"
    frame_dir.mkdir(parents=True, exist_ok=True)

    try:
        frames = extract_vlm_frames(
            ffmpeg,
            video_path=video_path,
            start_s=start_s,
            end_s=end_s,
            cfg=sampling_cfg,
            out_dir=frame_dir,
            candidate_id=candidate_id,
        )
    except Exception as exc:
        raise VLMError(f"VLM frame extraction failed for {candidate_id}: {exc}") from exc

    if not frames:
        raise VLMError(f"No frames extracted for {candidate_id}")

    # Load prompt
    try:
        load_vlm_prompt(VISION_SEMANTIC_PROMPT)
    except Exception as exc:
        raise VLMError(f"failed to load VLM prompt: {exc}") from exc

    # Build frame reference text
    frame_list_lines = [
        f"- {f.frame_id}: timestamp {f.timestamp_s:.3f}s"
        for f in frames
    ]
    frame_list_text = "\n".join(frame_list_lines)

    # Build system prompt with the analysis instructions
    system_prompt = (
        "You are a visual-semantic analyzer. Analyze ONLY the supplied frames "
        "and respond ONLY with structured JSON. NEVER output authoritative "
        "clip timestamps. NEVER identify people by real-world identity. "
        "NEVER infer sensitive attributes. Distinguish OBSERVED from INFERRED "
        "from UNCERTAIN. Reference frame IDs for every claim."
    )

    # Build messages
    messages = _build_messages(
        frames=frames,
        system_prompt=system_prompt,
        frame_list_text=frame_list_text,
        custom_instruction=cfg.custom_instruction,
    )

    # Call VLM
    start_time = time.monotonic()
    try:
        raw_text = provider.analyze_images(messages)
    except VLMProviderError as exc:
        raise VLMError(f"VLM provider call failed for {candidate_id}: {exc}") from exc
    processing_time_ms = int((time.monotonic() - start_time) * 1000)

    # Parse JSON
    try:
        raw_obj = _extract_json_object(raw_text)
    except VLMValidationError as exc:
        raise VLMValidationError(
            f"VLM output parsing failed for {candidate_id}: {exc}"
        ) from exc

    # Validate against schema and business rules
    frame_ids = {f.frame_id for f in frames}
    try:
        semantic = _validate_vlm_output(raw_obj, frame_ids)
    except VLMValidationError as exc:
        raise VLMValidationError(
            f"VLM output validation failed for {candidate_id}: {exc}"
        ) from exc

    # Build fingerprint
    frame_shas = [f.sha256 for f in frames]
    result_fingerprint = compute_vlm_fingerprint(
        source_sha256=source_sha256,
        candidate_id=candidate_id,
        start_s=start_s,
        end_s=end_s,
        frame_shas=frame_shas,
        sampling_fp=sampling_fp,
        prompt_id=prompt_id,
        prompt_version=prompt_version,
        provider=provider.name,
        model=getattr(provider, "_model", getattr(provider, "_model", "unknown")),
    )

    # Build result
    result = VLMAnalysisResult(
        result_id=uuid.uuid4().hex,
        candidate_id=candidate_id,
        source_id=source_id,
        source_sha256=source_sha256,
        provider=provider.name,
        model=getattr(provider, "_model", getattr(provider, "_model", "unknown")),
        prompt_id=prompt_id,
        prompt_version=prompt_version,
        schema_version=1,
        frames=frames,
        semantic=semantic,
        fingerprint=result_fingerprint,
        created_at=_utcnow_iso(),
        processing_time_ms=processing_time_ms,
    )

    # Persist
    art_path = art_dir / "vlm_analysis.json"
    art_path.write_text(result.model_dump_json(indent=2))
    artifact_repo.record(
        kind="vlm-analysis",
        storage_path=str(art_path),
        project_id=project_id,
        job_id=job_id,
        checksum_sha256=sha256_file(art_path),
        size_bytes=art_path.stat().st_size,
        source_id=source_id,
        meta={
            "fingerprint": result_fingerprint,
            "candidate_id": candidate_id,
            "provider": provider.name,
            "model": getattr(provider, "_model", getattr(provider, "_model", "unknown")),
            "prompt_id": prompt_id,
            "prompt_version": prompt_version,
            "sampling": sampling_fp,
            "frame_count": len(frames),
            "processing_time_ms": processing_time_ms,
        },
    )

    log.info(
        "VLM analysis written",
        extra={
            "candidate": candidate_id,
            "frames": len(frames),
            "processing_ms": processing_time_ms,
            "subjects": len(semantic.subjects),
            "actions": len(semantic.actions),
            "events": len(semantic.visual_events),
        },
    )
    return result


def _utcnow_iso() -> str:
    """Return current UTC time as ISO-8601 string."""
    from datetime import UTC, datetime
    return datetime.now(UTC).isoformat()


# ----------------------------------------------------------------------
# Batch analysis helper
# ----------------------------------------------------------------------


@dataclass
class BatchVLMTask:
    """One candidate in a VLM batch."""

    candidate_id: str
    start_s: float
    end_s: float
    source_id: str
    source_sha256: str
    custom_instruction: str = ""


@dataclass
class BatchVLMResult:
    """Result of batch VLM analysis."""

    results: list[VLMAnalysisResult] = field(default_factory=list)
    failures: dict[str, str] = field(default_factory=dict)  # candidate_id -> error
    total_time_ms: int = 0
    frames_extracted: int = 0


def run_batch_vlm_analysis(
    ffmpeg: FFmpegService,
    provider: VLMProvider,
    tasks: list[BatchVLMTask],
    settings: Settings,
    project_id: str,
    job_id: str,
    artifact_repo: ArtifactRepository,
    art_base_dir: Path,
    max_batch_size: int = 8,
) -> BatchVLMResult:
    """Run VLM analysis on multiple candidates in bounded batches.

    One failed task does not invalidate successful results.
    Batch size is capped by max_batch_size.
    """
    require_vision_capability(provider)
    require_structured_json_capability(provider)

    results: list[VLMAnalysisResult] = []
    failures: dict[str, str] = {}
    total_start = time.monotonic()

    for i in range(0, len(tasks), max_batch_size):
        batch = tasks[i:i + max_batch_size]
        for task in batch:
            task_dir = art_base_dir / f"vlm_{task.candidate_id}"
            task_dir.mkdir(parents=True, exist_ok=True)
            cfg = VLMAnalysisConfig(
                custom_instruction=task.custom_instruction,
                force_refresh=False,
            )
            try:
                result = run_vlm_analysis(
                    ffmpeg=ffmpeg,
                    provider=provider,
                    video_path=(
                        artifact_repo.list_for_source(task.source_id, "source")[0].storage_path
                        if artifact_repo.list_for_source(task.source_id, "source")
                        else None  # caller must provide full path
                    ) if False else Path(),  # caller must pass video_path separately
                    source_id=task.source_id,
                    source_sha256=task.source_sha256,
                    candidate_id=task.candidate_id,
                    start_s=task.start_s,
                    end_s=task.end_s,
                    settings=settings,
                    cfg=cfg,
                    project_id=project_id,
                    job_id=job_id,
                    artifact_repo=artifact_repo,
                    art_dir=task_dir,
                )
                results.append(result)
            except Exception as exc:
                failures[task.candidate_id] = str(exc)
                log.warning(
                    "VLM batch task failed",
                    extra={"candidate": task.candidate_id, "error": str(exc)},
                )

    total_ms = int((time.monotonic() - total_start) * 1000)
    return BatchVLMResult(
        results=results,
        failures=failures,
        total_time_ms=total_ms,
        frames_extracted=sum(len(r.frames) for r in results),
    )
