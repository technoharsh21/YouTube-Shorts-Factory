"""Routed VLM analysis using AIRouter (Phase 13).

Wraps run_vlm_analysis with router integration:
- Routes VISION_SEMANTIC_ANALYSIS tasks through AIRouter
- Handles fallback chains
- Records health, telemetry, provenance
- Preserves all validation semantics from service.py
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..ai.router import AIRouter, classify_error, sanitize_error
from ..ai.routing import AITask
from ..config import Settings
from ..db.repos import ArtifactRepository
from ..logging_setup import get_logger
from .model import VLMAnalysisResult
from .providers import VLMProvider, VLMProviderError
from .service import VLMAnalysisConfig, VLMError, run_vlm_analysis

log = get_logger("vlm.routed_service")


def run_vlm_analysis_routed(
    router: AIRouter,
    *,
    ffmpeg: Any,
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
    """Run VLM analysis using router-selected provider with fallback chains.

    Phase 13 replacement for run_vlm_analysis that uses AIRouter.
    """
    # Route the task
    routing_result = router.route(AITask.VISION_SEMANTIC_ANALYSIS)
    primary = routing_result.selected
    fallback_chain = routing_result.fallback_chain

    # Build all providers in order
    all_providers: list[tuple[str, str]] = []
    all_providers.append((primary.provider, primary.model))
    for fb in fallback_chain:
        all_providers.append((fb.provider, fb.model))

    last_error: str | None = None

    for prov_name, _prov_model in all_providers:
        vlm = router._registry.vlm_providers.get(prov_name)
        if vlm is None:
            last_error = f"provider {prov_name} not available"
            continue

        try:
            # Set the model on the provider if needed
            provider_for_call: VLMProvider = vlm

            # Call VLM analysis
            result = run_vlm_analysis(
                ffmpeg=ffmpeg,
                provider=provider_for_call,
                video_path=video_path,
                source_id=source_id,
                source_sha256=source_sha256,
                candidate_id=candidate_id,
                start_s=start_s,
                end_s=end_s,
                settings=settings,
                cfg=cfg,
                project_id=project_id,
                job_id=job_id,
                artifact_repo=artifact_repo,
                art_dir=art_dir,
                prompt_id=prompt_id,
                prompt_version=prompt_version,
            )

            router.record_success(prov_name)
            return result

        except VLMProviderError as exc:
            category = classify_error(exc)
            router.record_failure(prov_name, category)
            sanitized = sanitize_error(str(exc))
            last_error = f"{prov_name}: {sanitized}"
            log.warning("vlm provider call failed", extra={
                "context": {
                    "provider": prov_name,
                    "category": category.value,
                    "error": sanitized,
                }})

            if not router.should_fallback(category):
                break  # Permanent failure, don't fallback

        except VLMError as exc:
            last_error = f"{prov_name}: {exc}"
            log.warning("vlm analysis failed", extra={
                "context": {
                    "provider": prov_name,
                    "error": str(exc),
                }})
            # VLMError is business-level, don't fallback for these

    # All providers failed
    raise VLMError(
        f"all VLM providers failed for {candidate_id}: {last_error}"
    )
