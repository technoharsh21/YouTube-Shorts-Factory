"""Offline AI workflow API routes (Phase 10, ADR-022).

Routes for Computer A only (export/import/status). No network between A and B.
Computer B uses the standalone ssf-ai-worker CLI instead.

Job types registered with the queue:
  ai.export  — assemble ai_job package
  ai.import  — validate + apply ai_result package

State transitions are handled by the worker handlers. The API routes only
orchestrate the DB rows; the worker does the actual work.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, HTTPException, status

from ..config import Settings
from ..db.database import Database
from ..db.repos import (
    ArtifactRepository,
    CandidateRepository,
    CandidateRunRepository,
    SourceVideoRepository,
)
from ..jobs.queue import JobQueue
from ..storage.layout import StorageLayout

if TYPE_CHECKING:
    from ..offline.model import OfflineJobRepository
    from ..offline.service import ImportContext, ImportResult

from .schemas import (
    OfflineExportRequest,
    OfflineExportResponse,
    OfflineImportRequest,
    OfflineImportResponse,
    OfflineJobResponse,
    OfflinePackageInspectResponse,
)

_offline_service: OfflineService | None = None


class OfflineService:
    """API-side orchestration for the offline workflow."""

    def __init__(
        self,
        db: Database,
        queue: JobQueue,
        storage: StorageLayout,
        settings: Settings,
    ) -> None:
        self.db = db
        self.queue = queue
        self.storage = storage
        self.settings = settings
        self.jobs = _OfflineJobRepoWrapper(db)
        self.candidates = CandidateRepository(db)
        self.runs = CandidateRunRepository(db)
        self.sources = SourceVideoRepository(db)
        self.artifacts = ArtifactRepository(db)

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------
    def request_export(self, project_id: str,
                      body: OfflineExportRequest) -> dict[str, Any]:
        """Create offline_job row + enqueue ai.export job."""
        from ..offline.model import _build_fingerprint

        # Verify run belongs to project
        run = self.runs.get(body.run_id)
        if run is None:
            raise ValueError(f"candidate run {body.run_id} not found")
        if run["project_id"] != project_id:
            raise ValueError("run does not belong to this project")

        # Get candidates for this run
        cids = [c.candidate_id for c in self.candidates.list_for_run(body.run_id)]
        if not cids:
            raise ValueError("no candidates in this run")

        source_sha256 = run["source_sha256"]
        prompt_id, prompt_version = _resolve_prompt(body.job_type)

        # Check for existing non-terminal export for same fingerprint
        fp = _build_fingerprint(
            project_id=project_id,
            run_id=body.run_id,
            source_sha256=source_sha256,
            job_type=body.job_type,
            prompt_id=prompt_id,
            prompt_version=prompt_version,
        )
        existing = self.jobs.get_by_fingerprint(fp)
        if existing:
            if existing["status"] in ("created", "exported", "processing",
                                       "result_ready"):
                # Return existing — idempotent
                return self._build_export_response(existing)
            # Failed row — allow re-export
            job = existing
        else:
            # Create new row
            job = self.jobs.create(
                project_id=project_id,
                run_id=body.run_id,
                source_sha256=source_sha256,
                job_type=body.job_type,
                prompt_id=prompt_id,
                prompt_version=prompt_version,
                provider=body.provider or "none",
                model=body.model,
                candidate_ids=cids,
                request_summary={
                    "run_id": body.run_id,
                    "candidate_count": len(cids),
                    "job_type": body.job_type,
                },
            )

        # Enqueue the export job
        import contextlib as _ctx
        with _ctx.suppress(ValueError):
            self.queue.enqueue(
                "ai.export",
                {"offline_job_id": job["id"]},
                project_id=project_id,
                idempotency_key=f"offline:export:{job['id']}",
                max_attempts=1,
            )

        return self._build_export_response(self.jobs.get(job["id"]))

    def _build_export_response(self, job: dict[str, Any]) -> dict[str, Any]:
        return {
            "offline_job_id": job["id"],
            "package_id": job.get("package_path", "").split("/")[-1].replace(
                "ai_job_", "").replace(".zip", "") if job.get("package_path") else "",
            "package_path": job.get("package_path", ""),
            "package_sha256": job.get("package_sha256", ""),
            "package_size": 0,
            "candidate_count": len(job.get("candidate_ids", [])),
            "manifest": {},
        }

    # ------------------------------------------------------------------
    # Import
    # ------------------------------------------------------------------
    def request_import(self, project_id: str,
                       body: OfflineImportRequest) -> dict[str, Any]:
        """Enqueue ai.import job for a result package path."""
        # Verify job belongs to project
        job = self.jobs.get(body.offline_job_id)
        if job is None:
            raise ValueError(f"offline job {body.offline_job_id} not found")
        if job["project_id"] != project_id:
            raise ValueError("job does not belong to this project")

        # Enqueue import job
        import contextlib as _ctx2
        with _ctx2.suppress(ValueError):
            self.queue.enqueue(
                "ai.import",
                {
                    "offline_job_id": body.offline_job_id,
                    "result_package_path": body.result_package_path,
                },
                project_id=project_id,
                idempotency_key=f"offline:import:{body.offline_job_id}",
                max_attempts=1,
            )

        updated = self.jobs.get(body.offline_job_id)
        return {
            "offline_job_id": body.offline_job_id,
            "status": updated["status"] if updated else job["status"],
        }

    def do_import(
        self,
        offline_job_id: str,
        result_package_path: str,
    ) -> dict[str, Any]:
        """Execute the import: validate + apply results.

        Called from the worker handler. Fully validates before mutating state.
        """
        from ..offline.service import import_offline_result

        job = self.jobs.get(offline_job_id)
        if job is None:
            return {"success": False, "error": "job not found"}

        # Idempotency: if already imported, return success
        if job["status"] == "imported":
            return {
                "success": True,
                "offline_job_id": offline_job_id,
                "package_id": job.get("package_path", "").split("/")[-1],
                "candidates_updated": 0,
                "narration_scripts_created": 0,
                "provenance": job.get("provenance"),
                "validation_errors": [],
                "warnings": [],
            }

        pkg_path = Path(result_package_path)
        if not pkg_path.is_file():
            self.jobs.set_status(offline_job_id, "failed",
                                 failure_reason=f"result package not found: {result_package_path}",
                                 error_kind="file_not_found")
            return {"success": False, "error": f"package not found: {result_package_path}"}

        project_paths = self.storage.project_paths(job["project_id"])
        ctx = ImportContext(
            offline_job_row=job,
            result_zip_path=pkg_path,
            output_dir=project_paths.ai_results,
        )

        result = import_offline_result(ctx)

        if result.success:
            self.jobs.set_status(offline_job_id, "imported")
            self.jobs.set_result(
                offline_job_id,
                result={"evaluations": result.candidates_updated,
                        "narrations": result.narration_scripts_created},
                provenance=result.provenance,
            )
            # Persist evaluations into candidate rows
            self._apply_evaluations(job, ctx, result)
            return {
                "success": True,
                "offline_job_id": offline_job_id,
                "package_id": result.package_id,
                "candidates_updated": result.candidates_updated,
                "narration_scripts_created": result.narration_scripts_created,
                "provenance": result.provenance,
                "validation_errors": result.validation_errors,
                "warnings": result.warnings,
            }
        else:
            self.jobs.set_status(offline_job_id, "failed",
                                 failure_reason="; ".join(
                                     result.validation_errors[:3])[:300],
                                 error_kind="validation_failed")
            return {
                "success": False,
                "offline_job_id": offline_job_id,
                "validation_errors": result.validation_errors,
            }

    def _apply_evaluations(
        self,
        job: dict[str, Any],
        ctx: ImportContext,
        result: ImportResult,
    ) -> None:
        """Write validated evaluations into candidate ai_evaluation_json fields."""
        import json
        import zipfile

        # Load evaluations from the already-validated package
        try:
            with zipfile.ZipFile(ctx.result_zip_path, "r") as zf:
                evals_data = json.loads(zf.read("evaluations.json"))
        except Exception:
            return  # Already validated; skip gracefully

        evaluations = evals_data.get("evaluations", [])
        for ev_data in evaluations:
            cid = ev_data.get("candidate_id")
            if not cid:
                continue
            c = self.candidates.get(cid)
            if c is None:
                continue
            # Write evaluation (existing pipeline score/rank stages will pick it up)
            c.ai_evaluation = ev_data
            c.status = "evaluated"
            self.candidates.update(c)

    # ------------------------------------------------------------------
    # Status / listing
    # ------------------------------------------------------------------
    def get_job(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.get(job_id)
        if job is None:
            raise ValueError(f"offline job {job_id} not found")
        assert isinstance(job, dict)
        return job

    def list_jobs(self, project_id: str) -> list[dict[str, Any]]:
        rows = self.jobs.list_for_project(project_id)
        return list(rows)


# ------------------------------------------------------------------
# Simple offline job repo wrapper (mirrors external_job API)
# ------------------------------------------------------------------

class _OfflineJobRepoWrapper:
    def __init__(self, db: Database) -> None:
        self._repo = self._make_repo(db)

    @staticmethod
    def _make_repo(db: Database) -> OfflineJobRepository:
        from ..offline.model import OfflineJobRepository
        return OfflineJobRepository(db)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._repo, name)


# ------------------------------------------------------------------
# Settings injection
# ------------------------------------------------------------------

def init_offline_service(
    db: Database,
    queue: JobQueue,
    storage: StorageLayout,
    settings: Settings,
) -> None:
    global _offline_service
    _offline_service = OfflineService(db, queue, storage, settings)


def _svc() -> OfflineService:
    if _offline_service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="offline service not initialised")
    return _offline_service


# ------------------------------------------------------------------
# Prompt resolution
# ------------------------------------------------------------------

def _resolve_prompt(job_type: str) -> tuple[str, int]:
    if job_type == "evaluate":
        from ..ai.registry import EVALUATE_PROMPT_PATH, load_prompt
        spec = load_prompt(EVALUATE_PROMPT_PATH)
        return EVALUATE_PROMPT_PATH, spec.version
    elif job_type == "narrate":
        from ..ai.registry import NARRATE_PROMPT_PATH, load_prompt
        spec = load_prompt(NARRATE_PROMPT_PATH)
        return NARRATE_PROMPT_PATH, spec.version
    else:
        raise ValueError(f"unknown job_type: {job_type!r}")


# ---------------------------------------------------------------------------
# Route routers
# ---------------------------------------------------------------------------

_offline_projects = APIRouter(
    prefix="/projects/{project_id}/offline", tags=["offline"])


@_offline_projects.post("/export", response_model=OfflineExportResponse)
def offline_export(
    project_id: str,
    body: OfflineExportRequest,
) -> OfflineExportResponse:
    """Create + enqueue an offline AI export job."""
    svc = _svc()
    try:
        result = svc.request_export(project_id, body)
        return OfflineExportResponse(**result)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc)) from exc


@_offline_projects.post("/import", response_model=OfflineImportResponse)
def offline_import(
    project_id: str,
    body: OfflineImportRequest,
) -> OfflineImportResponse:
    """Enqueue import of an ai_result package."""
    svc = _svc()
    try:
        svc.request_import(project_id, body)
        # Return immediate acknowledgment; worker processes async
        return OfflineImportResponse(
            success=True,
            offline_job_id=body.offline_job_id,
            package_id="",
            candidates_updated=0,
            narration_scripts_created=0,
            provenance={},
            validation_errors=[],
            warnings=[],
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc)) from exc


@_offline_projects.get("/jobs", response_model=list[OfflineJobResponse])
def list_offline_jobs(project_id: str) -> list[OfflineJobResponse]:
    svc = _svc()
    jobs = svc.list_jobs(project_id)
    return [OfflineJobResponse(**j) for j in jobs]


@_offline_projects.get("/jobs/{offline_job_id}",
                        response_model=OfflineJobResponse)
def get_offline_job(project_id: str,
                    offline_job_id: str) -> OfflineJobResponse:
    svc = _svc()
    try:
        job = svc.get_job(offline_job_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc)) from exc
    if job["project_id"] != project_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="job not in this project")
    return OfflineJobResponse(**job)


_offline_pkgs = APIRouter(prefix="/offline/packages", tags=["offline"])


@_offline_pkgs.get("/inspect",
                   response_model=OfflinePackageInspectResponse)
def inspect_package(
    path: str,
) -> OfflinePackageInspectResponse:
    """Inspect a package manifest without importing it."""
    from ..offline.service import inspect_package as _inspect
    pkg_path = Path(path)
    if not pkg_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"package not found: {path}")
    result = _inspect(pkg_path)
    if "error" in result:
        return OfflinePackageInspectResponse(
            package_type="", schema_version=0, package_id="",
            job_id="", project_id="", source_sha256="", created_at="",
            app_version="", required_pipeline_stage="", prompt_id="",
            prompt_version=0, provider=None, file_count=0, total_size=0,
            files=[], archive_valid=False, error=result["error"])
    return OfflinePackageInspectResponse(
        **{k: v for k, v in result.items() if k != "error"},
        archive_valid=result.get("archive_valid", False))


__all__ = [
    "_offline_projects", "_offline_pkgs",
    "init_offline_service", "_svc",
]
