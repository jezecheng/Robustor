"""B2 worker hooks backed by the M0 AiOperation/JobRun models.

enqueue/create_operation use the caller's guarded business transaction and only
flush. Worker hooks open independent short transactions. No function invokes a
worker, replays HTTP, deletes history, or publishes a document.
"""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime
from typing import Any, Iterator

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..observability.context import bind_context
from ..observability.session import SessionFactory, independent_factory
from ..observability.time import db_utc, iso_utc, utcnow
from .state import ACTIVE, TERMINAL, aggregate_jobs, aggregate_status, execution_status, leaf_jobs


class RuntimeDependencyError(RuntimeError):
    """M0 has not yet been installed; do not invent a competing ORM model."""


class InvalidTransition(RuntimeError):
    pass


class StaleRun(InvalidTransition):
    pass


def _models():
    from .. import models

    missing = [name for name in ("AiOperation", "JobRun") if not hasattr(models, name)]
    if missing:
        raise RuntimeDependencyError("M0 models required: " + ", ".join(missing))
    return models.AiOperation, models.Job, models.JobRun, models.JobLog


@contextmanager
def _transaction(factory: SessionFactory | None = None) -> Iterator[Session]:
    with (factory or independent_factory())() as session:
        # Serialize state claims and max(seq)+1 on SQLite, also across processes.
        if session.get_bind().dialect.name == "sqlite":
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


def _units(run: Any) -> dict[str, Any]:
    return deepcopy(run.work_units or {})


def _run_snapshot(job: Any, run: Any) -> dict[str, Any]:
    units = _units(run)
    total = units.get("total")
    completed = sum(int(units.get(key) or 0) for key in ("succeeded", "failed", "skipped"))
    return {
        "id": job.id,
        "job_id": job.id,
        "run_id": run.id,
        "run_no": run.run_no,
        "operation_id": run.operation_id,
        "document_id": job.document_id,
        "problem_id": job.problem_id,
        "parent_job_id": job.parent_job_id,
        "kind": job.job_kind,
        "stage": run.stage or job.stage,
        "status": execution_status(run.status),
        "queued_at": iso_utc(run.queued_at),
        "started_at": iso_utc(run.started_at),
        "finished_at": iso_utc(run.finished_at),
        "heartbeat_at": iso_utc(run.heartbeat_at),
        "stage_started_at": iso_utc(run.stage_started_at),
        "stage_timings": deepcopy(run.stage_timings or []),
        "work_units": units,
        "work_unit_type": units.get("unit_type"),
        "total_units": total,
        "succeeded_units": int(units.get("succeeded") or 0),
        "failed_units": int(units.get("failed") or 0),
        "skipped_units": int(units.get("skipped") or 0),
        "real_progress": min(1.0, completed / total) if total else None,
        "error": run.error,
    }


def _sync_job(job: Any, run: Any, now: datetime) -> None:
    job.status = run.status
    job.queued_at = run.queued_at
    job.started_at = run.started_at
    job.finished_at = run.finished_at
    job.heartbeat_at = run.heartbeat_at
    job.stage_started_at = run.stage_started_at
    if run.stage:
        job.stage = run.stage
    job.updated_at = db_utc(now)
    units = _units(run)
    # These are M0's current-run derived snapshots, never business detail_json.
    for name, key in (("work_unit_type", "unit_type"), ("work_units_total", "total"),
                      ("work_units_succeeded", "succeeded"), ("work_units_failed", "failed"),
                      ("work_units_skipped", "skipped")):
        setattr(job, name, units.get(key))
    completed = sum(int(units.get(key) or 0) for key in ("succeeded", "failed", "skipped"))
    real = completed / units["total"] if units.get("total") else 0.0
    job.progress = 1.0 if run.status == "succeeded" else min(0.98, max(0.0, real))


