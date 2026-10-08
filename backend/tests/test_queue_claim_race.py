"""Claim-race regression tests (Stabilize phase, Bug 2).

The old ``claim()`` did SELECT-then-UPDATE with no status guard and no
rowcount check, so two workers could both "claim" the same job. These tests
drive *actual* concurrency (real threads, real SQLite WAL connections) and
assert exactly-one-winner invariants, plus per-state claim behavior.
"""

from __future__ import annotations

import threading

import pytest

from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.jobs.queue import JobQueue
from shorts_factory.jobs.runner import TestRunner
from shorts_factory.models import JobStatus


def _queue(db: Database, settings: Settings) -> JobQueue:
    return JobQueue(db, settings, make_runner=TestRunner)


@pytest.fixture
def queue(db: Database, settings: Settings) -> JobQueue:
    return _queue(db, settings)


# ---------------------------------------------------------------------------
# Per-state claim behavior
# ---------------------------------------------------------------------------


def test_claim_pending_job(queue: JobQueue) -> None:
    job = queue.enqueue("test.echo", {})
    claimed = queue.claim("w1")
    assert claimed is not None
    assert claimed.id == job.id
    assert claimed.status == JobStatus.RUNNING
    assert claimed.worker_id == "w1"


def test_claim_retrying_job(queue: JobQueue) -> None:
    job = queue.enqueue("test.echo", {})
    queue.claim("w1")
    queue.fail(job.id, "boom")  # within budget → RETRYING
    mid = queue.get_job(job.id)
    assert mid is not None and mid.status == JobStatus.RETRYING
    claimed = queue.claim("w2")
    assert claimed is not None
    assert claimed.id == job.id
    assert claimed.status == JobStatus.RUNNING
    assert claimed.attempt == 2
    assert claimed.worker_id == "w2"


def test_running_job_not_reclaimed(queue: JobQueue) -> None:
    queue.enqueue("test.echo", {})
    assert queue.claim("w1") is not None
    # The only job is RUNNING — a second claim must find nothing.
    assert queue.claim("w2") is None


def test_completed_job_not_claimed(queue: JobQueue) -> None:
    job = queue.enqueue("test.echo", {})
    queue.claim("w1")
    queue.complete(job.id, {})
    assert queue.claim("w2") is None


def test_failed_job_not_claimed(queue: JobQueue) -> None:
    job = queue.enqueue("test.echo", {}, max_attempts=1)
    queue.claim("w1")
    queue.fail(job.id, "fatal")  # attempts exhausted → FAILED
    assert queue.claim("w2") is None


def test_cancelled_job_not_claimed(queue: JobQueue) -> None:
    job = queue.enqueue("test.echo", {})
    assert queue.cancel(job.id)
    assert queue.claim("w1") is None


def test_claim_skips_ahead_when_top_job_taken(
    db: Database, settings: Settings
) -> None:
    """Two jobs queued; the second queue instance must not return the job
    the first already owns — it either takes the next job or returns None."""
    q1, q2 = _queue(db, settings), _queue(db, settings)
    j1 = q1.enqueue("test.echo", {"n": 1})
    j2 = q1.enqueue("test.echo", {"n": 2})
    first = q1.claim("w1")
    assert first is not None and first.id == j1.id
    second = q2.claim("w2")
    assert second is not None
    assert second.id == j2.id
    # Nobody owns j1 except w1.
    assert q2.get_job(j1.id) is not None
    with db.connect() as conn:
        row = conn.execute(
            "SELECT worker_id FROM jobs WHERE id=?", (j1.id,)).fetchone()
    assert row["worker_id"] == "w1"


# ---------------------------------------------------------------------------
# Actual concurrency: two workers, one job, exactly one winner
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("iteration", range(15))
def test_two_workers_cannot_both_claim_same_job(
    db: Database, settings: Settings, iteration: int
) -> None:
    """Real threads against real WAL connections: both workers poll while the
    job is PENDING, race to claim it, and exactly one must win."""
    q1, q2 = _queue(db, settings), _queue(db, settings)
    job = q1.enqueue("test.echo", {"iter": iteration})

    barrier = threading.Barrier(2)
    results: dict[str, object] = {}

    def worker(name: str, q: JobQueue) -> None:
        barrier.wait(timeout=30)
        results[name] = q.claim(f"worker-{name}")

    t1 = threading.Thread(target=worker, args=("a", q1))
    t2 = threading.Thread(target=worker, args=("b", q2))
    t1.start()
    t2.start()
    t1.join(timeout=60)
    t2.join(timeout=60)

    claimed_a = results["a"]
    claimed_b = results["b"]
    winners = [c for c in (claimed_a, claimed_b) if c is not None]
    assert len(winners) == 1, (
        f"iteration {iteration}: both workers claimed job {job.id}: "
        f"a={claimed_a!r} b={claimed_b!r}")
    winner = winners[0]
    assert winner.id == job.id  # type: ignore[attr-defined]

    # The DB records exactly the winner's worker, and exactly one attempt row.
    with db.connect() as conn:
        row = conn.execute(
            "SELECT worker_id, status, attempt FROM jobs WHERE id=?",
            (job.id,),
        ).fetchone()
        attempts = conn.execute(
            "SELECT COUNT(*) AS n FROM job_attempts WHERE job_id=?",
            (job.id,),
        ).fetchone()
    assert row["status"] == "RUNNING"
    assert row["attempt"] == 1
    assert row["worker_id"] in ("worker-a", "worker-b")
    assert claimed_a is None or row["worker_id"] == "worker-a"
    assert claimed_b is None or row["worker_id"] == "worker-b"
    assert attempts["n"] == 1


def test_concurrent_workers_disjoint_jobs(
    db: Database, settings: Settings
) -> None:
    """8 jobs, 4 racing workers: every job claimed exactly once, no job
    claimed by two workers (claim ids partition across workers)."""
    queues = [_queue(db, settings) for _ in range(4)]
    job_ids = [queues[0].enqueue("test.echo", {"n": i}).id
               for i in range(8)]

    barrier = threading.Barrier(4)
    lock = threading.Lock()
    claimed: list[tuple[str, str]] = []  # (worker, job_id)

    def worker(idx: int, q: JobQueue) -> None:
        barrier.wait(timeout=30)
        while True:
            job = q.claim(f"w{idx}")
            if job is None:
                return
            with lock:
                claimed.append((f"w{idx}", job.id))

    threads = [
        threading.Thread(target=worker, args=(i, q))
        for i, q in enumerate(queues)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    ids = [jid for _, jid in claimed]
    assert sorted(ids) == sorted(job_ids), (
        f"jobs claimed != jobs queued: {ids}")
    workers_by_job: dict[str, set[str]] = {}
    for w, jid in claimed:
        workers_by_job.setdefault(jid, set()).add(w)
    assert all(len(ws) == 1 for ws in workers_by_job.values())

    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, worker_id, status FROM jobs").fetchall()
    for r in rows:
        assert r["status"] == "RUNNING"
        assert workers_by_job[r["id"]] == {r["worker_id"]}
