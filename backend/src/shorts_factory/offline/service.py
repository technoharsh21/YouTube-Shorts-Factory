"""Offline AI service — export and import on Computer A.

Phase 10 — ADR-022.

Export: assemble compact AI job package (never the source video).
Import: validate + apply AI result into the candidate pipeline.

Security model
~~~~~~~~~~~~~~
All import validation (18 defenses + source fingerprint binding) runs
BEFORE any state is mutated. The import is transactional: on failure, no
candidate state is changed, no narration is seeded, no provenance is written.

Source fingerprint binding
~~~~~~~~~~~~~~~~~~~~~~~~~~
A result generated for source A must NEVER be importable into source B.
The result package carries source_sha256 + job_id + project_id + candidate_ids
+ prompt_version + provider/model metadata. Import verifies every field
against the local offline_job row. Mismatch → reject. No override offered.

Reuse
~~~~~
Does NOT duplicate AI logic — calls the existing evaluation pipeline
components (build_batch_payload, evaluate_batch) and narration pipeline
(narration/generate.py) through the standard repository paths.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..ai.evaluation import build_batch_payload
from ..ai.registry import PromptError, PromptSpec
from ..candidates.model import Candidate
from ..candidates.requirements import ShortRequirements
from ..logging_setup import get_logger
from ..media.hashing import sha256_file, stable_fingerprint
from .package import (
    PACKAGE_SCHEMA_VERSION,
    Capability,
    PackageManifest,
    PackageStatus,
    ProviderInfo,
    ZipSecurityError,
    create_ai_job_package,
    extract_package,
    utcnow_iso,
    validate_zip_safety,
    verify_zip_contents,
)

log = get_logger("offline")


# ------------------------------------------------------------------
# Limits (configurable via Settings)
# ------------------------------------------------------------------

MAX_FRAME_COUNT = 50
MAX_FRAME_DIMENSION = 1920
MAX_FRAME_BYTES = 2 * 1024 * 1024   # 2 MB per frame
MAX_TOTAL_FRAME_BYTES = 100 * 1024 * 1024  # 100 MB total frames

# ------------------------------------------------------------------
# Exceptions
# ------------------------------------------------------------------

class OfflineError(Exception):
    """Base for offline workflow errors."""
    pass


class OfflineImportError(OfflineError):
    """Validation failure on import."""
    pass


class PromptUnavailableError(OfflineError):
    """Required prompt version not available."""
    pass


class CapabilityError(OfflineError):
    """Provider doesn't support required capability."""
    pass


class SourceFingerprintMismatch(OfflineImportError):
    """Result package source fingerprint doesn't match local job."""
    pass


# ------------------------------------------------------------------
# Re-export enums for consumers
# ----------------------------------------------------------------__

__all__ = [
    "OfflineError", "OfflineImportError",
    "PromptUnavailableError", "CapabilityError",
    "SourceFingerprintMismatch",
    "PackageStatus", "ProviderInfo", "Capability",
    "PACKAGE_SCHEMA_VERSION",
]


# ------------------------------------------------------------------
# Export
# ------------------------------------------------------------------

@dataclass
class ExportContext:
    """Everything needed to assemble an ai_job package."""
    project_id: str
    source_id: str
    source_sha256: str
    run_id: str
    job_id: str
    prompt_id: str
    prompt_version: int
    required_stage: str          # "evaluate" | "narrate"
    provider: ProviderInfo | None
    requirements: ShortRequirements
    candidates: list[Candidate]
    transcript_artifact_path: Path
    scenes_artifact_path: Path
    frame_paths: dict[str, Path]  # relative_name -> absolute_path
    output_dir: Path
    package_id: str = ""
    job_type: str = "evaluate"


