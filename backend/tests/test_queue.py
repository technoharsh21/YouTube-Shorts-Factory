"""Job queue tests: enqueue/claim/complete/fail/cancel/retry/stale recovery."""

from __future__ import annotations

import asyncio
import time

import pytest

from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.jobs.queue import JobQueue
from shorts_factory.jobs.runner import TestRunner
from shorts_factory.models import JobStatus


@pytest.fixture
def queue(db: Database, settings: Settings) -> JobQueue:
    return JobQueue(db, settings, make_runner=TestRunner)


def test_enqueue_returns_pending_job(queue: JobQueue) -> None:
    job = queue.enqueue("test.echo", {"msg": "hello"})
    assert job.status == JobStatus.PENDING
    assert job.type == "test.echo"
    assert job.input["msg"] == "hello"
    assert job.attempt == 0
    assert job.max_attempts == 3


def test_idempotency_key_blocks_duplicate(queue: JobQueue) -> None:
    queue.enqueue("test.echo", {}, idempotency_key="once")
    with pytest.raises(ValueError, match="active job already exists"):
        queue.enqueue("test.echo", {}, idempotency_key="once")


def test_idempotency_key_allows_after_completion(queue: JobQueue) -> None:
    job = queue.enqueue("test.echo", {}, idempotency_key="twice")
    queue.claim("w1")
    queue.complete(job.id, {"ok": True})
    # Same key now succeeds (previous job is COMPLETED)
    again = queue.enqueue("test.echo", {}, idempotency_key="twice")
    assert again.id != job.id


def test_claim_transitions_to_running(queue: JobQueue) -> None:
    job = queue.enqueue("test.echo", {})
    claimed = queue.claim("w1")
    assert claimed is not None
    assert claimed.id == job.id
    assert claimed.status == JobStatus.RUNNING
    assert claimed.attempt == 1
    assert claimed.worker_id == "w1"


def test_claim_none_when_empty(queue: JobQueue) -> None:
    assert queue.claim("w1") is None


def test_complete_transitions_to_completed(queue: JobQueue) -> None:
    job = queue.enqueue("test.echo", {})
    queue.claim("w1")
    queue.complete(job.id, {"result": "done"})
    final = queue.get_job(job.id)
    assert final is not None
    assert final.status == JobStatus.COMPLETED
    assert final.output == {"result": "done"}
    assert final.progress == 1.0
    assert final.finished_at is not None


def test_fail_transitions_to_failed_exhausted(queue: JobQueue) -> None:
    job = queue.enqueue("test.fail", {}, max_attempts=1)
    queue.claim("w1")
    queue.fail(job.id, "boom")
    final = queue.get_job(job.id)
    assert final is not None
    assert final.status == JobStatus.FAILED
    assert "boom" in (final.error or "")


def test_fail_transitions_to_retrying_within_budget(queue: JobQueue) -> None:
    job = queue.enqueue("test.fail", {}, max_attempts=3)
    queue.claim("w1")
    queue.fail(job.id, "boom")
    final = queue.get_job(job.id)
    assert final is not None
    assert final.status == JobStatus.RETRYING
    assert final.attempt == 1


def test_retry_eventually_fails(queue: JobQueue) -> None:
    job = queue.enqueue("test.fail", {}, max_attempts=3)
    for i in range(3):
        queue.claim("w1")
        queue.fail(job.id, f"attempt {i + 1}")
    final = queue.get_job(job.id)
    assert final is not None
    assert final.status == JobStatus.FAILED
    assert final.attempt == 3


def test_cancel_pending_immediate(queue: JobQueue) -> None:
    job = queue.enqueue("test.echo", {})
    assert queue.cancel(job.id) is True
    final = queue.get_job(job.id)
    assert final is not None
    assert final.status == JobStatus.CANCELLED


