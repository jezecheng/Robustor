from datetime import datetime, timedelta, timezone

from app.models import AiUsageLog, Document, Job, JobLog, Problem
from app.observability.filters import FilterSpec
from app.observability.queries import request_page, usage_summary
from app.schemas import AiRequestListOut, AiUsageSummaryV3Out, TaskEventListOut, TaskOut
from app.tasks import runtime
from app.tasks.dispatcher import pool_snapshots, register_pool, unregister_pool
from app.tasks.read import task_events, task_out
from app.tasks.state import aggregate_status

NOW = datetime(2026, 12, 2, 1, 0, tzinfo=timezone.utc)


def test_parent_waiting_remaining_children_does_not_reset_to_queued():
    assert aggregate_status(["succeeded", "queued"]) == "running"


def test_fixed_detail_keys_use_run_facts_not_teacher_edited_count(audit_db):
    with audit_db() as session:
        document = Document(source_name="one original problem", subject="math")
        session.add(document)
        session.flush()
        session.add(Problem(document_id=document.id))
        operation = runtime.create_operation(session, kind="upload", accepting_jobs=True, now=NOW)
        job = Job(document_id=document.id, job_kind="extract", stage="extract")
        run = runtime.enqueue(session, job, operation_id=operation.id, unit_type="page", total_units=1, now=NOW)
        document.source_ingest_job_id = job.id
        session.commit()
        document_id, job_id, run_id, operation_id = document.id, job.id, run.id, operation.id
    runtime.start(job_id, run_id=run_id, now=NOW, session_factory=audit_db)
    runtime.progress(job_id, run_id=run_id, succeeded_units=1, session_factory=audit_db)
    runtime.finish(job_id, "succeeded", run_id=run_id, extracted_problem_count=1, extraction_ready=True, session_factory=audit_db)
    with audit_db() as session:
        session.add(Problem(document_id=document_id, stem_latex="teacher added later"))
        session.commit()
        dto = TaskOut.model_validate(task_out(session, job_id))
        assert session.query(Problem).filter(Problem.document_id == document_id).count() == 2
        assert dto.detail["extracted_problem_count"] == 1
        assert dto.detail["queue_position"] is None
        assert dto.detail["publication_status"] == "draft" and dto.detail["review_ready"] is True
        assert dto.detail["root_operation_id"] == operation_id
        session.get(Document, document_id).publication_status = "published"
        session.commit()
        dto = TaskOut.model_validate(task_out(session, job_id))
        assert dto.detail["publication_status"] == "published" and dto.detail["review_ready"] is False


def test_queue_position_and_busy_slots_exclude_analysis_coordinator(audit_db):
    with audit_db() as session:
        operation = runtime.create_operation(session, kind="generate", now=NOW)
        parent = Job(job_kind="analyze", stage="analyze")
        runtime.enqueue(session, parent, operation_id=operation.id, now=NOW)
        children = []
        for _ in range(3):
            job = Job(job_kind="analyze_problem", stage="analyze", parent_job_id=parent.id)
            runtime.enqueue(session, job, operation_id=operation.id, unit_type="problem", total_units=1, now=NOW)
            children.append(job.id)
        session.commit()
        parent_id = parent.id
    register_pool("read-test", kinds=["analyze", "analyze_problem"], snapshot=lambda: {
        "capacity": 2, "running_job_ids": [parent_id], "queued_job_ids": children, "worker_alive": True,
    })
    try:
        with audit_db() as session:
            assert pool_snapshots(session)[0]["running_count"] == 0
            dto = TaskOut.model_validate(task_out(session, children[1]))
            assert dto.detail["queue_position"] == 2
            assert dto.detail["extracted_problem_count"] is None
            assert dto.detail["publication_status"] is None and dto.detail["review_ready"] is None
    finally:
        unregister_pool("read-test")


def test_aggregate_events_use_global_id_not_child_local_seq(audit_db):
    with audit_db() as session:
        operation = runtime.create_operation(session, kind="generate", now=NOW)
        parent = Job(job_kind="analyze", stage="analyze")
        runtime.enqueue(session, parent, operation_id=operation.id, now=NOW)
        children = []
        for _ in range(2):
            child = Job(job_kind="analyze_problem", parent_job_id=parent.id, stage="analyze")
            runtime.enqueue(session, child, operation_id=operation.id, now=NOW)
            children.append((child.id, child.current_run_id))
        session.commit()
        parent_id = parent.id
    for job_id, run_id in children:
        runtime.event(job_id, "same local seq in another child", run_id=run_id, session_factory=audit_db)
    collected = []
    after_id = 0
    with audit_db() as session:
        while True:
            page = TaskEventListOut.model_validate(task_events(session, parent_id, include_descendants=True, after_id=after_id, limit=2))
            assert page.next_seq is None
            if not page.items:
                break
            collected.extend(event.id for event in page.items)
            after_id = page.items[-1].id
        expected = [row.id for row in session.query(JobLog).order_by(JobLog.id)]
        assert collected == expected and len(collected) == 5
        single = task_events(session, parent_id)
        assert len(single["items"]) == 1 and single["next_seq"] == 1


def test_date_cohort_includes_late_retry_and_excludes_next_gmt8_day(audit_db):
    with audit_db() as session:
        operation = runtime.create_operation(session, kind="generate", now=NOW)
        rows = [
            AiUsageLog(record_kind="http_attempt", operation_id=operation.id, operation_started_at=NOW.replace(tzinfo=None),
                       request_started_at=(NOW + timedelta(days=2)).replace(tzinfo=None), request_finished_at=(NOW + timedelta(days=2, seconds=1)).replace(tzinfo=None),
                       created_at=(NOW + timedelta(days=2)).replace(tzinfo=None), status="succeeded", parse_status="succeeded", usage_known=True,
                       call_id="late-call", attempt_no=2, usage_json={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "cached_tokens": None, "reasoning_tokens": None}),
            AiUsageLog(record_kind="legacy_logical", created_at=datetime(2026, 12, 2, 15, 59, 59, 999999), usage_known=None),
            AiUsageLog(record_kind="legacy_logical", created_at=datetime(2026, 12, 2, 16, 0, 0), usage_known=None),
        ]
        session.add_all(rows)
        session.commit()
        spec = FilterSpec.build(start_date="2026-12-02", end_date="2026-12-02")
        page = AiRequestListOut.model_validate(request_page(session, spec))
        summary = AiUsageSummaryV3Out.model_validate(usage_summary(session, spec))
        assert page.total == summary.totals.request_count == 2
        assert summary.totals.http_attempt_count == 1 and summary.totals.legacy_logical_count == 1
        assert summary.totals.operation_count == 1
        assert summary.totals.total_tokens is None
        real = next(item for item in page.items if item.record_kind == "http_attempt")
        legacy = next(item for item in page.items if item.record_kind == "legacy_logical")
        assert real.attempt_no == 2 and real.request_started_at.day == 4
        assert legacy.attempt_no is None and legacy.request_started_at is None
