"""Per-job retry (Stabilize phase).

Two retry surfaces, both reusing the existing machinery (no new state
machine, no artifact duplication):

* ``POST /shorts/{id}/retry``         — one failed short, in place.
* ``POST /batches/{b}/items/{i}/retry`` — one failed batch item.

These tests prove: only failed work is retryable, attempt history of the
failed attempt survives, a fresh narrate job is enqueued under the stage's
idempotency key, and the batch re-opens (terminal → generating) so progress
reflects the new attempt.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.batch import (
    BatchItemRepository,
    BatchRepository,
)
from shorts_factory.batch.model import BatchItemSelection
from shorts_factory.candidates.model import Candidate, CandidateSignals
from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import (
    CandidateRepository,
    CandidateRunRepository,
    ProjectRepository,
    ShortRepository,
    SourceVideoRepository,
)
from shorts_factory.jobs.queue import JobQueue


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    # Lifespan startup wires the shared db/queue the endpoints use.
    with TestClient(create_app(settings)) as c:
        yield c


# ---------------------------------------------------------------------------
# Seeding helpers (direct repo writes — the batch/short pipelines are not
# what is under test; only the retry endpoints are)
# ---------------------------------------------------------------------------


class _World:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self.queue = JobQueue(db, settings, make_runner=lambda: None)
        self.projects = ProjectRepository(db)
        self.sources = SourceVideoRepository(db)
        self.runs = CandidateRunRepository(db)
        self.candidates = CandidateRepository(db)
        self.shorts = ShortRepository(db)
        self.batches = BatchRepository(db)
        self.items = BatchItemRepository(db)
        self.project_id = self.projects.create(
            "retry", storage_path="/tmp/retry").id
        self.source_id = self.sources.register(
            self.project_id, "v.mp4", "/tmp/v.mp4",
            {"has_audio": True}).id
        self.run_id = self.runs.create(
            project_id=self.project_id, source_id=self.source_id,
            source_sha256="a" * 64, requirements={},
            requirements_fingerprint="fp1")["id"]
        self._n = 0

    def candidate(self) -> str:
        self._n += 1
        cid = f"cand-{self._n}"
        self.candidates.insert_many([Candidate(
            candidate_id=cid, run_id=self.run_id,
            project_id=self.project_id, source_id=self.source_id,
            source_sha256="a" * 64, start_s=0.0, end_s=30.0,
            duration_s=30.0, transcript_segment_ids=["seg1"], status="proposed",
            signals=CandidateSignals(duration_fit=0.5),
            ai_evaluation=None, created_at=datetime.now(UTC),
        )])
        return cid

    def short(self, candidate_id: str) -> str:
        return self.shorts.create(
            project_id=self.project_id, source_id=self.source_id,
            candidate_id=candidate_id, run_id=self.run_id,
            requirements={})["id"]

    def fail_job(self, short_id: str) -> str:
        """Simulate a failed narrate attempt: enqueue → claim → fail."""
        # max_attempts=1 → the failure is terminal (FAILED, not RETRYING),
        # which is the real precondition for a short being marked failed.
        job = self.queue.enqueue(
            "narrate", {"short_id": short_id},
            project_id=self.project_id,
            idempotency_key=f"short:{short_id}:narrate",
            max_attempts=1)
        claimed = self.queue.claim("w1")
        assert claimed is not None and claimed.id == job.id
        self.queue.fail(job.id, "boom")
        # The real pipeline marks the short failed when its job fails; the
        # queue alone does not touch the shorts table.
        with self.db.connect() as conn:
            conn.execute("UPDATE shorts SET status = 'failed', error = 'boom'"
                         " WHERE id = ?", (short_id,))
        return job.id

    def pending_pipeline_jobs(self, short_id: str) -> list[str]:
        """Pending pipeline-entry jobs (``direct`` is the first stage; the
        pre-director fixtures enqueue ``narrate`` directly)."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM jobs WHERE type IN ('direct', 'narrate')"
                " AND status = 'PENDING'"
                " AND input_json LIKE ?",
                (f"%{short_id}%",),
            ).fetchall()
        return [r["id"] for r in rows]


def _set_short_status(db: Database, short_id: str, status: str) -> None:
    with db.connect() as conn:
        conn.execute("UPDATE shorts SET status = ? WHERE id = ?",
                     (status, short_id))


def _seed_batch(world: _World, *, short_for_items: list[bool]):
    """Batch in ``failed`` state with one item per flag (short created or
    not). Returns (batch_id, [item_ids])."""
    batch = world.batches.create(
        project_id=world.project_id, source_id=world.source_id,
        run_id=world.run_id, requested_count=len(short_for_items),
        requirements={}, requirements_fingerprint="fp",
        selection_config={})
    batch_id = batch["id"]
    selections, short_ids = [], []
    for wants_short in short_for_items:
        cid = world.candidate()
        selections.append(BatchItemSelection(candidate_id=cid,
                                             base_score=1.0))
        short_ids.append(world.short(cid) if wants_short else "")
    world.items.create_many(batch_id, selections,
                            [s or None for s in short_ids])
    # created → selecting → generating → failed (all legal transitions)
    world.batches.set_status(batch_id, "selecting")
    world.batches.set_status(batch_id, "generating")
    world.batches.set_status(batch_id, "failed")
    items = world.items.list_for_batch(batch_id)
    return batch_id, items