def export_offline_job(ctx: ExportContext) -> dict[str, Any]:
    """Assemble and write the ai_job ZIP package.

    Returns the serialized offline_job row and the package path.
    """

    # Load prompt to verify availability
    _verify_prompt(ctx.prompt_id, ctx.prompt_version)

    # Build request payload
    request_data = build_batch_payload(
        candidates=ctx.candidates,
        requirements=ctx.requirements,
    )

    requirements_data = ctx.requirements.model_dump(mode="json")
    source_data = {
        "source_id": ctx.source_id,
        "source_sha256": ctx.source_sha256,
    }

    # Load transcript + scenes from artifacts
    transcript_data = json.loads(ctx.transcript_artifact_path.read_text())
    scenes_data = json.loads(ctx.scenes_artifact_path.read_text())

    # Candidates compact form
    candidates_data = {
        "candidates": [
            {
                "candidate_id": c.candidate_id,
                "run_id": c.run_id,
                "project_id": c.project_id,
                "source_id": c.source_id,
                "source_sha256": c.source_sha256,
                "start_s": c.start_s,
                "end_s": c.end_s,
                "duration_s": c.duration_s,
                "transcript_segment_ids": c.transcript_segment_ids,
                "scene_ids": c.scene_ids,
                "text": c.text,
            }
            for c in ctx.candidates
        ]
    }

    zip_path, manifest = create_ai_job_package(
        output_dir=ctx.output_dir,
        job_id=ctx.job_id,
        project_id=ctx.project_id,
        source_sha256=ctx.source_sha256,
        prompt_id=ctx.prompt_id,
        prompt_version=ctx.prompt_version,
        required_stage=ctx.required_stage,
        provider=ctx.provider,
        request_data={"payload": request_data},
        requirements_data=requirements_data,
        source_data=source_data,
        transcript_data=transcript_data,
        scenes_data=scenes_data,
        candidates_data=candidates_data,
        frame_paths=ctx.frame_paths,
        package_id=ctx.package_id,
    )

    pkg_sha256 = sha256_file(zip_path)
    return {
        "package_path": str(zip_path),
        "package_sha256": pkg_sha256,
        "package_size": zip_path.stat().st_size,
        "manifest": manifest.to_dict(),
        "candidate_count": len(ctx.candidates),
    }


# ------------------------------------------------------------------
# Import
# ------------------------------------------------------------------

@dataclass
class ImportContext:
    """Everything needed to validate and import an ai_result package."""
    offline_job_row: dict[str, Any]
    result_zip_path: Path
    output_dir: Path   # project.ai_results dir


@dataclass
class ImportResult:
    """Outcome of a result package import."""
    success: bool
    offline_job_id: str
    package_id: str
    candidates_updated: int = 0
    narration_scripts_created: int = 0
    provenance: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    validation_errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _verify_prompt(prompt_id: str, version: int) -> PromptSpec:
    """Load the prompt. Fail clearly if version unavailable."""
    try:
        from ..ai.registry import load_prompt
        spec = load_prompt(prompt_id)
        if spec.version != version:
            raise PromptUnavailableError(
                f"prompt {prompt_id!r} version {version} required, "
                f"but Computer B has version {spec.version}. "
                "FAIL — do not silently substitute."
            )
        return spec
    except PromptError as exc:
        raise PromptUnavailableError(
            f"prompt {prompt_id!r} v{version} not found: {exc}"
        ) from exc


def _verify_capabilities(
    provider: ProviderInfo | None,
    required: set[Capability],
) -> None:
    """Verify the declared provider supports the required capabilities."""
    if provider is None:
        if required - {Capability.TEXT_ONLY, Capability.STRUCTURED_JSON}:
            raise CapabilityError(
                "no provider declared but task requires capabilities: "
                f"{required - {Capability.TEXT_ONLY, Capability.STRUCTURED_JSON}}"
            )
        return
    if not required.issubset(set(provider.capabilities)):
        missing = required - set(provider.capabilities)
        raise CapabilityError(
            f"provider {provider.provider}/{provider.model} does not support "
            f"required capabilities: {missing}. Do not silently downgrade."
        )


