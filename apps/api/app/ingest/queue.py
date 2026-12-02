"""Ingest transport facade with atomic dispatch deduplication and shutdown."""

from __future__ import annotations

import logging
import os
import queue
import threading

from .pool import WorkerPool

logger = logging.getLogger(__name__)

# 并行 Worker 数量，可通过环境变量配置
MAX_WORKERS = int(os.environ.get("INGEST_WORKERS", "4"))

def _handle(job_id: str, stop_event: threading.Event, *, run_id: str | None = None) -> None:
    from .dispatcher import run_handler

    run_handler(job_id, run_id=run_id, stop_event=stop_event, pool="ingest")


_POOL = WorkerPool("ingest", MAX_WORKERS, _handle)

# 任务取消标志：被标记的 job_id 在处理时会检查并中止
_CANCELLED: set[str] = set()
_CANCELLED_LOCK = threading.Lock()


def enqueue(job_id: str, *, run_id: str | None = None, session_factory=None) -> bool:
    """Return False if this job is already queued/running in this process."""
    if run_id is None:
        from ..models import Job

        factory = session_factory
        if factory is None:
            from ..db import SessionLocal

            factory = SessionLocal
        with factory() as session:
            job = session.get(Job, job_id)
            if job is None or not job.current_run_id:
                return False
            run_id = job.current_run_id
    return _POOL.enqueue(job_id, run_id=run_id)


def cancel_job(job_id: str) -> bool:
    """Legacy API adapter: B3 intent first, then B2 propagation, never direct state writes."""
    from ..db import SessionLocal
    from ..models import Job
    from ..tasks import runtime
    from .dispatcher import cancel_task

    with SessionLocal() as session:
        job = session.get(Job, job_id)
        if job is None or not job.current_run_id or job.status not in ("queued", "running", "cancel_requested"):
            return False
        run_id = job.current_run_id
    result = runtime.request_cancel(job_id, run_id=run_id, session_factory=SessionLocal)
    return result["status"] == "cancel_requested" and cancel_task(job_id, session_factory=SessionLocal)


def is_cancelled(job_id: str) -> bool:
    """检查任务是否被取消（供 worker 在处理过程中检查）。"""
    with _CANCELLED_LOCK:
        return job_id in _CANCELLED


def clear_cancelled(job_id: str) -> None:
    """清除取消标志。"""
    with _CANCELLED_LOCK:
        _CANCELLED.discard(job_id)


def get_queue_status() -> dict:
    """获取队列状态。"""
    snapshot = _POOL.snapshot()
    return {
        **snapshot,
        "queue_size": snapshot["queued"],
        "worker_count": MAX_WORKERS,
        "cancelled_count": len(_CANCELLED),
    }


def _ensure_workers() -> None:
    """确保 Worker 池已启动。"""
    _POOL.start()


def _get_queue() -> "queue.Queue[str]":
    """获取队列实例（供 worker 使用）。"""
    return _POOL.queue


def start_workers() -> None:
    _POOL.start()


def shutdown(*, wait: bool = True, timeout: float = 10.0) -> bool:
    return _POOL.shutdown(wait=wait, timeout=timeout)


def signal_cancel(job_id: str) -> None:
    """Wake cooperative checks after B3 has persisted cancel_requested."""
    with _CANCELLED_LOCK:
        _CANCELLED.add(job_id)