def _event_in_session(
    session: Session, job_id: str, message: str, *, level: str = "info",
    code: str | None = None, data: dict | None = None, run_id: str | None = None,
    now: datetime | None = None,
) -> Any:
    _, _, _, JobLog = _models()
    seq = int(session.query(func.max(JobLog.seq)).filter(JobLog.job_id == job_id).scalar() or 0) + 1
    entry = JobLog(job_id=job_id, seq=seq, level=level, message=message[:4000],
                   created_at=db_utc(now or utcnow()))
    # Structured fields are supplied by M0; old JobLog still remains readable.
    if hasattr(JobLog, "event_type"):
        entry.event_type = code or "message"
    if hasattr(JobLog, "data_json"):
        from ..observability.redaction import redact

        entry.data_json = redact(data or {})
    if hasattr(JobLog, "run_id"):
        entry.run_id = run_id
        _, _, JobRun, _ = _models()
        run = session.get(JobRun, run_id) if run_id else None
        entry.operation_id = run.operation_id if run else None
    session.add(entry)
    session.flush()
    return entry


def create_operation(
    session: Session, *, kind: str, created_by: str | None = None,
    display_name: str = "", object_snapshot: dict | None = None,
    idempotency_key: str | None = None, root_operation_id: str | None = None,
    retry_of_operation_id: str | None = None, accepting_jobs: bool = False,
    retry_of_job_id: str | None = None,
    now: datetime | None = None,
) -> Any:
    """Flush only. The caller commits together with its lifecycle/queue guard."""
    AiOperation, _, _, _ = _models()
    from ..schemas import OperationKind
    from typing import get_args

    if kind not in get_args(OperationKind):
        raise ValueError("operation kind is not in the frozen M0 contract")
    if idempotency_key:
        existing = session.query(AiOperation).filter(
            AiOperation.client_idempotency_key == idempotency_key,
            AiOperation.created_by == created_by,
        ).first()
        if existing:
            return existing
    snapshot = deepcopy(object_snapshot or {})
    snapshot["accepting_jobs"] = accepting_jobs
    operation = AiOperation(kind=kind, created_by=created_by, display_name=display_name[:255],
                            created_at=db_utc(now or utcnow()), started_at=db_utc(now or utcnow()), status="queued",
                            object_snapshot_json=snapshot, client_idempotency_key=idempotency_key,
                            root_operation_id=root_operation_id,
                            retry_of_operation_id=retry_of_operation_id, retry_of_job_id=retry_of_job_id)
    session.add(operation)
    session.flush()
    return operation