def import_offline_result(ctx: ImportContext) -> ImportResult:
    """Validate + apply an ai_result package.

    Fully transactional: on any validation failure, no state is mutated.
    """
    row = ctx.offline_job_row
    result = ImportResult(
        success=False,
        offline_job_id=row["id"],
        package_id="",
    )

    tmp_dir: Path | None = None
    try:
        # ---- DEFENSES 1-9: ZIP structure + safety ----
        try:
            zip_path = ctx.result_zip_path.resolve()
            file_entries = validate_zip_safety(zip_path)
        except ZipSecurityError as exc:
            result.validation_errors.append(f"ZIP security failure: {exc}")
            log.error("import rejected: ZIP security failure",
                      extra={"job_id": row["id"], "reason": str(exc)})
            return result

        # ---- DEFENSE 11: manifest schema ----
        try:
            import zipfile
            with zipfile.ZipFile(zip_path, "r") as zf:
                manifest_raw = zf.read("manifest.json")
            manifest_data = json.loads(manifest_raw)
            manifest = PackageManifest.from_dict(manifest_data)
        except Exception as exc:
            result.validation_errors.append(f"manifest parse failure: {exc}")
            log.error("import rejected: manifest parse", extra={"job_id": row["id"]})
            return result

        result.package_id = manifest.package_id

        # ---- DEFENSE 14: package type ----
        if manifest.package_type != "ai_result":
            result.validation_errors.append(
                f"wrong package type: {manifest.package_type!r}, expected 'ai_result'"
            )
            return result

        # ---- DEFENSE 13: job ID ----
        if manifest.job_id != row["id"]:
            result.validation_errors.append(
                f"job ID mismatch: {manifest.job_id!r} != {row['id']!r}"
            )
            return result

        # ---- DEFENSE 12: source fingerprint binding ----
        # The result must be for the same source/job/candidates as the request
        binding = manifest.source_fingerprint_components()
        local_binding = {
            "source_sha256": row["source_sha256"],
            "job_id": row["id"],
            "project_id": row["project_id"],
            "prompt_id": row["prompt_id"],
            "prompt_version": row["prompt_version"],
            "provider": {
                "provider": row["provider"],
                "model": row["model"],
            },
        }
        if binding != local_binding:
            result.validation_errors.append(
                f"source fingerprint mismatch — result was generated for a "
                f"different source or configuration. Rejecting. "
                f"(result binding: {binding}, local: {local_binding})"
            )
            log.error("import rejected: source fingerprint mismatch",
                      extra={"job_id": row["id"], "binding": binding,
                             "local": local_binding})
            return result

        # ---- DEFENSE 10: verify file checksums ----
        try:
            verified_entries = verify_zip_contents(zip_path, file_entries)
        except ZipSecurityError as exc:
            result.validation_errors.append(f"checksum mismatch: {exc}")
            return result

        # ---- DEFENSE 15: required files ----
        required_files = frozenset({
            "manifest.json", "result.json", "evaluations.json",
            "selected_moments.json", "narration_scripts.json", "provenance.json",
        })
        actual_files = {e.path for e in verified_entries}
        missing = required_files - actual_files
        if missing:
            result.validation_errors.append(f"missing required files: {sorted(missing)}")
            return result

        # ---- DEFENSE 6: no unexpected files ----
        unexpected = actual_files - required_files
        if unexpected:
            result.warnings.append(f"unexpected files (ignored): {sorted(unexpected)}")

        # ---- DEFENSE 17: extract to confined tmp dir ----
        tmp_dir = Path(tempfile.mkdtemp(prefix="offline_import_"))
        try:
            extracted = extract_package(
                zip_path, required_files, tmp_dir
            )
        except ZipSecurityError as exc:
            result.validation_errors.append(f"extraction failure: {exc}")
            return result

        # ---- Load and validate result content ----
        result_data = json.loads(extracted["result.json"].read_text())
        evaluations_data = json.loads(extracted["evaluations.json"].read_text())
        json.loads(extracted["selected_moments.json"].read_text())  # validate well-formed
        narration_data = json.loads(extracted["narration_scripts.json"].read_text())
        provenance_data = json.loads(extracted["provenance.json"].read_text())

        # ---- Validate evaluations schema ----
        eval_errors = _validate_evaluations(
            evaluations_data, row["candidate_ids"]
        )
        if eval_errors:
            result.validation_errors.extend(eval_errors)
            return result

        # ---- Validate narration scripts ----
        narr_errors = _validate_narration_scripts(narration_data, row["candidate_ids"])
        if narr_errors:
            result.validation_errors.extend(narr_errors)
            return result

        # ---- Prompt availability ----
        try:
            _verify_prompt(manifest.prompt_id, manifest.prompt_version)
        except PromptUnavailableError as exc:
            result.validation_errors.append(str(exc))
            return result

        # ---- Capability verification ----
        required_caps = {Capability.TEXT_ONLY, Capability.STRUCTURED_JSON}
        if narration_data.get("scripts"):
            required_caps.add(Capability.NARRATION)
        try:
            _verify_capabilities(manifest.provider, required_caps)
        except CapabilityError as exc:
            result.validation_errors.append(str(exc))
            return result

        # ---- DEFENSE 18: atomic commit — all validation passed ----
        result.provenance = _build_import_provenance(
            manifest=manifest,
            evaluations_data=evaluations_data,
            narration_data=narration_data,
            provenance_data=provenance_data,
            result_fingerprint=stable_fingerprint(result_data),
        )
        result.success = True
        result.candidates_updated = len(evaluations_data.get("evaluations", []))
        result.narration_scripts_created = len(narration_data.get("scripts", []))
        log.info("offline result validated",
                extra={"job_id": row["id"],
                       "candidates": result.candidates_updated,
                       "narrations": result.narration_scripts_created})

        return result

    except Exception as exc:
        log.exception("import unexpected error",
                     extra={"job_id": row["id"]})
        result.validation_errors.append(f"unexpected error: {type(exc).__name__}: {exc}")
        return result
    finally:
        if tmp_dir:
            shutil.rmtree(tmp_dir, ignore_errors=True)