# ---------------------------------------------------------------------------
# POST /shorts/{id}/retry
# ---------------------------------------------------------------------------


class TestShortRetry:
    def test_failed_short_retries_in_place(
        self, client: TestClient, db: Database, settings: Settings
    ) -> None:
        world = _World(db, settings)
        short_id = world.short(world.candidate())
        world.fail_job(short_id)

        r = client.post(f"/shorts/{short_id}/retry")
        assert r.status_code == 202, r.text
        body = r.json()
        assert body["short"]["id"] == short_id  # same row, not a new version
        assert body["short"]["status"] == "pending"
        assert body["job"]["status"] == "PENDING"

        assert world.shorts.get(short_id)["status"] == "pending"
        assert world.pending_pipeline_jobs(short_id) == [body["job"]["id"]]

    def test_history_of_failed_attempt_preserved(
        self, client: TestClient, db: Database, settings: Settings
    ) -> None:
        world = _World(db, settings)
        short_id = world.short(world.candidate())
        old_job = world.fail_job(short_id)
        with db.connect() as conn:
            old_attempts = conn.execute(
                "SELECT COUNT(*) AS n FROM job_attempts WHERE job_id = ?",
                (old_job,)).fetchone()["n"]
            old_row = conn.execute(
                "SELECT status, error FROM jobs WHERE id = ?",
                (old_job,)).fetchone()
        assert old_attempts >= 1
        assert old_row["status"] == "FAILED"

        r = client.post(f"/shorts/{short_id}/retry")
        assert r.status_code == 202
        new_job = r.json()["job"]["id"]
        assert new_job != old_job

        with db.connect() as conn:
            still = conn.execute(
                "SELECT status, error FROM jobs WHERE id = ?",
                (old_job,)).fetchone()
            attempts = conn.execute(
                "SELECT COUNT(*) AS n FROM job_attempts WHERE job_id = ?",
                (old_job,)).fetchone()["n"]
        # The failed attempt is immutable history: same status, same error,
        # same attempt rows. The retry is a NEW job, not a mutation.
        assert still["status"] == "FAILED"
        assert still["error"] == "boom"
        assert attempts == old_attempts

    def test_only_failed_shorts_retryable(
        self, client: TestClient, db: Database, settings: Settings
    ) -> None:
        world = _World(db, settings)
        for status in ("pending", "completed", "narrating"):
            short_id = world.short(world.candidate())
            _set_short_status(db, short_id, status)
            r = client.post(f"/shorts/{short_id}/retry")
            assert r.status_code == 409, (status, r.text)

    def test_missing_short_404(self, client: TestClient) -> None:
        r = client.post("/shorts/nope/retry")
        assert r.status_code == 404

    def test_double_retry_rejected(
        self, client: TestClient, db: Database, settings: Settings
    ) -> None:
        """After a retry the short is pending — a second retry cannot
        double-enqueue the same stage."""
        world = _World(db, settings)
        short_id = world.short(world.candidate())
        world.fail_job(short_id)
        assert client.post(f"/shorts/{short_id}/retry").status_code == 202
        r = client.post(f"/shorts/{short_id}/retry")
        assert r.status_code == 409
        assert len(world.pending_pipeline_jobs(short_id)) == 1

    def test_active_stage_job_blocks_retry(
        self, client: TestClient, db: Database, settings: Settings
    ) -> None:
        """Defensive guard: a short marked failed while its stage job is
        still active cannot be double-enqueued — 409, not a 500 from the
        idempotency-key guard."""
        world = _World(db, settings)
        short_id = world.short(world.candidate())
        world.fail_job(short_id)
        assert client.post(f"/shorts/{short_id}/retry").status_code == 202
        # Force the inconsistent state (short failed again, job still active).
        _set_short_status(db, short_id, "failed")
        r = client.post(f"/shorts/{short_id}/retry")
        assert r.status_code == 409
        assert "already has an active pipeline job" in r.json()["detail"]
        assert len(world.pending_pipeline_jobs(short_id)) == 1


# ---------------------------------------------------------------------------
# POST /batches/{id}/items/{item_id}/retry
# ---------------------------------------------------------------------------