def enqueue(
    session: Session, job: Any, *, operation_id: str, pool: str | None = None,
    unit_type: str | None = None, total_units: int | None = None,
    scene: str | None = None, provider_id: str | None = None,
    provider_name: str | None = None, model: str | None = None,
    subject: str | None = None, confirmed_uncertain: bool = False,
    now: datetime | None = None,
) -> Any:
    """Create a queued JobRun (flush only); a manual retry requires a new operation.

    Absolute counters start at zero for this run. Prior runs/attempts are untouched.
    Use the returned run.id in every worker hook to reject stale writes.
    """
    AiOperation, _, JobRun, _ = _models()
    timestamp = now or utcnow()
    if total_units is not None and (isinstance(total_units, bool) or total_units < 0):
        raise ValueError("total_units must be non-negative or unknown")
    operation = session.get(AiOperation, operation_id)
    if operation is None:
        raise InvalidTransition("operation does not exist")
    session.add(job)
    session.flush()
    current = session.get(JobRun, job.current_run_id) if job.current_run_id else None
    if current and execution_status(current.status) in ACTIVE:
        if current.operation_id == operation_id:
            return current
        raise InvalidTransition("an active job cannot be retried")
    if current and current.operation_id == operation_id:
        raise InvalidTransition("manual retry must create a new operation")
    if current and current.status == "interrupted" and not confirmed_uncertain:
        raise InvalidTransition("possible prior charge requires explicit retry confirmation")
    if current and not confirmed_uncertain:
        from ..models import AiUsageLog

        uncertain = session.query(AiUsageLog.id).filter(
            AiUsageLog.job_id == job.id, AiUsageLog.operation_id == current.operation_id,
            AiUsageLog.record_kind == "http_attempt",
            (AiUsageLog.request_finished_at.is_(None) |
             (AiUsageLog.response_snapshot_json["payload"]["external_outcome"].as_string() == "unknown")),
        ).first()
        if uncertain:
            raise InvalidTransition("unclosed external attempt requires possible-charge confirmation")
    run_no = int(session.query(func.max(JobRun.run_no)).filter(JobRun.job_id == job.id).scalar() or 0) + 1
    from ..models import Document, Problem

    document = session.get(Document, job.document_id) if job.document_id else None
    problem = session.get(Problem, job.problem_id) if job.problem_id else None
    run = JobRun(job_id=job.id, operation_id=operation_id, run_no=run_no, status="queued",
                 queued_at=db_utc(timestamp), stage=job.stage, stage_timings=[], work_units={
                     "unit_type": unit_type, "total": total_units,
                     "succeeded": 0, "failed": 0, "skipped": 0,
                     "pool": pool, "scene": scene, "provider_id": provider_id,
                     "provider_name": provider_name, "model": model, "subject": subject,
                     "job_snapshot": {"id": job.id, "kind": job.job_kind,
                                      "document_id": job.document_id, "problem_id": job.problem_id,
                                      "parent_job_id": job.parent_job_id,
                                      "source_name": document.source_name if document else None,
                                      "subject": subject or (document.subject if document else None),
                                      "problem_number": problem.number if problem else None},
                 })
    session.add(run)
    session.flush()
    job.current_run_id = run.id
    job.operation_id = operation_id
    job.error = None
    _sync_job(job, run, timestamp)
    operation.status = "queued"
    operation.finished_at = None
    _event_in_session(session, job.id, "任务已排队", code="queued", run_id=run.id, now=timestamp)
    session.flush()
    return run


def _current(session: Session, job_id: str, run_id: str | None) -> tuple[Any, Any]:
    _, Job, JobRun, _ = _models()
    job = session.get(Job, job_id, with_for_update=True)
    if job is None:
        raise InvalidTransition("job does not exist")
    if not job.current_run_id:
        raise InvalidTransition("job must be enrolled with enqueue before execution")
    if run_id is not None and run_id != job.current_run_id:
        raise StaleRun("worker belongs to an older JobRun")
    run = session.get(JobRun, job.current_run_id)
    if run is None:
        raise InvalidTransition("current JobRun does not exist")
    return job, run


def start(job_id: str, *, run_id: str | None = None, now: datetime | None = None,
          session_factory: SessionFactory | None = None) -> dict[str, Any]:
    """Atomically claim a queued run. Calling start twice does not claim it twice."""
    timestamp = now or utcnow()
    with _transaction(session_factory) as session:
        job, run = _current(session, job_id, run_id)
        if run.status != "queued":
            raise InvalidTransition(f"cannot start a {run.status} run")
        run.status = "running"
        run.started_at = db_utc(timestamp)
        run.heartbeat_at = db_utc(timestamp)
        _sync_job(job, run, timestamp)
        _event_in_session(session, job_id, "任务开始执行", code="started", run_id=run.id, now=timestamp)
        _refresh_ancestors(session, job, timestamp)
        result = _run_snapshot(job, run)
    return result


def _active(run: Any) -> None:
    if run.status not in ("running", "cancel_requested"):
        raise InvalidTransition(f"worker cannot update a {run.status} run")


