"""In-memory job registry for long-running research/crawl operations."""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class Job:
    id: str
    kind: str
    status: str = "running"  # running|completed|failed|cancelled
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    result: Any | None = None
    error: str | None = None
    progress: str = "queued"
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task[Any] | None = None
    coro: Any | None = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "job_id": self.id,
            "kind": self.kind,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "error": self.error,
            "progress": self.progress,
            "has_result": self.result is not None,
        }


class JobRegistry:
    def __init__(self, max_jobs: int = 200) -> None:
        self._jobs: dict[str, Job] = {}
        self._max_jobs = max_jobs

    def create(self, kind: str) -> Job:
        job = Job(id=uuid.uuid4().hex[:16], kind=kind)
        self._jobs[job.id] = job
        # Evict oldest finished jobs if needed.
        if len(self._jobs) > self._max_jobs:
            for job_id, existing in list(self._jobs.items()):
                if existing.status != "running":
                    self._jobs.pop(job_id, None)
                    break
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def start(self, job: Job, coro: Any) -> Job:
        job.coro = coro

        async def runner() -> None:
            try:
                job.progress = "running"
                job.result = await job.coro
                if job.cancel_event.is_set():
                    job.status = "cancelled"
                    job.progress = "cancelled"
                else:
                    job.status = "completed"
                    job.progress = "completed"
            except asyncio.CancelledError:
                job.status = "cancelled"
                job.progress = "cancelled"
                job.error = "cancelled"
            except Exception as exc:
                job.status = "failed"
                job.progress = "failed"
                job.error = str(exc)[:500]
            finally:
                job.coro = None
                job.updated_at = time.time()

        job.task = asyncio.create_task(runner())
        return job

    def cancel(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if job is None:
            return False
        job.cancel_event.set()
        was_queued = job.progress == "queued"
        if job.task is not None and not job.task.done():
            job.task.cancel()
        if was_queued:
            # Cancelled before the runner started: close the pending coroutine
            # so Python does not emit "coroutine was never awaited".
            pending = job.coro
            if pending is not None and hasattr(pending, "close"):
                pending.close()
            job.coro = None
        job.status = "cancelled"
        job.progress = "cancelled"
        job.updated_at = time.time()
        return True

    def list(self) -> list[dict[str, Any]]:
        return [job.snapshot() for job in self._jobs.values()]
