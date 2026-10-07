"""Offline AI job runner for Computer A.

Phase 10 — ADR-022.

Registered job types:
  ai.export  — assemble ai_job package
  ai.import  — validate + apply ai_result package

Both run as bounded single-attempt jobs (max_attempts=1). The queue provides
crash recovery via its normal stale-job requeue mechanism.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import TYPE_CHECKING

from ..jobs.runner import PipelineRunner
from ..logging_setup import get_logger

if TYPE_CHECKING:
    from ..db.database import Database
    from ..jobs.queue import JobQueue
    from ..models import Job
    from ..storage.layout import StorageLayout

log = get_logger("offline.runner")


class OfflineRunner(PipelineRunner):
    """Runs ``ai.export`` and ``ai.import`` jobs on Computer A."""

    def __init__(self, db: Database, storage: StorageLayout) -> None:
        self._db = db
        self._storage = storage

    async def run(self, job: Job, queue: JobQueue) -> None:
        if job.type == "ai.export":
            await asyncio.to_thread(self._handle_export, job, queue)
        elif job.type == "ai.import":
            await asyncio.to_thread(self._handle_import, job, queue)
        else:
            queue.fail(job.id, f"no offline handler for job type: {job.type}")

    # ------------------------------------------------------------------
    # Export handler
    # ------------------------------------------------------------------

    def _handle_export(self, job: Job, queue: JobQueue) -> None:
        from ..ai.registry import EVALUATE_PROMPT_PATH, NARRATE_PROMPT_PATH, load_prompt
        from ..candidates.model import Candidate
        from ..candidates.requirements import ShortRequirements
        from ..db.repos import (
            ArtifactRepository,
            CandidateRepository,
            CandidateRunRepository,
            SourceVideoRepository,
        )
        from ..media.hashing import sha256_file
        from ..offline.model import OfflineJobRepository
        from ..offline.package import Capability, ProviderInfo, create_ai_job_package

        offline_job_id: str = job.input.get("offline_job_id", "")
        if not offline_job_id:
            queue.fail(job.id, "missing offline_job_id in ai.export input")
            return

        repo = OfflineJobRepository(self._db)
        row = repo.get(offline_job_id)
        if row is None:
            queue.fail(job.id, f"offline job {offline_job_id} not found")
            return

        candidates_repo = CandidateRepository(self._db)
        runs_repo = CandidateRunRepository(self._db)
        sources_repo = SourceVideoRepository(self._db)
        artifacts_repo = ArtifactRepository(self._db)

        candidates = candidates_repo.list_for_run(row["run_id"])
        if not candidates:
            queue.fail(job.id, f"no candidates for run {row['run_id']}")
            return

        source = sources_repo.get(candidates[0].source_id)
        if source is None:
            queue.fail(job.id, f"source {candidates[0].source_id} not found")
            return

        transcript_artifact = artifacts_repo.latest_for_source(source.id, "transcript")
        scenes_artifact = artifacts_repo.latest_for_source(source.id, "scenes")
        if transcript_artifact is None or scenes_artifact is None:
            queue.fail(job.id, "transcript or scenes artifact missing")
            return

        run = runs_repo.get(row["run_id"])
        if run is None:
            queue.fail(job.id, f"run {row['run_id']} not found")
            return

        req_dict = json.loads(run["requirements_json"])
        ShortRequirements.model_validate(req_dict)

        job_type = row["job_type"]
        prompt_path = EVALUATE_PROMPT_PATH if job_type == "evaluate" else NARRATE_PROMPT_PATH
        try:
            prompt_spec = load_prompt(prompt_path)
        except Exception as exc:
            queue.fail(job.id, f"prompt load failed: {exc}")
            return

        provider_info: ProviderInfo | None = None
        if row["provider"] and row["provider"] != "none":
            caps = [Capability.TEXT_ONLY, Capability.STRUCTURED_JSON]
            if job_type == "narrate":
                caps.append(Capability.NARRATION)
            provider_info = ProviderInfo(
                provider=row["provider"],
                model=row["model"],
                capabilities=tuple(caps),
                base_url="",
            )

        candidate_objs: list[Candidate] = [
            Candidate(
                candidate_id=c.candidate_id,
                run_id=c.run_id,
                project_id=c.project_id,
                source_id=c.source_id,
                source_sha256=c.source_sha256,
                start_s=c.start_s,
                end_s=c.end_s,
                duration_s=c.duration_s,
                transcript_segment_ids=c.transcript_segment_ids,
                scene_ids=c.scene_ids,
                text=c.text,
                status=c.status,
                created_at=c.created_at,
            )
            for c in candidates
        ]

        project_paths = self._storage.project_paths(row["project_id"])
        project_paths.ai_jobs.mkdir(parents=True, exist_ok=True)

        try:
            zip_path, manifest = create_ai_job_package(
                output_dir=project_paths.ai_jobs,
                job_id=offline_job_id,
                project_id=row["project_id"],
                source_sha256=source.sha256 or "",
                prompt_id=prompt_spec.id,
                prompt_version=prompt_spec.version,
                required_stage=job_type,
                provider=provider_info,
                request_data={
                    "payload": row["job_type"],
                    "run_id": row["run_id"],
                    "candidate_count": len(candidate_objs),
                },
                requirements_data=req_dict,
                source_data={
                    "source_id": source.id,
                    "source_sha256": source.sha256 or "",
                    "filename": source.filename,
                },
                transcript_data=json.loads(
                    Path(transcript_artifact.storage_path).read_text()),
                scenes_data=json.loads(
                    Path(scenes_artifact.storage_path).read_text()),
                candidates_data={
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
                        for c in candidates
                    ]
                },
                frame_paths={},
                package_id=offline_job_id,
            )
        except Exception as exc:
            log.exception("export package creation failed")
            queue.fail(job.id, f"package creation failed: {exc}")
            return

        pkg_sha256 = sha256_file(zip_path)
        repo.set_status(
            offline_job_id,
            "exported",
            package_path=str(zip_path),
            package_sha256=pkg_sha256,
        )
        queue.complete(job.id, {
            "offline_job_id": offline_job_id,
            "package_path": str(zip_path),
            "package_sha256": pkg_sha256,
            "package_size": zip_path.stat().st_size,
            "candidate_count": len(candidates),
        })

    # ------------------------------------------------------------------
    # Import handler
    # ------------------------------------------------------------------

    def _handle_import(self, job: Job, queue: JobQueue) -> None:
        from ..api.offline_routes import OfflineService
        from ..config import get_settings
        from ..offline.model import OfflineJobRepository

        offline_job_id: str = job.input.get("offline_job_id", "")
        result_package_path: str = job.input.get("result_package_path", "")
        if not offline_job_id:
            queue.fail(job.id, "missing offline_job_id in ai.import input")
            return
        if not result_package_path:
            queue.fail(job.id, "missing result_package_path")
            return

        pkg_path = Path(result_package_path)
        if not pkg_path.is_file():
            queue.fail(job.id, f"result package not found: {result_package_path}")
            return

        repo = OfflineJobRepository(self._db)
        row = repo.get(offline_job_id)
        if row is None:
            queue.fail(job.id, f"offline job {offline_job_id} not found")
            return

        if row["status"] == "imported":
            queue.complete(job.id, {
                "offline_job_id": offline_job_id,
                "skipped": True,
                "already_imported": True,
            })
            return

        svc = OfflineService(
            db=self._db,
            queue=queue,
            storage=self._storage,
            settings=get_settings(),
        )

        try:
            result = svc.do_import(offline_job_id, result_package_path)
        except Exception as exc:
            log.exception("import failed")
            queue.fail(job.id, f"import failed: {exc}")
            return

        if result.get("success"):
            queue.complete(job.id, {
                "offline_job_id": offline_job_id,
                "candidates_updated": result.get("candidates_updated", 0),
                "narrations_created": result.get("narration_scripts_created", 0),
            })
        else:
            errors = result.get("validation_errors", [])
            queue.fail(job.id, "; ".join(errors[:2])[:200])