def stage(job_id: str, stage_name: str, *, run_id: str, total_units: int | None = None,
          unit_type: str | None = None, stage_bounds: tuple[float, float] | None = None,
          now: datetime | None = None,
          session_factory: SessionFactory | None = None) -> dict[str, Any]:
    """Record real stage boundaries. Repeating the same current stage is idempotent."""
    timestamp = now or utcnow()
    with _transaction(session_factory) as session:
        job, run = _current(session, job_id, run_id)
        _active(run)
        entries = deepcopy(run.stage_timings or [])
        changed = not entries or entries[-1]["stage"] != stage_name
        if changed:
            if entries and entries[-1].get("finished_at") is None:
                entries[-1]["finished_at"] = iso_utc(timestamp)
                started_at = datetime.fromisoformat(entries[-1]["started_at"].replace("Z", "+00:00"))
                from ..observability.time import aware_utc

                entries[-1]["duration_seconds"] = max(0.0, (aware_utc(timestamp) - started_at).total_seconds())
            entries.append({"stage": stage_name, "started_at": iso_utc(timestamp), "finished_at": None})
            run.stage_timings = entries
            run.stage_started_at = db_utc(timestamp)
            _event_in_session(session, job_id, f"进入阶段：{stage_name}", code="stage_started",
                              data={"stage": stage_name}, run_id=run.id, now=timestamp)
        job.stage = stage_name
        run.stage = stage_name
        units = _units(run)
        if total_units is not None:
            _set_counts(units, total_units=total_units)
        if unit_type is not None:
            units["unit_type"] = unit_type
        if stage_bounds is not None:
            if not 0 <= stage_bounds[0] < stage_bounds[1] <= 1:
                raise ValueError("stage_bounds must be an increasing range within 0..1")
            units["stage_bounds"] = list(stage_bounds)
        elif changed:
            # Never carry another stage's smoothing boundary into the next stage.
            units.pop("stage_bounds", None)
        run.work_units = units
        run.heartbeat_at = db_utc(timestamp)
        _sync_job(job, run, timestamp)
        result = _run_snapshot(job, run)
    return result


def _set_counts(units: dict, *, total_units: int | None = None,
                succeeded_units: int | None = None, failed_units: int | None = None,
                skipped_units: int | None = None) -> None:
    for key, value in (("total", total_units), ("succeeded", succeeded_units),
                       ("failed", failed_units), ("skipped", skipped_units)):
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("work counters must be non-negative integers")
        if key != "total" and value < int(units.get(key) or 0):
            raise ValueError("absolute work counters cannot move backwards within a run")
        units[key] = value
    completed = sum(int(units.get(key) or 0) for key in ("succeeded", "failed", "skipped"))
    if units.get("total") is not None and completed > units["total"]:
        raise ValueError("completed work cannot exceed known total")


def progress(job_id: str, *, run_id: str, total_units: int | None = None,
             succeeded_units: int | None = None, failed_units: int | None = None,
             skipped_units: int | None = None, unit_type: str | None = None,
             now: datetime | None = None,
             session_factory: SessionFactory | None = None) -> dict[str, Any]:
    """Absolute, idempotent real counts (success/failure/skip remain separate)."""
    timestamp = now or utcnow()
    with _transaction(session_factory) as session:
        job, run = _current(session, job_id, run_id)
        _active(run)
        units = _units(run)
        _set_counts(units, total_units=total_units, succeeded_units=succeeded_units,
                    failed_units=failed_units, skipped_units=skipped_units)
        if unit_type is not None:
            units["unit_type"] = unit_type
        run.work_units = units
        run.heartbeat_at = db_utc(timestamp)
        _sync_job(job, run, timestamp)
        _refresh_ancestors(session, job, timestamp)
        result = _run_snapshot(job, run)
    return result


def heartbeat(job_id: str, *, run_id: str, now: datetime | None = None,
              session_factory: SessionFactory | None = None) -> dict[str, Any]:
    """Liveness only; it is not evidence that the provider has answered."""
    timestamp = now or utcnow()
    with _transaction(session_factory) as session:
        job, run = _current(session, job_id, run_id)
        _active(run)
        run.heartbeat_at = db_utc(timestamp)
        _sync_job(job, run, timestamp)
        _refresh_ancestors(session, job, timestamp)
        result = _run_snapshot(job, run)
    return result


