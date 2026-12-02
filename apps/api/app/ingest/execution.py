"""Worker-side B3 hook/heartbeat adapter, not another persistent task runtime."""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from sqlalchemy.orm import Session

from ..models import Job, JobRun
from ..observability import capture_calls, mark_call_business
from ..observability.context import bind_context
from ..observability.session import SessionFactory
from ..tasks import runtime
from .control import AuditGap, CancelledException, InterruptedException
from .payload import atomic_bytes, payload_dir

logger = logging.getLogger(__name__)


def captured_fields(attempts: Sequence[Any]) -> dict[str, Any]:
    return {
        "request_ids": list(dict.fromkeys(attempt.request_id for attempt in attempts)),
        "call_ids": list(dict.fromkeys(attempt.call_id for attempt in attempts)),
        "audit_incomplete": any(attempt.audit_incomplete for attempt in attempts),
    }


def save_run_result(job_id: str, run_id: str, result: dict[str, Any]) -> None:
    if not run_id.isalnum() or len(run_id) > 128:
        raise ValueError("invalid run_id")
    path = payload_dir(job_id) / "runs" / run_id / "result.json"
    atomic_bytes(path, json.dumps(result, ensure_ascii=False, indent=2).encode())


class WorkerExecution:
    def __init__(self, snapshot: dict[str, Any], *, session_factory: SessionFactory,
                 stop_event: threading.Event | None = None, heartbeat_interval: float | None = None,
                 reuse_only: bool = False) -> None:
        self.snapshot = snapshot
        self.job_id = snapshot["job_id"]
        self.run_id = snapshot["run_id"]
        self.operation_id = snapshot["operation_id"]
        self.session_factory = session_factory
        self.stop_event = stop_event
        self.reuse_only = reuse_only
        self.heartbeat_interval = max(0.01, heartbeat_interval if heartbeat_interval is not None else
                                      float(os.environ.get("RB_WORKER_HEARTBEAT_SECONDS", "5")))
        self._heartbeat_stop = threading.Event()
        self._lost_run = threading.Event()
        self._heartbeat_thread: threading.Thread | None = None
        self._audit_gap = False
        self.call_ids: set[str] = set()
        self.request_ids: set[str] = set()
        self.attempts: dict[str, Any] = {}

    def __enter__(self) -> WorkerExecution:
        self._heartbeat_thread = threading.Thread(target=self._heartbeat_loop, daemon=True,
                                                  name=f"heartbeat-{self.job_id[:8]}-{self.run_id[:8]}")
        self._heartbeat_thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.stop_heartbeat()

    def _heartbeat_loop(self) -> None:
        while not self._heartbeat_stop.wait(self.heartbeat_interval):
            try:
                runtime.heartbeat(self.job_id, run_id=self.run_id, session_factory=self.session_factory)
            except runtime.InvalidTransition:
                self._lost_run.set()
                return
            except Exception:
                # Retrying liveness writes must never resend the external call.
                logger.warning("heartbeat write unavailable job=%s run=%s", self.job_id, self.run_id)

    def stop_heartbeat(self) -> None:
        self._heartbeat_stop.set()
        thread = self._heartbeat_thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    def check_control(self, *, allow_audit_gap: bool = False) -> None:
        if self.stop_event is not None and self.stop_event.is_set():
            raise InterruptedException("服务正在关闭，原文件和已收到响应会保留")
        if self._lost_run.is_set():
            raise runtime.StaleRun("worker no longer owns an active run")
        with self.session_factory() as session:
            job = session.get(Job, self.job_id)
            run = session.get(JobRun, self.run_id)
            if job is None or job.current_run_id != self.run_id or run is None:
                raise runtime.StaleRun("worker belongs to an older JobRun")
            if run.status == "cancel_requested":
                raise CancelledException("取消请求已到达安全检查点")
            if run.status != "running":
                raise runtime.StaleRun("worker run is no longer active")
        if self._audit_gap and not allow_audit_gap:
            raise AuditGap("响应已收到，但请求审计尚未闭合；不会自动重发")

    def __call__(self, message: str, level: str = "info") -> None:
        self.event(message, level=level)

    def event(self, message: str, *, level: str = "info", code: str | None = None,
              data: dict | None = None) -> dict:
        return runtime.event(self.job_id, message, level="warning" if level == "warn" else level,
                             code=code, data=data, run_id=self.run_id, session_factory=self.session_factory)

    def stage(self, name: str, *, total_units: int | None = None, unit_type: str | None = None) -> dict:
        self.check_control()
        self.snapshot = runtime.stage(self.job_id, name, run_id=self.run_id, total_units=total_units,
                                      unit_type=unit_type, session_factory=self.session_factory)
        return self.snapshot

    def progress(self, *, total_units: int | None = None, succeeded_units: int | None = None,
                 failed_units: int | None = None, skipped_units: int | None = None,
                 unit_type: str | None = None) -> dict:
        self.check_control()
        self.snapshot = runtime.progress(self.job_id, run_id=self.run_id, total_units=total_units,
                                         succeeded_units=succeeded_units, failed_units=failed_units,
                                         skipped_units=skipped_units, unit_type=unit_type,
                                         session_factory=self.session_factory)
        return self.snapshot

    @contextmanager
    def capture_request(self, *, session: Session | None = None,
                        subject: str | None = None) -> Iterator[list[Any]]:
        self.check_control()
        if self.reuse_only:
            raise InterruptedException("本次恢复只允许复用已持久响应，不会发送新的收费请求")
        if session is not None:
            if session.new or session.dirty or session.deleted:
                raise RuntimeError("业务事务尚未释放，未调用模型")
            # A worker-owned read transaction may be open. Release it before
            # audit/runtime short transactions; never commit pending business.
            session.rollback()
        with runtime.request_context(self.job_id, run_id=self.run_id, session_factory=self.session_factory):
            with bind_context(subject=subject) if subject else _unchanged_context():
                with capture_calls() as attempts:
                    try:
                        yield attempts
                    finally:
                        fields = captured_fields(attempts)
                        self.call_ids.update(fields["call_ids"])
                        self.request_ids.update(fields["request_ids"])
                        self.attempts.update({attempt.request_id: attempt for attempt in attempts})
                        self._audit_gap = self._audit_gap or fields["audit_incomplete"]

    def settle_failed_attempts(self) -> None:
        """Failed HTTP/parse attempts never become applied successes."""
        for attempt in self.attempts.values():
            if attempt.fields.get("status") == "failed":
                attempt.mark_business("failed", application_status="not_requested")
                self._audit_gap = self._audit_gap or attempt.audit_incomplete

    def mark_business(self, call_ids: Sequence[str], status: str, *, application_status: str,
                      error: str | None = None) -> bool:
        """After the business commit only; retries are local writes, never HTTP."""
        successful = True
        for call_id in dict.fromkeys(call_ids):
            recorded = False
            for _ in range(3):
                try:
                    mark_call_business(call_id, status, application_status=application_status, error=error,
                                       session_factory=self.session_factory)
                    recorded = True
                    break
                except Exception:
                    continue
            successful = successful and recorded
        if not successful:
            self._audit_gap = True
            logger.warning("business audit deferred job=%s run=%s; no HTTP replay", self.job_id, self.run_id)
        return successful

    def finish(self, status: str, *, error: str | None = None,
               extracted_problem_count: int | None = None, extraction_ready: bool | None = None) -> dict:
        self.stop_heartbeat()
        self.snapshot = runtime.finish(self.job_id, status, run_id=self.run_id, error=error,
                                       extracted_problem_count=extracted_problem_count,
                                       extraction_ready=extraction_ready, session_factory=self.session_factory)
        return self.snapshot


