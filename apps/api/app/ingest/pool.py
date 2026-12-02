"""Bounded in-process worker transport, not a second task state/runtime.

The database remains the durable queue.  A pool only deduplicates dispatches in
this process and runs handlers; JobRun, cancellation and recovery decisions are
owned by app.tasks.runtime.  Daemon threads and bounded shutdown avoid the
ThreadPoolExecutor atexit join of never-ending consumers.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

logger = logging.getLogger(__name__)

Handler = Callable[..., None]
_SENTINEL = object()


@dataclass(frozen=True)
class DispatchToken:
    job_id: str
    run_id: str | None = None


class PoolStopping(RuntimeError):
    """A previous generation has not finished its in-flight call yet."""


class WorkerPool:
    def __init__(self, name: str, capacity: int, handler: Handler) -> None:
        if capacity < 1:
            raise ValueError("worker capacity must be positive")
        self.name = name
        self.capacity = capacity
        self.handler = handler
        self._lock = threading.RLock()
        self._queue: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._pending: dict[DispatchToken, None] = {}
        self._running: dict[DispatchToken, None] = {}
        self._closed = False

    @property
    def queue(self) -> queue.Queue:
        return self._queue

    @property
    def stop_event(self) -> threading.Event:
        return self._stop

    def start(self) -> None:
        with self._lock:
            alive = [thread for thread in self._threads if thread.is_alive()]
            if alive:
                if self._stop.is_set():
                    raise PoolStopping("worker pool is shutting down")
                return
            self._closed = False
            if self._stop.is_set():
                self._queue = queue.Queue()
                self._stop = threading.Event()
                self._pending.clear()
                self._running.clear()
            self._threads = [
                threading.Thread(
                    target=self._loop,
                    args=(self._queue, self._stop),
                    name=f"{self.name}-{index + 1}",
                    daemon=True,
                )
                for index in range(self.capacity)
            ]
            for thread in self._threads:
                thread.start()

    def enqueue(self, job_id: str, *, run_id: str | None = None) -> bool:
        if not job_id:
            raise ValueError("job_id is required")
        with self._lock:
            if self._closed:
                raise PoolStopping("worker pool is closed; start it explicitly at lifespan startup")
            self.start()
            token = DispatchToken(job_id, run_id)
            if token in self._pending:
                return False
            self._pending[token] = None
            self._queue.put(token)
            return True

    def _loop(self, work_queue: queue.Queue, stop: threading.Event) -> None:
        while True:
            item = work_queue.get()
            try:
                if item is _SENTINEL:
                    return
                with self._lock:
                    if stop.is_set():
                        self._pending.pop(item, None)
                        continue
                    self._running[item] = None
                try:
                    if item.run_id is None:
                        self.handler(item.job_id, stop)
                    else:
                        self.handler(item.job_id, stop, run_id=item.run_id)
                except Exception:  # One bad job must not kill a consumer.
                    logger.exception("%s worker crashed for job %s", self.name, item.job_id)
                finally:
                    with self._lock:
                        self._running.pop(item, None)
                        self._pending.pop(item, None)
            finally:
                work_queue.task_done()

    def shutdown(self, *, wait: bool = True, timeout: float = 10.0) -> bool:
        """Stop dispatch, wake idle consumers, and request cooperative interruption.

        Returns False if an external call is still in flight.  That is not a
        cancellation acknowledgement, and a new pool generation cannot start
        until those handlers exit.  Unstarted jobs remain queued in the DB.
        """
        with self._lock:
            self._closed = True
            if not self._stop.is_set():
                self._stop.set()
                # Discard transport entries only; never delete payload or DB jobs.
                while True:
                    try:
                        item = self._queue.get_nowait()
                    except queue.Empty:
                        break
                    if item is not _SENTINEL:
                        self._pending.pop(item, None)
                    self._queue.task_done()
                for _ in self._threads:
                    self._queue.put(_SENTINEL)
            threads = list(self._threads)
        if wait:
            deadline = time.monotonic() + max(0.0, timeout)
            for thread in threads:
                if thread is not threading.current_thread():
                    thread.join(max(0.0, deadline - time.monotonic()))
        return not any(thread.is_alive() for thread in threads)

    def snapshot(self) -> dict:
        with self._lock:
            queued = [token for token in self._pending if token not in self._running]
            running = list(self._running)
            return {
                "kind": self.name,
                "capacity": self.capacity,
                "queued": len(queued),
                "running": len(running),
                "queued_job_ids": [token.job_id for token in queued],
                "running_job_ids": [token.job_id for token in running],
                "queued_run_ids": [token.run_id for token in queued],
                "running_run_ids": [token.run_id for token in running],
                "coordinator_job_ids": [],
                "worker_alive": any(thread.is_alive() for thread in self._threads),
                "stopping": self._stop.is_set(),
            }