def finish(job_id: str, status: str, *, run_id: str, error: str | None = None,
           extracted_problem_count: int | None = None, extraction_ready: bool | None = None,
           now: datetime | None = None,
           session_factory: SessionFactory | None = None) -> dict[str, Any]:
    """Terminal fact, called after B1's guarded result transaction has completed."""
    if status not in TERMINAL:
        raise ValueError("finish requires a terminal execution status")
    if extracted_problem_count is not None and (isinstance(extracted_problem_count, bool) or
                                               not isinstance(extracted_problem_count, int) or extracted_problem_count < 0):
        raise ValueError("extracted_problem_count must be a non-negative fact or unknown")
    if extraction_ready is not None and not isinstance(extraction_ready, bool):
        raise ValueError("extraction_ready must be a boolean fact or unknown")
    timestamp = now or utcnow()
    with _transaction(session_factory) as session:
        job, run = _current(session, job_id, run_id)
        if run.status in TERMINAL:
            if run.status != status:
                raise InvalidTransition("a terminal run cannot change its outcome")
            return _run_snapshot(job, run)
        run.status = status
        run.finished_at = db_utc(timestamp)
        run.heartbeat_at = db_utc(timestamp)
        entries = deepcopy(run.stage_timings or [])
        if entries and entries[-1].get("finished_at") is None:
            entries[-1]["finished_at"] = iso_utc(timestamp)
            started_at = datetime.fromisoformat(entries[-1]["started_at"].replace("Z", "+00:00"))
            from ..observability.time import aware_utc

            entries[-1]["duration_seconds"] = max(0.0, (aware_utc(timestamp) - started_at).total_seconds())
        run.stage_timings = entries
        if extracted_problem_count is not None or extraction_ready is not None:
            units = _units(run)
            facts = dict(units.get("result_facts") or {})
            if extracted_problem_count is not None:
                facts["extracted_problem_count"] = extracted_problem_count
            if extraction_ready is not None:
                facts["extraction_ready"] = extraction_ready
            units["result_facts"] = facts
            run.work_units = units
        from ..observability.redaction import redact_text

        job.error = redact_text(error)[:500] if error else None
        run.error = job.error
        from ..models import AiUsageLog

        for request in session.query(AiUsageLog).filter(
            AiUsageLog.job_id == job.id, AiUsageLog.operation_id == run.operation_id,
            AiUsageLog.record_kind == "http_attempt", AiUsageLog.request_finished_at.is_(None),
        ).all():
            request.status = "interrupted" if status == "interrupted" else "unknown"
            request.application_status = "unknown"
            request.business_status = "unknown"
        _sync_job(job, run, timestamp)
        _event_in_session(session, job_id, "任务执行结束", code="finished",
                          data={"status": status, "error": job.error},
                          level="error" if status in ("failed", "interrupted") else "info",
                          run_id=run.id, now=timestamp)
        _refresh_ancestors(session, job, timestamp)
        result = _run_snapshot(job, run)
    return result


def event(job_id: str, message: str, *, level: str = "info", code: str | None = None,
          data: dict | None = None, run_id: str | None = None,
          now: datetime | None = None,
          session_factory: SessionFactory | None = None) -> dict[str, Any]:
    with _transaction(session_factory) as session:
        job, run = _current(session, job_id, run_id)
        from ..observability.redaction import redact_text

        row = _event_in_session(session, job.id, redact_text(message), level=level,
                                code=code, data=data, run_id=run.id, now=now)
        result = {"id": row.id, "job_id": job.id, "seq": row.seq,
                  "level": row.level, "message": row.message, "created_at": iso_utc(row.created_at)}
    return result