@contextmanager
def _unchanged_context() -> Iterator[None]:
    yield


@contextmanager
def capture_request(ctx: Any) -> Iterator[list[Any]]:
    """Keep pure stage fixtures usable; production workers always supply execution."""
    if isinstance(ctx.reporter, WorkerExecution):
        with ctx.reporter.capture_request(session=ctx.session, subject=ctx.meta.get("subject")) as attempts:
            yield attempts
    else:
        with capture_calls() as attempts:
            yield attempts


def _ensure_enrolled(session: Session, job: Job) -> None:
    """Bootstrap a B3 operation/JobRun for a committed but un-enrolled queued job.

    Normal creation enrolls via runtime.enqueue before dispatch. A job that
    reaches the worker still queued without a current run (direct dispatch of a
    legacy/durable row) is enrolled here with the same flush-only API, so the
    worker always claims an actual JobRun instead of doing nothing.
    """
    from ..models import Document, Problem
    from .payload import read_meta
    from .transactions import serialize_writes

    serialize_writes(session)
    job = session.get(Job, job.id, populate_existing=True)
    if job.current_run_id:
        return
    document = session.get(Document, job.document_id) if job.document_id else None
    problem = session.get(Problem, job.problem_id) if job.problem_id else None
    try:
        meta = read_meta(job.id)
    except Exception:
        meta = {}
    is_ingest = job.job_kind == "ingest"
    subject = (document.subject if document else None) or meta.get("subject")
    operation = runtime.create_operation(
        session, kind="upload" if is_ingest else "generate",
        created_by=document.created_by if document else None,
        display_name=(document.source_name if document else meta.get("source_name")) or "任务",
        idempotency_key=f"worker-enroll-{job.id}",
        object_snapshot={"documents": [{"document_id": document.id, "source_name": document.source_name}] if document else []})
    runtime.enqueue(
        session, job, operation_id=operation.id,
        pool="ingest" if is_ingest else "analysis",
        unit_type="page" if is_ingest else "problem",
        total_units=(document.page_count or None) if (document and is_ingest) else (1 if job.job_kind == "analyze_problem" else None),
        scene="exam_extract" if is_ingest else "exam_analysis",
        subject=subject,
        provider_id=None if is_ingest else (meta.get("provider_id")),
        provider_name=None if is_ingest else (meta.get("provider_name")),
        model=None if is_ingest else (meta.get("model")))
    runtime.seal_operation(session, operation.id)
    session.commit()


