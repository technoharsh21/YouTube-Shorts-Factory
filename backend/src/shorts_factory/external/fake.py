"""In-process fake OpenShorts provider (tests + dev). Never touches the
network. Module-level state survives client instances (like the fake
YouTube client) so a simulated worker restart resumes the same provider
job — which is exactly what the resume-after-crash tests must prove.

Clip bytes are served from files the TEST configures (typically the same
tiny real MP4 the fixtures produce) so the production validation path
(ffprobe container/codec/dimensions) runs unmodified against the fake.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .client import (
    ClipInfo,
    ExternalStatus,
    HealthResult,
    SubmitResult,
)

_counters = itertools.count(1)


@dataclass
class FakeProviderJob:
    external_id: str
    polls_to_complete: int
    clip_file: Path | None = None
    clip_count: int = 2
    polls: int = 0
    failed: bool = False
    fail_reason: str = ""


#: external_id -> job state (survives instances; see module docstring)
_JOBS: dict[str, FakeProviderJob] = {}

#: every submit call: (filename, output_format) — for assertions
SUBMIT_CALLS: list[tuple[str, str]] = []

#: every download: (external_id, clip_index)
DOWNLOAD_CALLS: list[tuple[str, int]] = []


def reset_fake_openshorts() -> None:
    _JOBS.clear()
    SUBMIT_CALLS.clear()
    DOWNLOAD_CALLS.clear()


@dataclass
class FakeScript:
    """Knobs for one scenario."""

    healthy: bool = True
    #: submit returns needs_confirmation instead of a job id
    needs_confirmation: bool = False
    #: provider jobs fail after this many polls (None → never)
    fail_after_polls: int | None = None
    fail_reason: str = "fake provider failure"
    polls_to_complete: int = 1
    clip_file: Path | None = None
    clips_per_job: int = 2
    #: clip url paths returned verbatim — tests inject hostile URLs here
    #: to prove the client refuses them
    hostile_url: str | None = None
    #: fail the next N status calls with a retryable network error
    fail_status_network: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


class FakeOpenShortsClient:
    """Same protocol as :class:`HttpOpenShortsClient`."""

    def __init__(self, script: FakeScript | None = None) -> None:
        self.script = script or FakeScript()

    def health(self) -> HealthResult:
        if self.script.healthy:
            return HealthResult(ok=True, detail="ok")
        return HealthResult(ok=False, detail="fake: provider unhealthy")

    def submit_file(self, file_path: Path, *, output_format: str) -> SubmitResult:
        SUBMIT_CALLS.append((file_path.name, output_format))
        if self.script.needs_confirmation:
            return SubmitResult(
                needs_confirmation=True,
                detail="fake: quality gate requires confirmation")
        ext_id = f"osfake-{next(_counters):06d}"
        _JOBS[ext_id] = FakeProviderJob(
            external_id=ext_id,
            polls_to_complete=self.script.polls_to_complete,
            clip_file=self.script.clip_file,
            clip_count=self.script.clips_per_job)
        return SubmitResult(job_id=ext_id)

    def status(self, job_id: str) -> ExternalStatus:
        if self.script.fail_status_network > 0:
            self.script.fail_status_network -= 1
            from .client import OpenShortsError

            raise OpenShortsError(
                "fake: transient provider network error",
                kind="network", retryable=True)
        job = _JOBS.get(job_id)
        if job is None:
            from .client import OpenShortsError

            raise OpenShortsError(
                f"fake: no such job {job_id}", kind="rejected")
        job.polls += 1
        if (self.script.fail_after_polls is not None
                and job.polls > self.script.fail_after_polls):
            job.failed = True
            job.fail_reason = self.script.fail_reason
        if job.failed:
            return ExternalStatus(state="failed", error=job.fail_reason)
        if job.polls <= job.polls_to_complete:
            return ExternalStatus(state="processing")
        clips = [
            ClipInfo(
                index=i,
                url_path=(self.script.hostile_url
                          or f"/videos/{job_id}/clip_{i}.mp4"),
                start_s=float(i * 10), end_s=float(i * 10 + 5),
                title=f"Fake clip {i} title", hook=f"fake hook {i}")
            for i in range(job.clip_count)
        ]
        return ExternalStatus(state="completed", clips=clips)

    def download_clip(self, clip: ClipInfo, dest_dir: Path) -> Path:
        from .client import OpenShortsError, _validate_clip_path

        _validate_clip_path(clip.url_path)
        DOWNLOAD_CALLS.append((clip.url_path.split("/")[2], clip.index))
        job_id = clip.url_path.split("/")[2]
        job = _JOBS.get(job_id)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"clip-{clip.index:03d}.mp4"
        src = job.clip_file if job and job.clip_file else None
        if src is None or not Path(src).is_file():
            raise OpenShortsError(
                "fake: no clip bytes configured for this scenario",
                kind="provider")
        # Copy through a byte buffer like the HTTP path would (no symlink
        # shortcuts — imports must see real independent files).
        dest.write_bytes(Path(src).read_bytes())
        return dest


def make_openshorts_client_for_tests(
    script: FakeScript | None = None
) -> FakeOpenShortsClient:
    return FakeOpenShortsClient(script)
