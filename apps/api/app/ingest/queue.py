"""任务队列管理：threading.Queue + 多线程 Worker 池。

提供：
- enqueue()         入队任务
- cancel_job()      取消任务
- is_cancelled()    检查任务是否被取消
- clear_cancelled() 清除取消标志
- get_queue_status() 获取队列状态
"""

from __future__ import annotations

import logging
import os
import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .worker import _loop

logger = logging.getLogger(__name__)

# 并行 Worker 数量，可通过环境变量配置
MAX_WORKERS = int(os.environ.get("INGEST_WORKERS", "4"))

_QUEUE: "queue.Queue[str]" = queue.Queue()
_EXECUTOR: ThreadPoolExecutor | None = None
_LOCK = threading.Lock()

# 任务取消标志：被标记的 job_id 在处理时会检查并中止
_CANCELLED: set[str] = set()
_CANCELLED_LOCK = threading.Lock()


def enqueue(job_id: str) -> None:
    """将任务入队，自动启动 Worker 池（如未运行）。"""
    _ensure_workers()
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
        "worker_alive": _EXECUTOR is not None,
        "worker_count": MAX_WORKERS,
        "cancelled_count": len(_CANCELLED),
    }


def _ensure_workers() -> None:
    """确保 Worker 池已启动。"""
    global _EXECUTOR
    with _LOCK:
        if _EXECUTOR is not None:
            return
        from .worker import _loop
        _EXECUTOR = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="ingest-")
        # 启动消费线程
        for _ in range(MAX_WORKERS):
            _EXECUTOR.submit(_loop)
        logger.info("Ingest worker pool started with %d workers", MAX_WORKERS)


def _get_queue() -> "queue.Queue[str]":
    """获取队列实例（供 worker 使用）。"""
    return _QUEUE
