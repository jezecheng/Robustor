from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from app.models import AiOperation, AiUsageLog, Document, Job, JobLog, JobRun
from app.schemas import TaskRunOut
from app.tasks import runtime

NOW = datetime(2026, 12, 2, 1, 0, tzinfo=timezone.utc)


def queued(factory, *, parent_id=None, operation_id=None, total=1):
    with factory() as session:
        if operation_id is None:
            operation = runtime.create_operation(session, kind="generate", now=NOW)
            operation_id = operation.id
        job = Job(job_kind="analyze_problem", parent_job_id=parent_id, stage="analyze")
        run = runtime.enqueue(session, job, operation_id=operation_id, unit_type="problem", total_units=total,
                              scene="exam_analysis", provider_id="fake-p", model="fake-m", subject="math", now=NOW)
        session.commit()
        return job.id, run.id, operation_id


def test_enqueue_only_flushes_guarded_caller_transaction(audit_db):
    with audit_db() as business:
        operation = runtime.create_operation(business, kind="generate", now=NOW)
        job = Job(document_id=None, job_kind="analyze_problem")
        run = runtime.enqueue(business, job, operation_id=operation.id, unit_type="problem", total_units=1, now=NOW)
        with audit_db() as other:
            assert other.get(Job, job.id) is None and other.get(JobRun, run.id) is None
            assert other.get(AiOperation, operation.id) is None
        business.rollback()


def test_worker_hooks_use_real_times_absolute_counts_and_list_stages(audit_db):
    job_id, run_id, _ = queued(audit_db)
    started = runtime.start(job_id, run_id=run_id, now=NOW + timedelta(seconds=3), session_factory=audit_db)
    assert started["status"] == "running"
    with pytest.raises(runtime.InvalidTransition):
        runtime.start(job_id, run_id=run_id, session_factory=audit_db)
    runtime.stage(job_id, "analyze", run_id=run_id, stage_bounds=(0.0, 0.8), now=NOW + timedelta(seconds=4), session_factory=audit_db)
    runtime.stage(job_id, "analyze", run_id=run_id, now=NOW + timedelta(seconds=5), session_factory=audit_db)
    runtime.progress(job_id, run_id=run_id, succeeded_units=1, now=NOW + timedelta(seconds=6), session_factory=audit_db)
    runtime.progress(job_id, run_id=run_id, succeeded_units=1, session_factory=audit_db)
    with pytest.raises(ValueError):
        runtime.progress(job_id, run_id=run_id, failed_units=1, session_factory=audit_db)
    runtime.heartbeat(job_id, run_id=run_id, now=NOW + timedelta(seconds=7), session_factory=audit_db)
    runtime.finish(job_id, "succeeded", run_id=run_id, now=NOW + timedelta(seconds=20), session_factory=audit_db)
    with audit_db() as session:
        job = session.get(Job, job_id)
        run = session.get(JobRun, run_id)
        assert job.work_units_succeeded == 1 and job.work_units_failed == 0
        assert run.work_units["stage_bounds"] == [0.0, 0.8]
        assert isinstance(run.stage_timings, list) and len(run.stage_timings) == 1
        assert run.stage_timings[0]["duration_seconds"] == 16
        assert (run.finished_at - run.started_at).total_seconds() == 17
        assert TaskRunOut.model_validate(run).work_units.succeeded == 1
        assert [row.seq for row in session.query(JobLog).filter(JobLog.job_id == job_id).order_by(JobLog.seq)] == [1, 2, 3, 4]


def test_old_runs_are_retained_and_stale_worker_updates_rejected(audit_db):
    job_id, run_id, operation_id = queued(audit_db)
    runtime.start(job_id, run_id=run_id, now=NOW, session_factory=audit_db)
    runtime.finish(job_id, "failed", run_id=run_id, now=NOW + timedelta(seconds=10), session_factory=audit_db)
    with audit_db() as session:
        operation = runtime.create_operation(session, kind="retry", root_operation_id=operation_id, retry_of_operation_id=operation_id,
                                             now=NOW + timedelta(seconds=20))
        run = runtime.enqueue(session, session.get(Job, job_id), operation_id=operation.id, now=NOW + timedelta(seconds=20))
        new_run_id = run.id
        session.commit()
    with pytest.raises(runtime.StaleRun):
        runtime.heartbeat(job_id, run_id=run_id, session_factory=audit_db)
    runtime.start(job_id, run_id=new_run_id, session_factory=audit_db)
    with audit_db() as session:
        assert session.get(JobRun, run_id).finished_at == NOW.replace(tzinfo=None) + timedelta(seconds=10)
        assert session.get(JobRun, new_run_id).run_no == 2
        assert session.query(JobRun).filter(JobRun.job_id == job_id).count() == 2


def test_finish_with_unclosed_request_is_honest_and_retry_requires_ack(audit_db):
    job_id, run_id, operation_id = queued(audit_db)
    runtime.start(job_id, run_id=run_id, session_factory=audit_db)
    with audit_db() as session:
        session.add(AiUsageLog(job_id=job_id, run_id=run_id, operation_id=operation_id, record_kind="http_attempt", call_id="fake-call",
                               attempt_no=1, request_started_at=NOW.replace(tzinfo=None), status="started", usage_known=False))
        session.commit()
    runtime.finish(job_id, "interrupted", run_id=run_id, session_factory=audit_db)
    with audit_db() as session:
        request = session.query(AiUsageLog).one()
        assert request.status == "interrupted" and request.request_finished_at is None
        decision = runtime.recovery_decision(session, job_id)
        assert decision["possible_charge"] is True and decision["action"] == "interrupt"
        operation = runtime.create_operation(session, kind="retry", now=NOW)
        with pytest.raises(runtime.InvalidTransition, match="confirmation"):
            runtime.enqueue(session, session.get(Job, job_id), operation_id=operation.id)


def test_worker_event_seq_is_stable_under_concurrent_writers(audit_db):
    job_id, run_id, _ = queued(audit_db)
    runtime.start(job_id, run_id=run_id, session_factory=audit_db)
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(lambda i: runtime.event(job_id, f"event {i}", run_id=run_id, code="unit", data={"unit": i}, session_factory=audit_db), range(16)))
    assert len({entry["seq"] for entry in results}) == 16
    with audit_db() as session:
        rows = session.query(JobLog).filter(JobLog.job_id == job_id).order_by(JobLog.seq).all()
        assert [row.seq for row in rows] == list(range(1, 19))
        assert all(row.operation_id for row in rows)


def test_cancel_is_intent_not_a_successful_terminal_result(audit_db):
    job_id, run_id, _ = queued(audit_db)
    runtime.start(job_id, run_id=run_id, session_factory=audit_db)
    result = runtime.request_cancel(job_id, run_id=run_id, session_factory=audit_db)
    assert result["status"] == "cancel_requested"
    runtime.finish(job_id, "cancelled", run_id=run_id, session_factory=audit_db)
    with audit_db() as session:
        assert session.get(Job, job_id).status == "cancelled"
        assert session.get(Job, job_id).progress < 1