# ------------------------------------------------------------------
# Validation helpers
# ------------------------------------------------------------------

def _validate_evaluations(
    data: dict[str, Any],
    expected_candidate_ids: list[str],
) -> list[str]:
    """Validate evaluations JSON structure and candidate membership."""
    errors: list[str] = []
    expected = set(expected_candidate_ids)

    if not isinstance(data, dict):
        return ["evaluations must be a JSON object"]

    evaluations = data.get("evaluations", [])
    if not isinstance(evaluations, list):
        return ["evaluations must be a list"]

    if not evaluations:
        return ["evaluations list is empty"]

    returned_ids: set[str] = set()
    for i, ev in enumerate(evaluations):
        if not isinstance(ev, dict):
            errors.append(f"evaluation[{i}] is not an object")
            continue
        cid = ev.get("candidate_id", "")
        if not cid:
            errors.append(f"evaluation[{i}] missing candidate_id")
            continue
        if cid not in expected:
            errors.append(
                f"evaluation[{i}] candidate_id {cid!r} not in the export "
                f"(expected one of {sorted(expected)})"
            )
        if cid in returned_ids:
            errors.append(f"duplicate candidate_id in evaluations: {cid!r}")
        returned_ids.add(cid)

    # Check required fields per evaluation
    required_fields = {"candidate_id", "reasoning", "recommendation"}
    for i, ev in enumerate(evaluations):
        if not isinstance(ev, dict):
            continue  # already flagged above as "not an object"
        for req_field in required_fields:
            if req_field not in ev:
                errors.append(
                    f"evaluation[{i}] missing required field: {req_field}"
                )

    return errors