def _refresh_ancestors(session: Session, job: Any, now: datetime) -> None:
    AiOperation, Job, JobRun, _ = _models()
    session.flush()
    parent_id = job.parent_job_id
    seen: set[str] = set()
    while parent_id and parent_id not in seen:
        seen.add(parent_id)
        parent = session.get(Job, parent_id)
        if parent is None:
            break
        children = session.query(Job).filter(Job.parent_job_id == parent_id).all()
        if parent.current_run_id:
            parent_current_run = session.get(JobRun, parent.current_run_id)
            if parent_current_run:
                children = [child for child in children if child.operation_id == parent_current_run.operation_id]
        summary = aggregate_jobs(_snapshot_or_legacy(session, child) for child in children)
        parent.status = summary["status"]
        if parent.current_run_id:
            parent_run = session.get(JobRun, parent.current_run_id)
            if parent_run:
                parent_run.status = summary["status"]
                parent_run.heartbeat_at = db_utc(now)
                child_runs = [session.get(JobRun, child.current_run_id) for child in children if child.current_run_id]
                starts = [run.started_at for run in child_runs if run and run.started_at]
                if parent_run.started_at is None and starts:
                    parent_run.started_at = min(starts)
                parent_run.stage = "complete" if summary["status"] in TERMINAL else "analyze" if starts else "queued"
                parent_run.work_units = {**_units(parent_run), "unit_type": summary["work_unit_type"],
                                         "total": summary["total_units"],
                                         "succeeded": summary["succeeded_units"],
                                         "failed": summary["failed_units"], "skipped": summary["skipped_units"]}
                if summary["status"] in TERMINAL:
                    parent_run.finished_at = db_utc(now)
                _sync_job(parent, parent_run, now)
        parent_id = parent.parent_job_id
    session.flush()
    operation = session.get(AiOperation, job.operation_id) if job.operation_id else None
    if operation:
        refresh_operation(session, operation, now=now)


def refresh_operation(session: Session, operation: Any, *, now: datetime | None = None) -> None:
    """Aggregate real jobs and failed file receipts, without synthetic Jobs.

    A batch with one successful extraction and one unreceived PDF is partial,
    not successful just because the failed upload never created a worker Job.
    """
    _, Job, _, _ = _models()
    timestamp = now or utcnow()
    jobs = session.query(Job).filter(Job.operation_id == operation.id).all()
    statuses = [row["status"] for row in leaf_jobs(_snapshot_or_legacy(session, job) for job in jobs)]
    if operation.kind == "upload":
        items = (operation.detail_json or {}).get("upload_items", [])
        if not isinstance(items, list):
            raise InvalidTransition("upload receipts are not a valid list")
        statuses.extend("failed" for item in items if isinstance(item, dict) and item.get("status") == "failed")
    accepting = (operation.object_snapshot_json or {}).get("accepting_jobs", False) or (
        operation.kind == "upload" and operation.submission_completed_at is None)
    status = aggregate_status(statuses) if statuses else "queued" if accepting or operation.kind != "upload" else "succeeded"
    prior_status = operation.status
    operation.status = "running" if accepting and status in TERMINAL else status
    operation.finished_at = (operation.finished_at if prior_status == operation.status and operation.finished_at
                             else db_utc(timestamp)) if operation.status in TERMINAL else None
    session.flush()


def _snapshot_or_legacy(session: Session, job: Any) -> dict[str, Any]:
    _, _, JobRun, _ = _models()
    run = session.get(JobRun, job.current_run_id) if job.current_run_id else None
    if run:
        return _run_snapshot(job, run)
    return {"id": job.id, "parent_job_id": job.parent_job_id, "status": execution_status(job.status),
            "total_units": None, "work_unit_type": None, "succeeded_units": 0,
            "failed_units": 0, "skipped_units": 0, "legacy": True}


def seal_operation(session: Session, operation_id: str, *, now: datetime | None = None) -> None:
    """Close a multi-file receiving batch, flush only (no automatic publication)."""
    AiOperation, Job, _, _ = _models()
    operation = session.get(AiOperation, operation_id)
    if operation is None:
        raise InvalidTransition("operation does not exist")
    operation.object_snapshot_json = {**(operation.object_snapshot_json or {}), "accepting_jobs": False}
    operation.submission_completed_at = db_utc(now or utcnow())
    jobs = session.query(Job).filter(Job.operation_id == operation_id).all()
    if jobs:
        _refresh_ancestors(session, jobs[0], now or utcnow())
    else:
        refresh_operation(session, operation, now=now)
    session.flush()


