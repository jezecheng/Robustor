"""任务队列管理：threading.Queue + 单线程 Worker。

提供：
- enqueue()         入队任务
- cancel_job()      取消任务
- is_cancelled()    检查任务是否被取消
- clear_cancelled() 清除取消标志
- get_queue_status() 获取队列状态
"""

from __future__ import annotations

import logging
import queue
import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .worker import _loop

logger = logging.getLogger(__name__)

_QUEUE: "queue.Queue[str]" = queue.Queue()
_WORKER: threading.Thread | None = None
_LOCK = threading.Lock()

# 任务取消标志：被标记的 job_id 在处理时会检查并中止
_CANCELLED: set[str] = set()
_CANCELLED_LOCK = threading.Lock()


def enqueue(job_id: str) -> None:
    """将任务入队，自动启动 Worker（如未运行）。"""
    _ensure_worker()
    _QUEUE.put(job_id)


def cancel_job(job_id: str) -> bool:
    """取消任务。
    
    如果任务在队列中等待，直接标记为 cancelled；
    如果正在运行，设置取消标志，worker 会在检查点中止。
    
    返回 True 表示成功发起取消（不保证立即生效），
    False 表示任务不存在或已完成。
    """
    from ..db import SessionLocal
    from ..models import Job
    from .payload import cleanup_payload
    from .worker import _Reporter

    session = SessionLocal()
    try:
        job = session.get(Job, job_id)
        if job is None:
            return False

        if job.status in ("done", "failed", "cancelled"):
            return False

        # 设置取消标志
        with _CANCELLED_LOCK:
            _CANCELLED.add(job_id)

        # 如果任务还在排队，直接标记为 cancelled
        if job.status == "queued":
            job.status = "cancelled"
            job.error = "用户取消"
            session.add(job)
            session.commit()
            _Reporter(session, job)("任务已取消", level="warn")
            cleanup_payload(job_id)
            return True

        # 如果正在运行，标记取消请求（worker 会检查并中止）
        _Reporter(session, job)("收到取消请求，正在中止...", level="warn")
        return True
    finally:
        session.close()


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
    return {
        "queue_size": _QUEUE.qsize(),
        "worker_alive": _WORKER is not None and _WORKER.is_alive(),
        "cancelled_count": len(_CANCELLED),
    }


def _ensure_worker() -> None:
    """确保 Worker 线程已启动。"""
    global _WORKER
    with _LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            return
        from .worker import _loop
        _WORKER = threading.Thread(target=_loop, name="ingest-worker", daemon=True)
        _WORKER.start()


def _get_queue() -> "queue.Queue[str]":
    """获取队列实例（供 worker 使用）。"""
    return _QUEUE