def _validate_narration_scripts(
    data: dict[str, Any],
    expected_candidate_ids: list[str],
) -> list[str]:
    """Validate narration scripts JSON structure."""
    errors: list[str] = []
    expected = set(expected_candidate_ids)

    if not isinstance(data, dict):
        return ["narration_scripts must be a JSON object"]

    scripts = data.get("scripts", [])
    if not isinstance(scripts, list):
        return ["scripts must be a list"]

    returned_cids: set[str] = set()
    for i, script in enumerate(scripts):
        if not isinstance(script, dict):
            errors.append(f"script[{i}] is not an object")
            continue
        cid = script.get("candidate_id", "")
        if cid and cid not in expected:
            errors.append(
                f"script[{i}] candidate_id {cid!r} not in the export"
            )
        if cid in returned_cids:
            errors.append(f"duplicate candidate_id in scripts: {cid!r}")
        returned_cids.add(cid)

        # Check segments
        segments = script.get("segments", [])
        if not isinstance(segments, list):
            errors.append(f"script[{i}] segments must be a list")
            continue
        for j, seg in enumerate(segments):
            if not isinstance(seg, dict):
                errors.append(f"script[{i}].segments[{j}] not an object")
                continue
            if not seg.get("text"):
                errors.append(
                    f"script[{i}].segments[{j}] has empty text"
                )
            # No timestamps allowed — narration timing is deterministic
            if "start_s" in seg or "end_s" in seg:
                errors.append(
                    f"script[{i}].segments[{j}] contains timestamps — "
                    "AI must NOT invent source timestamps"
                )

    return errors


def _build_import_provenance(
    manifest: PackageManifest,
    evaluations_data: dict[str, Any],
    narration_data: dict[str, Any],
    provenance_data: dict[str, Any],
    result_fingerprint: str,
) -> dict[str, Any]:
    """Build the offline provenance record for the import."""
    return {
        "offline_job_id": manifest.job_id,
        "package_id": manifest.package_id,
        "package_sha256": manifest.source_package_sha256,
        "result_fingerprint": result_fingerprint,
        "source_sha256": manifest.source_sha256,
        "provider": (
            {"provider": manifest.provider.provider, "model": manifest.provider.model}
            if manifest.provider else None
        ),
        "prompt_id": manifest.prompt_id,
        "prompt_version": manifest.prompt_version,
        "exported_at": provenance_data.get("exported_at", manifest.created_at),
        "imported_at": utcnow_iso(),
        "processing_status": provenance_data.get("processing_status", "completed"),
        "evaluation_count": len(evaluations_data.get("evaluations", [])),
        "narration_count": len(narration_data.get("scripts", [])),
    }


# ------------------------------------------------------------------
# Manifest inspection
# ------------------------------------------------------------------

def inspect_package(zip_path: Path) -> dict[str, Any]:
    """Read and return the package manifest + file summary. Safe read-only."""
    zip_path = zip_path.resolve()
    import zipfile

    # Validate structure (defenses 1-5, 7-9, 16)
    try:
        file_entries = validate_zip_safety(zip_path)
    except ZipSecurityError as exc:
        return {"error": f"ZIP validation failed: {exc}"}

    # Parse manifest
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            manifest_raw = zf.read("manifest.json")
        manifest_data = json.loads(manifest_raw)
        manifest = PackageManifest.from_dict(manifest_data)
    except Exception as exc:
        return {"error": f"manifest parse failed: {exc}"}

    return {
        "package_type": manifest.package_type,
        "schema_version": manifest.schema_version,
        "package_id": manifest.package_id,
        "job_id": manifest.job_id,
        "project_id": manifest.project_id,
        "source_sha256": manifest.source_sha256,
        "created_at": manifest.created_at,
        "app_version": manifest.app_version,
        "required_pipeline_stage": manifest.required_pipeline_stage,
        "prompt_id": manifest.prompt_id,
        "prompt_version": manifest.prompt_version,
        "provider": (
            {"provider": p.provider, "model": p.model,
             "capabilities": [c.value for c in p.capabilities]}
            if (p := manifest.provider) else None
        ),
        "file_count": len(manifest.files),
        "total_size": manifest.total_size,
        "files": [
            {"path": f.path, "size": f.size}
            for f in manifest.files
        ],
        "source_job_id": manifest.source_job_id,
        "source_package_sha256": manifest.source_package_sha256,
        "file_entries_verified": len(file_entries),
        "archive_valid": True,
    }