class TestBatchItemRetry:
    def test_failed_item_with_failed_short(
        self, client: TestClient, db: Database, settings: Settings
    ) -> None:
        world = _World(db, settings)
        batch_id, items = _seed_batch(world, short_for_items=[True, False])
        # list_for_batch has no ORDER BY; pick the item that has a short
        item = next(it for it in items if it["short_id"] is not None)
        short_id = item["short_id"]
        world.shorts.set_status(short_id, "failed", error="boom")
        world.items.set_status(item["id"], "failed", error="boom")
        old_job = world.fail_job(short_id)

        r = client.post(f"/batches/{batch_id}/items/{item['id']}/retry")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["retried"] is True
        assert body["short_id"] == short_id

        assert world.items.get(item["id"])["status"] == "pending"
        assert world.shorts.get(short_id)["status"] == "pending"
        assert world.pending_pipeline_jobs(short_id) == [body["job_id"]]
        old = world.queue.get_job(old_job)
        assert old is not None and old.status.value == "FAILED"

    def test_retry_reopens_failed_batch(
        self, client: TestClient, db: Database, settings: Settings
    ) -> None:
        """Regression: BATCH_STATUS_TRANSITIONS was missing the terminal →
        generating retry edge, so retrying the last failed item of a failed
        batch raised ValueError. Same for partial batches."""
        for terminal in ("failed",):
            world = _World(db, settings)
            batch_id, items = _seed_batch(world, short_for_items=[True])
            item = next(it for it in items if it["short_id"] is not None)
            world.shorts.set_status(item["short_id"], "failed")
            world.items.set_status(item["id"], "failed")
            assert world.batches.get(batch_id)["status"] == terminal
            r = client.post(
                f"/batches/{batch_id}/items/{item['id']}/retry")
            assert r.status_code == 200, r.text
            assert world.batches.get(batch_id)["status"] == "generating"

    def test_item_failed_before_short_created(
        self, client: TestClient, db: Database, settings: Settings
    ) -> None:
        world = _World(db, settings)
        batch_id, items = _seed_batch(world, short_for_items=[False])
        item = next(it for it in items if it["short_id"] is None)
        world.items.set_status(item["id"], "failed", error="no short")

        r = client.post(f"/batches/{batch_id}/items/{item['id']}/retry")
        assert r.status_code == 200, r.text
        body = r.json()
        fresh = world.items.get(item["id"])
        assert fresh["status"] == "pending"
        assert fresh["short_id"] == body["short_id"]
        assert world.shorts.get(body["short_id"])["status"] == "pending"
        assert world.pending_pipeline_jobs(body["short_id"]) == [
            body["job_id"]]

    def test_non_failed_items_rejected(
        self, client: TestClient, db: Database, settings: Settings
    ) -> None:
        world = _World(db, settings)
        batch_id, items = _seed_batch(world, short_for_items=[True])
        item = items[0]
        for status in ("pending", "narrating", "completed", "cancelled"):
            world.items.set_status(item["id"], status)
            r = client.post(
                f"/batches/{batch_id}/items/{item['id']}/retry")
            assert r.status_code == 409, (status, r.text)
        # Nothing was enqueued by the rejected attempts.
        assert world.pending_pipeline_jobs(item["short_id"]) == []

    def test_bound_short_not_failed_rejected(
        self, client: TestClient, db: Database, settings: Settings
    ) -> None:
        """Item says failed but its short is mid-pipeline — refusing avoids
        re-enqueueing under an active stage job."""
        world = _World(db, settings)
        batch_id, items = _seed_batch(world, short_for_items=[True])
        item = next(it for it in items if it["short_id"] is not None)
        world.shorts.set_status(item["short_id"], "narrating")
        world.items.set_status(item["id"], "failed")
        r = client.post(f"/batches/{batch_id}/items/{item['id']}/retry")
        assert r.status_code == 409
        assert world.pending_pipeline_jobs(item["short_id"]) == []

    def test_unknown_batch_or_item_404(
        self, client: TestClient, db: Database, settings: Settings
    ) -> None:
        world = _World(db, settings)
        batch_id, items = _seed_batch(world, short_for_items=[True])
        other_batch, other_items = _seed_batch(world, short_for_items=[True])

        r = client.post(f"/batches/nobatch/items/{items[0]['id']}/retry")
        assert r.status_code == 404
        r = client.post(f"/batches/{batch_id}/items/noitem/retry")
        assert r.status_code == 404
        # Item exists but belongs to a different batch.
        r = client.post(
            f"/batches/{batch_id}/items/{other_items[0]['id']}/retry")
        assert r.status_code == 404

    def test_completed_batch_not_reopened(
        self, client: TestClient, db: Database, settings: Settings
    ) -> None:
        """A completed batch has no failed items; retry hits 409 and the
        batch stays completed (no terminal-status churn)."""
        world = _World(db, settings)
        batch = world.batches.create(
            project_id=world.project_id, source_id=world.source_id,
            run_id=world.run_id, requested_count=1, requirements={},
            requirements_fingerprint="fp", selection_config={})
        batch_id = batch["id"]
        cid = world.candidate()
        short_id = world.short(cid)
        world.items.create_many(batch_id, [
            BatchItemSelection(candidate_id=cid, base_score=1.0)],
            [short_id])
        world.batches.set_status(batch_id, "selecting")
        world.batches.set_status(batch_id, "generating")
        world.batches.set_status(batch_id, "completed")
        item = world.items.list_for_batch(batch_id)[0]

        r = client.post(f"/batches/{batch_id}/items/{item['id']}/retry")
        assert r.status_code == 409
        assert world.batches.get(batch_id)["status"] == "completed"