def claim_execution(job_id: str, *, run_id: str | None = None,
                    session_factory: SessionFactory, stop_event: threading.Event | None = None,
                    heartbeat_interval: float | None = None) -> WorkerExecution | None:
    """B3 is the only claim authority. Duplicate/stale transport tokens do no work."""
    with session_factory() as session:
        job = session.get(Job, job_id)
        if job is None:
            return None
        if not job.current_run_id:
            if run_id is not None or job.status != "queued":
                return None
            _ensure_enrolled(session, job)
            job = session.get(Job, job_id, populate_existing=True)
            if job is None or not job.current_run_id:
                return None
        if run_id is not None and run_id != job.current_run_id:
            return None
        run_id = job.current_run_id
        run = session.get(JobRun, run_id)
        if run is None or run.status not in ("queued", "cancel_requested"):
            return None
        decision = runtime.recovery_decision(session, job_id)
        not_started = run.started_at is None
        requested_cancel = run.status == "cancel_requested"
    if requested_cancel:
        if not not_started:
            return None  # A live owner may still be waiting for the external call.
        if not decision["possible_charge"]:
            runtime.finish(job_id, "cancelled", run_id=run_id, error="取消已到达安全检查点，未发送模型请求",
                           session_factory=session_factory)
        else:
            runtime.finish(job_id, "interrupted", run_id=run_id, error="取消期间的外部调用结果可能未知，须确认可能收费后重试",
                           session_factory=session_factory)
        return None
    if decision["possible_charge"] or decision["action"] == "interrupt":
        runtime.finish(job_id, "interrupted", run_id=run_id,
                       error="已有未闭合或结果不确定的请求，可能已收费；不会自动重发，请在任务中心确认后重试",
                       session_factory=session_factory)
        return None
    try:
        snapshot = runtime.start(job_id, run_id=run_id, session_factory=session_factory)
    except runtime.InvalidTransition:
        # Cancellation can win between the read and atomic start. A never-
        # started run still needs its safe worker acknowledgement, not a stuck
        # cancel_requested or a second start.
        with session_factory() as session:
            job = session.get(Job, job_id)
            current = session.get(JobRun, run_id)
            acknowledge = bool(job and job.current_run_id == run_id and current and
                               current.status == "cancel_requested" and current.started_at is None)
        if acknowledge:
            return claim_execution(job_id, run_id=run_id, session_factory=session_factory,
                                   stop_event=stop_event, heartbeat_interval=heartbeat_interval)
        return None
    return WorkerExecution(snapshot, session_factory=session_factory, stop_event=stop_event,
                           heartbeat_interval=heartbeat_interval,
                           reuse_only=decision["action"] == "reuse_response_with_version_guard")


def assert_run_current(session: Session, job_id: str, run_id: str) -> Job:
    """Read-only run fence inside the already guarded B1 application transaction."""
    job = session.get(Job, job_id, populate_existing=True, with_for_update=True)
    run = session.get(JobRun, run_id, populate_existing=True, with_for_update=True)
    if job is None or job.current_run_id != run_id or run is None:
        raise runtime.StaleRun("result belongs to an older JobRun")
    if run.status == "cancel_requested":
        raise CancelledException("取消请求已到达提交检查点，保留响应候选")
    if run.status != "running":
        raise runtime.StaleRun("result run is no longer active")
    return job
