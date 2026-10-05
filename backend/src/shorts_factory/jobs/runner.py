"""Job execution contract.

A runner receives a claimed job and MUST call ``queue.complete`` or
``queue.fail`` (or leave the job RUNNING for startup recovery if killed).
The queue itself never assumes success when ``run`` returns.

Phase 1 ships a test-handler runner (:class:`TestRunner`) that proves the
queue; real processing stages arrive in Phase 2+.
"""

from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ..logging_setup import get_logger
from ..models import Job

if TYPE_CHECKING:
    from .queue import JobQueue

log = get_logger("runner")


class JobCancelledError(RuntimeError):
    """Raised by handlers that observe a cancellation request."""


class PipelineRunner(ABC):
    @abstractmethod
    async def run(self, job: Job, queue: JobQueue) -> None:
        """Execute the job. Must complete or fail it via the queue."""


class TestRunner(PipelineRunner):
    """Dispatches test job types. Proves queue mechanics end to end.

    Handlers are synchronous callables ``handler(job, ctx) -> dict``.
    Cancellation is cooperative: long handlers should poll ``ctx.cancelled()``.
    """

    __test__ = False  # not a pytest class despite the Test prefix

    def __init__(self, on_artifact: Callable[[dict[str, Any]], None] | None = None) -> None:
        self._on_artifact = on_artifact

    async def run(self, job: Job, queue: JobQueue) -> None:
        handler = _HANDLERS.get(job.type)
        if handler is None:
            queue.fail(job.id, f"no handler registered for job type: {job.type}")
            return

        ctx = _TestContext(job=job, queue=queue, runner=self)
        try:
            output = await asyncio.to_thread(handler, job, ctx)
            queue.complete(job.id, output)
        except JobCancelledError:
            # cancel_requested flag already set; worker observed it
            queue.finalize_cancelled(job.id)
        except Exception as exc:  # noqa: BLE001
            queue.fail(job.id, f"{type(exc).__name__}: {exc}")


class _TestContext:
    """What a test handler can do: report progress, check cancellation,
    emit artifacts."""

    def __init__(self, job: Job, queue: JobQueue, runner: TestRunner) -> None:
        self._job = job
        self._queue = queue
        self._runner = runner

    def progress(self, value: float) -> None:
        self._queue.update_progress(self._job.id, value)

    def cancelled(self) -> bool:
        return self._queue.is_cancelled(self._job.id)

    def emit_artifact(self, artifact: dict[str, Any]) -> None:
        if self._runner._on_artifact is not None:
            self._runner._on_artifact(artifact)


# ---------------------------------------------------------------------------
# Built-in test handlers
# ---------------------------------------------------------------------------

_HANDLERS: dict[str, Callable[[Job, _TestContext], dict[str, Any]]] = {}


HandlerFn = Callable[[Job, "_TestContext"], dict[str, Any]]


def handler(job_type: str) -> Callable[[HandlerFn], HandlerFn]:
    def deco(fn: HandlerFn) -> HandlerFn:
        _HANDLERS[job_type] = fn
        return fn

    return deco


@handler("test.echo")
def _echo(job: Job, ctx: _TestContext) -> dict[str, Any]:
    ctx.progress(0.5)
    return {"echo": job.input}


@handler("test.fail")
def _fail(job: Job, ctx: _TestContext) -> dict[str, Any]:
    raise RuntimeError("intentional failure (test.fail)")


@handler("test.sleep")
def _sleep(job: Job, ctx: _TestContext) -> dict[str, Any]:
    seconds = float(job.input.get("seconds", 2))
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if ctx.cancelled():
            raise JobCancelledError("cancelled during sleep")
        ctx.progress(0.1)
        time.sleep(0.05)
    return {"slept": seconds}
