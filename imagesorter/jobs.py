"""A single background worker that runs long jobs one at a time and reports progress."""
import queue
import threading
import traceback
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class Job:
    id: int
    name: str
    fn: Callable
    args: tuple = ()
    state: str = "queued"  # queued | running | done | failed | cancelled
    done: int = 0
    total: int = 0
    message: str = ""
    cancel: threading.Event = field(default_factory=threading.Event)

    def progress(self, done: int, total: int | None = None, message: str | None = None) -> None:
        self.done = done
        if total is not None:
            self.total = total
        if message is not None:
            self.message = message
        if self.cancel.is_set():
            raise Cancelled()

    def as_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "state": self.state, "done": self.done,
                "total": self.total, "message": self.message}


class Cancelled(Exception):
    pass


class JobRunner:
    def __init__(self):
        self._queue: queue.Queue[Job] = queue.Queue()
        self._jobs: list[Job] = []
        self._next_id = 1
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def submit(self, name: str, fn: Callable, *args) -> Job:
        with self._lock:
            job = Job(self._next_id, name, fn, args)
            self._next_id += 1
            self._jobs.append(job)
            self._jobs = self._jobs[-50:]
        self._queue.put(job)
        return job

    def cancel(self, job_id: int) -> None:
        for job in self._jobs:
            if job.id == job_id and job.state in ("queued", "running"):
                job.cancel.set()
                if job.state == "queued":
                    job.state = "cancelled"

    def list(self) -> list[dict]:
        return [j.as_dict() for j in reversed(self._jobs)]

    def busy(self) -> bool:
        return any(j.state in ("queued", "running") for j in self._jobs)

    def _loop(self) -> None:
        while True:
            job = self._queue.get()
            if job.state == "cancelled":
                continue
            job.state = "running"
            try:
                job.fn(job, *job.args)
                job.state = "done"
            except Cancelled:
                job.state = "cancelled"
            except Exception as e:
                job.state = "failed"
                job.message = f"{type(e).__name__}: {e}"
                traceback.print_exc()


runner: JobRunner | None = None


def get_runner() -> JobRunner:
    global runner
    if runner is None:
        runner = JobRunner()
    return runner
