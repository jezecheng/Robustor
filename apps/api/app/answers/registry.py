"""Install answer handlers into B2's existing dispatcher, never create a pool."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .errors import AnswerError

RECOGNIZE_KIND = "answer_recognize"
VERIFY_KIND = "answer_verify"


@dataclass(frozen=True)
class DispatcherBinding:
    enqueue: Callable[[str], bool]
    pool_name: str


_binding: DispatcherBinding | None = None


def install_registry(
    register_handler: Callable[[str, Callable[..., None]], None], *,
    enqueue: Callable[[str], bool] | None = None, pool_name: str = "analysis",
) -> None:
    """B2 calls register_handler(kind, handler); handler accepts (id, stop_event).

    enqueue must delegate to B2 dispatch and report acceptance. No worker is
    started here. B2 owns capacity, stop/cancel/retry, persistence and recovery.
    """
    global _binding
    from .workers import run_recognition, run_verification

    if not pool_name:
        raise ValueError("an existing pool_name is required")
    if enqueue is None:
        from ..ingest.dispatcher import dispatch

        enqueue = dispatch
    register_handler(RECOGNIZE_KIND, run_recognition)
    register_handler(VERIFY_KIND, run_verification)
    _binding = DispatcherBinding(enqueue, pool_name)


def require_dispatcher() -> DispatcherBinding:
    if _binding is None:
        raise AnswerError(409, "answer_dispatcher_unavailable", "图片答案任务尚未接入统一任务池，请等待服务接线完成")
    return _binding


def enqueue_recognition(job_id: str) -> bool:
    return bool(require_dispatcher().enqueue(job_id))


def enqueue_verification(job_id: str) -> bool:
    return bool(require_dispatcher().enqueue(job_id))
