"""OpenShorts orchestration service (Phase 9 Part A, ADR-021).

Flow (spec: reuse the ONE durable queue — no second queue, no sync
provider work in the API request path):

    API  request_process() → validate + fingerprint (idempotency)
                           → external_job row → enqueue
                              ``external.openshorts.process``
    Worker handle_process() → submit (once; resume reuses the persisted
                              provider job id — never a duplicate submit)
                            → bounded poll (interval + overall max wait)
                            → download promptly (provider retention is
                              short by default) → validate → import via
                              SourceIngestor → completed

Failure semantics (spec §Failure semantics):
  * provider errors NEVER touch local shorts/sources — imports happen
    only after byte-level validation, into a fresh ingest path;
  * network/5xx → retryable: the job retries through the queue's bounded
    policy and RESUMES from the stored external job id;
  * provider rejection / needs_confirmation / max-wait exceeded →
    terminal ``failed`` with a sanitized reason;
  * user re-submit of a failed request rearms the same row (history and
    provenance preserved, no fingerprint collision).

Watermark/licensing rule: downloaded clips are imported byte-identical.
Nothing here strips watermarks, edits metadata, or alters content.
"""

from __future__ import annotations

import contextlib
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import Settings
from ..db.repos import SourceVideoRepository
from ..jobs.queue import JobQueue
from ..media.ffmpeg import FFmpegService
from ..media.hashing import sha256_file, stable_fingerprint
from ..media.ingest import DuplicateSourceError, SourceIngestor
from ..storage.layout import StorageLayout
from .client import (
    PROVIDER_MAX_FILE_BYTES,
    ClipInfo,
    ExternalStatus,
    OpenShortsClient,
    OpenShortsError,
)
from .model import (
    TERMINAL_EXTERNAL_STATUSES,
    ExternalJobRepository,
    serialize_external_job,
)

#: Import-time content rules for provider output (validated per clip).
ACCEPTED_CODECS = frozenset({"h264", "hevc", "av1"})
MAX_CLIP_DURATION_S = 600.0


class ExternalProviderDisabled(Exception):
    """The provider is not enabled/configured — callers map to 409."""