@contextmanager
def request_context(job_id: str, *, run_id: str,
                    session_factory: SessionFactory | None = None) -> Iterator[Any]:
    """Bind this around each worker's AI calls; contexts never leak between jobs."""
    AiOperation, _, _, _ = _models()
    with (session_factory or independent_factory())() as session:
        job, run = _current(session, job_id, run_id)
        _active(run)
        operation = session.get(AiOperation, run.operation_id)
        units = _units(run)
        snapshot = units.get("job_snapshot", {})
        values = dict(operation_id=run.operation_id, job_id=job.id, run_id=run.id,
                      document_id=job.document_id, problem_id=job.problem_id,
                      operation_started_at=operation.started_at if operation else None,
                      subject=units.get("subject"),
                      document_name=snapshot.get("source_name"), problem_number=snapshot.get("problem_number"),
                      operation_kind=operation.kind if operation else None, parent_job_id=job.parent_job_id,
                      display_name=operation.display_name if operation else None)
    with bind_context(**values) as context:
        yield context


def release_to_queued(job_id: str, *, run_id: str, error: str | None = None,
                      now: datetime | None = None,
                      session_factory: SessionFactory | None = None) -> dict[str, Any]:
    """Revert a claimed run to queued without finishing or charging.

    For a safe no-op where the worker refuses to call the model (e.g. the
    admission snapshot is incomplete and B1/B3 wiring is not yet available):
    the durable job stays recoverable as queued with an explanatory error,
    and no terminal fact or external call is produced.
    """
    timestamp = now or utcnow()
    with _transaction(session_factory) as session:
        job, run = _current(session, job_id, run_id)
        if run.status in TERMINAL:
            return _run_snapshot(job, run)
        run.status = "queued"
        run.started_at = None
        run.stage_started_at = None
        from ..observability.redaction import redact_text

        job.error = redact_text(error)[:500] if error else None
        run.error = job.error
        _sync_job(job, run, timestamp)
        _event_in_session(session, job_id, "未调用模型，任务保留排队以待安全重试",
                          code="released_to_queued", level="warning",
                          data={"error": job.error}, run_id=run.id, now=timestamp)
        _refresh_ancestors(session, job, timestamp)
        result = _run_snapshot(job, run)
    return result


def request_cancel(job_id: str, *, run_id: str | None = None,
                   now: datetime | None = None,
                   session_factory: SessionFactory | None = None) -> dict[str, Any]:
    """Persistent cancellation intent; B2 still cancels the correct actual pool."""
    timestamp = now or utcnow()
    with _transaction(session_factory) as session:
        job, run = _current(session, job_id, run_id)
        if run.status in TERMINAL:
            return _run_snapshot(job, run)
        run.status = "cancel_requested"
        _sync_job(job, run, timestamp)
        _event_in_session(session, job_id, "收到取消请求，等待安全检查点", code="cancel_requested",
                          level="warning", run_id=run.id, now=timestamp)
        _refresh_ancestors(session, job, timestamp)
        result = _run_snapshot(job, run)
    return result


def recovery_decision(session: Session, job_id: str) -> dict[str, Any]:
    """Read-only restart classification, never an external exactly-once claim."""
    from ..models import AiUsageLog

    job, run = _current(session, job_id, None)
    attempts = session.query(AiUsageLog).filter(
        AiUsageLog.job_id == job_id, AiUsageLog.operation_id == run.operation_id,
        AiUsageLog.record_kind == "http_attempt",
    ).all()
    open_attempts = [row.id for row in attempts if row.request_finished_at is None]
    uncertain_external = [row.id for row in attempts if
                          ((row.response_snapshot_json or {}).get("payload") or {}).get("external_outcome") == "unknown"]
    if open_attempts:
        action = "interrupt"
    elif run.status == "queued" and not attempts:
        action = "recover_queued"
    elif attempts and any(row.success for row in attempts):
        action = "reuse_response_with_version_guard"
    else:
        action = "interrupt"
    return {"job_id": job.id, "run_id": run.id, "operation_id": run.operation_id,
            "action": action, "uncertain_request_ids": open_attempts,
            "possible_charge": bool(open_attempts or uncertain_external),
            "uncertain_external_request_ids": uncertain_external,
            "reusable_request_ids": [row.id for row in attempts if row.success and row.parse_status == "succeeded"]}
