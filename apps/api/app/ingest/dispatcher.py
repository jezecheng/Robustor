"""Run-aware transport registry; admission/runtime controllers are not duplicated.

All handlers share the two existing pools. Registration performs no I/O and does
not start consumers. B3/B1 commit guarded JobRuns before dispatch; B3 persists
cancel intent before propagation. No raw retry primitive is registered as a
controller that creates operations/runs.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from ..db import SessionLocal
from ..models import Job
from ..observability.session import SessionFactory
from .pool import PoolStopping

PoolName = Literal["ingest", "analysis"]


class JobHandler(Protocol):
    def __call__(self, job_id: str, *, run_id: str | None = None,
                 stop_event: threading.Event | None = None) -> None: ...


class HandlerUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class HandlerBinding:
    handler: JobHandler
    pool: PoolName


def _ingest(job_id: str, *, run_id: str | None = None, stop_event: threading.Event | None = None) -> None:
    from .worker import _run_job

    _run_job(job_id, run_id=run_id, stop_event=stop_event)


def _analysis(job_id: str, *, run_id: str | None = None, stop_event: threading.Event | None = None) -> None:
    from ..exam.analysis_queue import _run_analyze_problem

    _run_analyze_problem(job_id, run_id=run_id, stop_event=stop_event)


_LOCK = threading.RLock()
_BUILTINS = frozenset({"ingest", "analyze_problem"})
_HANDLERS = {
    "ingest": HandlerBinding(_ingest, "ingest"),
    "analyze_problem": HandlerBinding(_analysis, "analysis"),
}
_CONTROLLERS: tuple[Callable | None, Callable | None] | None = None


def register_handler(kind: str, handler: JobHandler, *, pool: PoolName = "analysis") -> None:
    """Install run_*(job_id, *, run_id=None, stop_event=None) before admission.

    Handler owns exactly one B3 claim and the guarded business transaction, and
    checks persistent cancel_requested (shutdown's stop_event is not cancellation).
    Registering the same callable twice is idempotent; replacing another owner is
    rejected. Image plugins use answer_recognize/answer_verify in analysis.
    """
    if not kind or kind == "analyze" or pool not in ("ingest", "analysis") or not callable(handler):
        raise ValueError("invalid task handler registration")
    binding = HandlerBinding(handler, pool)
    with _LOCK:
        existing = _HANDLERS.get(kind)
        if existing is not None and existing != binding:
            raise ValueError("task kind already has an installed handler")
        _HANDLERS[kind] = binding
        controllers = _CONTROLLERS
    if controllers is not None:
        install_pool_adapters(cancel_controller=controllers[0], retry_controller=controllers[1])


def unregister_handler(kind: str) -> None:
    """Plugin teardown/testing only; built-in owners cannot be removed."""
    if kind in _BUILTINS:
        raise ValueError("cannot unregister a built-in task handler")
    with _LOCK:
        _HANDLERS.pop(kind, None)
        controllers = _CONTROLLERS
    if controllers is not None:
        install_pool_adapters(cancel_controller=controllers[0], retry_controller=controllers[1])


def registered_kinds(pool: PoolName) -> list[str]:
    with _LOCK:
        return sorted(kind for kind, binding in _HANDLERS.items() if binding.pool == pool)


def _binding(kind: str) -> HandlerBinding:
    with _LOCK:
        binding = _HANDLERS.get(kind)
    if binding is None:
        raise HandlerUnavailable(f"task handler is not installed for {kind}")
    return binding


def run_handler(job_id: str, *, run_id: str | None, stop_event: threading.Event, pool: PoolName) -> None:
    with SessionLocal() as session:
        job = session.get(Job, job_id)
        if job is None:
            return
        binding = _binding(job.job_kind)
    if binding.pool != pool:
        raise HandlerUnavailable("task was dispatched to the wrong pool")
    binding.handler(job_id, run_id=run_id, stop_event=stop_event)


def _enqueue(job_id: str, pool: PoolName, *, session_factory: SessionFactory | None = None) -> bool:
    if pool == "ingest":
        from .queue import enqueue

        return enqueue(job_id) if session_factory is None else enqueue(job_id, session_factory=session_factory)
    from ..exam.analysis_queue import enqueue_analysis

    return enqueue_analysis(job_id) if session_factory is None else enqueue_analysis(job_id, session_factory=session_factory)


def dispatch(job_id: str, *, session_factory: SessionFactory | None = None) -> bool:
    """Push a committed, B3-enrolled job to its pool.

    The caller commits (runtime.enqueue + queue guard), then calls dispatch with
    the same session factory it committed through so the transport reads the job
    from the correct engine. The pool deduplicates by the actual run id.
    """
    factory = session_factory or SessionLocal
    with factory() as session:
        job = session.get(Job, job_id)
        if job is None:
            return False
        kind, operation_id = job.job_kind, job.operation_id
        if job.status != "queued" and not (kind == "analyze" and job.status == "running"):
            return False
        if kind == "analyze":
            children = [child.id for child in session.query(Job).filter(
                Job.parent_job_id == job_id, Job.operation_id == operation_id, Job.status == "queued",
            ).order_by(Job.queued_at, Job.id).all()]
        else:
            children = None
    if children is not None:
        return bool(enqueue_generation(children, session_factory=session_factory))
    return _enqueue(job_id, _binding(kind).pool)


def enqueue_generation(job_ids: Sequence[str], *, session_factory: SessionFactory | None = None) -> int:
    return sum(dispatch(job_id, session_factory=session_factory) for job_id in dict.fromkeys(job_ids))


def cancel_task(job_id: str, *, session_factory: SessionFactory | None = None) -> bool:
    """Propagate intent only; a worker acknowledges its real safe stop via B3."""
    factory = session_factory or SessionLocal
    with factory() as session:
        job = session.get(Job, job_id)
        if job is None or job.status != "cancel_requested":
            return False
        kind, operation_id = job.job_kind, job.operation_id
        children = [child.id for child in session.query(Job).filter(
            Job.parent_job_id == job_id, Job.operation_id == operation_id,
        ).all()] if kind == "analyze" else None
        not_started = job.started_at is None
    if children is not None:
        for child_id in children:
            cancel_task(child_id, session_factory=factory)
        return True
    binding = _binding(kind)
    if binding.pool == "ingest":
        from .queue import signal_cancel
    else:
        from ..exam.analysis_queue import signal_cancel
    signal_cancel(job_id)
    if not_started:
        # Dispatch a cancellation acknowledgement on the existing pool if the
        # durable queued job was never put in memory. This still performs no
        # state transition or HTTP here, and deduplicates an existing entry.
        try:
            _enqueue(job_id, binding.pool, session_factory=factory)
        except PoolStopping:
            pass  # Remains cancel_requested until a real worker/recovery stops it.
    return True


def retry_task(job_id: str, *, session_factory: SessionFactory | None = None) -> bool:
    """Primitive only: B3/B1 already committed a linked operation/new queued run."""
    return dispatch(job_id, session_factory=session_factory)


def install_pool_adapters(*, cancel_controller: Callable[[str], Any] | None = None,
                          retry_controller: Callable[..., Any] | None = None) -> None:
    """Connect B3 capacity/FIFO reads and ONLY explicitly supplied controllers.

    Never pass cancel_task/retry_task here: these are propagation primitives,
    not controllers doing cancellation intent or lifecycle/version/retry guards.
    """
    global _CONTROLLERS
    if cancel_controller is cancel_task or retry_controller is retry_task:
        raise ValueError("raw B2 primitives are not B3 controllers")
    from ..tasks.dispatcher import register_pool
    from .queue import get_queue_status
    from ..exam.analysis_queue import get_analysis_queue_status

    with _LOCK:
        _CONTROLLERS = (cancel_controller, retry_controller)
        ingest_kinds = registered_kinds("ingest")
        analysis_kinds = [*registered_kinds("analysis"), "analyze"]
        register_pool("ingest", kinds=ingest_kinds, snapshot=get_queue_status,
                      cancel=cancel_controller, retry=retry_controller)
        register_pool("analysis", kinds=analysis_kinds, snapshot=get_analysis_queue_status,
                      cancel=cancel_controller, retry=retry_controller)


def start_workers() -> None:
    from .queue import start_workers as start_ingest
    from ..exam.analysis_queue import start_analysis_workers

    start_ingest()
    start_analysis_workers()


def shutdown_workers(*, wait: bool = True, timeout: float = 10.0) -> dict[str, bool]:
    from .queue import shutdown
    from ..exam.analysis_queue import shutdown_analysis

    shutdown(wait=False)
    shutdown_analysis(wait=False)
    deadline = time.monotonic() + max(0.0, timeout)
    return {
        "ingest": shutdown(wait=wait, timeout=max(0.0, deadline - time.monotonic())),
        "analysis": shutdown_analysis(wait=wait, timeout=max(0.0, deadline - time.monotonic())),
    }


def queue_snapshot() -> list[dict]:
    from .queue import get_queue_status
    from ..exam.analysis_queue import get_analysis_queue_status

    return [get_queue_status(), get_analysis_queue_status()]