@dataclass
class OpenShortsService:
    """Everything the API and worker need for external processing.
    ``client`` is injected (HTTP impl in production, fake in tests)."""

    settings: Settings
    queue: JobQueue
    client: OpenShortsClient | None
    jobs: ExternalJobRepository
    sources: SourceVideoRepository
    ingestor: SourceIngestor
    media: FFmpegService
    storage: StorageLayout

    # ------------------------------------------------------------------
    # API-side entry points
    # ------------------------------------------------------------------

    def test_connection(self) -> dict[str, Any]:
        """Connectivity probe. Reports ONLY reachability + sanitized
        detail — base URL is echoed (user-configured, not secret), the API
        key never appears anywhere."""
        if not self.settings.openshorts_enabled or self.client is None:
            return {"enabled": False, "reachable": False,
                    "detail": "provider disabled"}
        health = self.client.health()
        return {"enabled": True, "reachable": health.ok,
                "detail": health.detail[:200]}

    def request_process(
        self, project_id: str, source_id: str, *,
        output_format: str = "auto",
    ) -> dict[str, Any]:
        """Fingerprint-idempotent submit request + queue enqueue.

        Same (source content hash, output_format) → same external_job row
        → at most one provider job. A prior FAILED row is rearmed (user
        retry) instead of colliding with the UNIQUE fingerprint."""
        if not self.settings.openshorts_enabled or self.client is None:
            raise ExternalProviderDisabled(
                "OpenShorts integration is disabled"
                " (SSF_OPENSHORTS_ENABLED=false)")
        if output_format not in ("auto", "vertical", "horizontal", "square"):
            raise ValueError(f"invalid output_format: {output_format!r}")

        source = self.sources.get(source_id)
        if source is None or source.project_id != project_id:
            raise ValueError(f"source {source_id} not found in project")
        path_str = source.storage_path or ""
        path = Path(path_str)
        if not path.is_file():
            raise ValueError("source file missing on disk")
        size = path.stat().st_size
        if size > PROVIDER_MAX_FILE_BYTES:
            raise ValueError(
                f"source is {size} bytes; provider hard cap is"
                f" {PROVIDER_MAX_FILE_BYTES}")

        fingerprint = stable_fingerprint({
            "provider": "openshorts",
            "source_sha256": source.sha256 or sha256_file(path),
            "output_format": output_format,
        })
        existing = self.jobs.get_by_fingerprint(fingerprint)
        if existing is not None:
            if existing["status"] == "failed":
                self.jobs.rearm(existing["id"])
                self._enqueue(existing["id"])
                rearmed = self.jobs.get(existing["id"])
                assert rearmed is not None
                return {"external_job": serialize_external_job(rearmed),
                        "created": False, "retried": True}
            return {"external_job": serialize_external_job(existing),
                    "created": False, "retried": False}

        job = self.jobs.create(
            provider="openshorts",
            project_id=project_id,
            fingerprint=fingerprint,
            request_summary={
                "source_id": source_id,
                "source_filename": source.filename,
                "output_format": output_format,
            },
        )
        self._enqueue(job["id"])
        return {"external_job": serialize_external_job(job),
                "created": True, "retried": False}

    def _enqueue(self, external_job_id: str) -> None:
        with contextlib.suppress(ValueError):  # active job = already queued
            self.queue.enqueue(
                "external.openshorts.process",
                {"external_job_id": external_job_id},
                idempotency_key=f"openshorts:{external_job_id}:process",
                max_attempts=3,
            )

    # ------------------------------------------------------------------
    # Worker handler
    # ------------------------------------------------------------------

    def handle_process(self, job: Any, queue: JobQueue) -> None:
        """One bounded attempt: submit-or-resume, poll, import. Safe to
        re-run at any point — every phase keys off the durable row."""
        from ..jobs.runner import JobCancelledError

        external_job_id: str = job.input["external_job_id"]
        row = self.jobs.get(external_job_id)
        if row is None:
            raise ValueError(f"external_job {external_job_id} not found")
        if row["status"] in TERMINAL_EXTERNAL_STATUSES:
            queue.complete(job.id, {"external_job_id": external_job_id,
                                    "skipped": row["status"]})
            return

        try:
            self._drive(row, job, queue)
        except JobCancelledError:
            with contextlib.suppress(ValueError):
                self.jobs.set_status(external_job_id, "cancelled")
            raise
        except OpenShortsError as exc:
            if not exc.retryable:
                self._fail(external_job_id, str(exc), exc.kind)
            # Retryable: leave the row where it is (submitted/processing);
            # the queue's bounded retry resumes via the stored provider id.
            raise

    def _drive(self, row: dict[str, Any], job: Any,
               queue: JobQueue) -> None:
        from ..jobs.runner import JobCancelledError

        external_job_id = str(row["id"])
        client = self.client
        if client is None:
            raise ExternalProviderDisabled(
                "provider client not configured")

        # ---- phase 1: submit (exactly once per row) ----
        if not row.get("external_job_id"):
            source = self.sources.get(str(row["request"]["source_id"]))
            if source is None:
                self._fail(external_job_id, "source row disappeared",
                           "invalid_input")
                raise ExternalProviderDisabled("source disappeared")
            path = Path(source.storage_path)
            if not path.is_file():
                self._fail(external_job_id, "source file missing",
                           "invalid_input")
                raise ExternalProviderDisabled("source file missing")
            result = client.submit_file(
                path,
                output_format=str(
                    row["request"].get("output_format", "auto")))
            if result.needs_confirmation:
                # The provider's rights/quality gate. We NEVER auto-force
                # the override — a human decides, out of band.
                self._fail(external_job_id,
                           "provider requires explicit confirmation "
                           "(quality gate); not auto-overridden",
                           "quality_gate")
                return
            row = self.jobs.set_status(
                external_job_id, "submitted",
                external_job_id=result.job_id)

        # ---- phase 2: bounded poll ----
        deadline = (
            _parse_ts(row["submitted_at"]) if row.get("submitted_at")
            else time.time()) + self.settings.openshorts_max_wait_s
        ext_id = str(row["external_job_id"])
        status: ExternalStatus | None = None
        while True:
            if queue.is_cancelled(job.id):
                raise JobCancelledError(
                    f"external job {external_job_id} cancelled")
            status = client.status(ext_id)
            if status.state == "failed":
                self._fail(external_job_id,
                           status.error or "provider reported failure",
                           "provider")
                return
            if status.state == "completed":
                break
            if row["status"] == "submitted":
                row = self.jobs.set_status(external_job_id, "processing")
            if time.time() > deadline:
                self._fail(
                    external_job_id,
                    f"provider did not complete within "
                    f"{self.settings.openshorts_max_wait_s}s "
                    f"(state {status.state!r})", "timeout")
                return
            time.sleep(min(self.settings.openshorts_poll_interval_s,
                           MAX_SLEEP_S))

        # ---- phase 3: validate + import (promptly — provider retention
        # is short, default 3600 s) ----
        if row["status"] == "submitted":
            # A fast provider can complete before we ever observe
            # "processing" — the state machine requires the hop.
            row = self.jobs.set_status(external_job_id, "processing")
        if row["status"] != "importing":  # resume-after-crash stays put
            row = self.jobs.set_status(external_job_id, "importing")
        clips = self._import_clips(row, status.clips if status else [],
                                   job, queue, client)
        self.jobs.set_result(
            external_job_id,
            result={"clips": clips},
            imported_source_ids=[c["source_id"] for c in clips
                                 if c.get("source_id")],
        )
        self.jobs.set_status(external_job_id, "completed")
        queue.complete(job.id, {
            "external_job_id": external_job_id,
            "clips": len(clips),
            "imported": sum(1 for c in clips if c.get("source_id")),
        })

    def _import_clips(
        self, row: dict[str, Any], clips: list[ClipInfo], job: Any,
        queue: JobQueue, client: OpenShortsClient,
    ) -> list[dict[str, Any]]:
        """Download → validate → import each clip. A clip that fails
        validation is RECORDED and skipped — never imported, never
        partially written into project storage (downloads land in the
        job's scratch dir; only validated bytes get ingested)."""
        from ..jobs.runner import JobCancelledError

        work_dir = self.storage.job_tmp_dir(str(job.id))
        out: list[dict[str, Any]] = []
        for clip in clips:
            if queue.is_cancelled(job.id):
                raise JobCancelledError(
                    f"external job {row['id']} cancelled during import")
            entry: dict[str, Any] = {
                "index": clip.index, "start_s": clip.start_s,
                "end_s": clip.end_s, "title": clip.title,
                "hook": clip.hook,
            }
            try:
                downloaded = client.download_clip(clip, work_dir)
            except OpenShortsError as exc:
                entry["error"] = str(exc)[:200]
                if exc.retryable:
                    raise
                out.append(entry)
                continue

            # Root confinement: the downloaded path must be inside the
            # job's scratch dir no matter what the client produced.
            if not downloaded.resolve().is_relative_to(work_dir.resolve()):
                entry["error"] = "download escaped scratch dir"
                downloaded.unlink(missing_ok=True)
                out.append(entry)
                continue

            reason = self._validate_clip(downloaded)
            if reason:
                entry["rejected"] = reason
                downloaded.unlink(missing_ok=True)
                out.append(entry)
                continue

            entry["checksum_sha256"] = sha256_file(downloaded)
            try:
                imported = self.ingestor.import_source(
                    project_id=row["project_id"],
                    source_path=str(downloaded))
                entry["source_id"] = imported.source.id
            except DuplicateSourceError as exc:
                # Same bytes already in the library — reuse, not error.
                entry["source_id"] = exc.existing_source_id
                entry["deduplicated"] = True
            out.append(entry)
        return out

    def _validate_clip(self, path: Path) -> str | None:
        """Return None when the clip passes every import rule, else the
        rejection reason (MP4 container, allowed codec, dimensions,
        duration — ADR-021 §Output validation)."""
        if not self.media.is_available():
            return "ffprobe unavailable — cannot validate provider output"
        try:
            info = self.media.probe(path)
        except Exception as exc:  # noqa: BLE001 — probe failure = rejection
            return f"ffprobe failed: {type(exc).__name__}"
        if "mp4" not in info.container_format.lower():
            return f"container {info.container_format!r} is not mp4"
        if info.video is None:
            return "no video stream"
        if info.video.codec not in ACCEPTED_CODECS:
            return f"codec {info.video.codec!r} not accepted"
        if info.video.width <= 0 or info.video.height <= 0:
            return "invalid dimensions"
        if not info.duration_s or info.duration_s <= 0:
            return "missing or non-positive duration"
        if info.duration_s > MAX_CLIP_DURATION_S:
            return (f"duration {info.duration_s:.0f}s exceeds cap "
                    f"{MAX_CLIP_DURATION_S}s")
        return None

    def _fail(self, external_job_id: str, reason: str, kind: str) -> None:
        self.jobs.set_status(
            external_job_id, "failed",
            failure_reason=reason[:300], error_kind=kind)


MAX_SLEEP_S = 30.0


def _parse_ts(iso: str) -> float:
    import datetime

    text = (iso or "").replace("Z", "+00:00")
    try:
        return datetime.datetime.fromisoformat(text).timestamp()
    except ValueError:
        return 0.0