def test_cancel_running_sets_flag(queue: JobQueue) -> None:
    job = queue.enqueue("test.sleep", {"seconds": 30}, max_attempts=2)
    queue.claim("w1")
    assert queue.cancel(job.id) is True
    assert queue.is_cancelled(job.id) is True
    # Status still RUNNING until worker processes cancellation
    assert queue.get_job(job.id).status == JobStatus.RUNNING


def test_invalid_transition_raises(queue: JobQueue) -> None:
    job = queue.enqueue("test.echo", {})
    from shorts_factory.models import InvalidJobTransition

    with pytest.raises(InvalidJobTransition):
        queue.complete(job.id, {})  # PENDING -> COMPLETED not valid


def _run_until(
    queue: JobQueue,
    job_id: str,
    statuses: set[JobStatus],
    timeout: float = 10.0,
):
    """Start the queue's worker loop, poll until terminal status, stop cleanly."""

    async def go():
        await queue.start()
        try:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                job = queue.get_job(job_id)
                if job.status in statuses:
                    return job
                await asyncio.sleep(0.05)
            raise AssertionError(f"job {job_id} did not reach {statuses}")
        finally:
            await queue.stop()

    return asyncio.run(go())


def test_worker_runs_test_echo(queue: JobQueue) -> None:
    job = queue.enqueue("test.echo", {"msg": "worker ok"})
    final = _run_until(queue, job.id, {JobStatus.COMPLETED})
    assert final.output == {"echo": {"msg": "worker ok"}}


def test_worker_retries_until_exhausted(queue: JobQueue) -> None:
    job = queue.enqueue("test.fail", {}, max_attempts=2)
    final = _run_until(queue, job.id, {JobStatus.FAILED})
    assert final.attempt == 2
    assert "intentional failure" in (final.error or "")


def test_worker_cancels_running_job(queue: JobQueue) -> None:
    """cancel() during execution: cooperative handler finalizes CANCELLED."""

    async def go():
        await queue.start()
        try:
            job = queue.enqueue("test.sleep", {"seconds": 30})
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if queue.get_job(job.id).status == JobStatus.RUNNING:
                    break
                await asyncio.sleep(0.02)
            assert queue.cancel(job.id) is True
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if queue.get_job(job.id).status == JobStatus.CANCELLED:
                    return queue.get_job(job.id)
                await asyncio.sleep(0.02)
            raise AssertionError("job was not cancelled")
        finally:
            await queue.stop()

    final = asyncio.run(go())
    assert final.status == JobStatus.CANCELLED


def test_unknown_job_type_fails(queue: JobQueue) -> None:
    job = queue.enqueue("test.nope", {}, max_attempts=1)
    final = _run_until(queue, job.id, {JobStatus.FAILED})
    assert "no handler" in (final.error or "")


def test_stale_recovery_on_startup(db: Database, settings: Settings) -> None:
    # Simulate unclean shutdown: enqueue -> claim -> worker dies
    q1 = JobQueue(db, settings)
    job = q1.enqueue("test.echo", {})
    q1.claim("w1")  # job is now RUNNING, attempt 1

    # New worker starts -> recovers stale job (RETRYING), then completes it
    q2 = JobQueue(db, settings, make_runner=TestRunner)
    final = _run_until(q2, job.id, {JobStatus.COMPLETED})
    assert final.attempt == 2  # second attempt after recovery


def test_stale_recovery_exhausts_when_no_attempts(db: Database, settings: Settings) -> None:
    q1 = JobQueue(db, settings)
    job = q1.enqueue("test.echo", {}, max_attempts=1)
    q1.claim("w1")

    JobQueue(db, settings)._requeue_interrupted()
    final = q1.get_job(job.id)
    assert final.status == JobStatus.FAILED


def test_update_progress(queue: JobQueue) -> None:
    job = queue.enqueue("test.echo", {})
    queue.claim("w1")
    queue.update_progress(job.id, 0.5)
    assert queue.get_job(job.id).progress == 0.5
    queue.update_progress(job.id, 2.0)  # clamped to 1.0
    assert queue.get_job(job.id).progress == 1.0
