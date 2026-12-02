import json
from datetime import datetime, timezone
from decimal import Decimal

import httpx
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.models import AiPricing, AiUsageLog, Document, Job
from app.observability.attempts import AttemptMeta, AuditUnavailable, SessionAttemptStore, mark_call_business, reusable_response, send_http
from app.observability.context import capture_calls, tracked_attempt
from app.observability.debug import DebugStore
from app.observability.queries import request_out
from app.schemas import AiRequestDetailOut
from app.tasks import runtime
from app.usage import record_ai_usage


def response(usage=None):
    return httpx.Response(200, request=httpx.Request("POST", "https://never-billed.invalid/v1"),
                          headers={"x-request-id": "fake-provider-request"}, json={
                              "id": "fake-provider-response", "choices": [{"message": {"content": '{"answer":"42"}'}, "finish_reason": "stop"}],
                              "usage": usage if usage is not None else {"prompt_tokens": 100, "completion_tokens": 40,
                                                                        "prompt_tokens_details": {"cached_tokens": 60},
                                                                        "completion_tokens_details": {"reasoning_tokens": 10}},
                          })


def create_running(factory):
    with factory() as session:
        document = Document(source_name="original label", subject="math")
        session.add(document)
        session.flush()
        operation = runtime.create_operation(session, kind="generate", object_snapshot={"documents": [{"document_id": document.id, "source_name": document.source_name}]})
        job = Job(document_id=document.id, job_kind="analyze_problem", stage="analyze")
        run = runtime.enqueue(session, job, operation_id=operation.id, unit_type="problem", total_units=1,
                              subject="math", scene="exam_analysis", provider_id="fake-provider", model="fake-model")
        session.commit()
        ids = document.id, job.id, run.id, operation.id
    runtime.start(ids[1], run_id=ids[2], session_factory=factory)
    return ids


def test_real_store_preserves_caller_transaction_and_all_m0_snapshots(audit_db, monkeypatch):
    import app.exam.vlm as vlm

    document_id, job_id, run_id, operation_id = create_running(audit_db)
    with audit_db() as session:
        session.add(AiPricing(provider_id="fake-provider", provider_name="pricing label", model="fake-model", currency="USD",
                              input_per_million=Decimal(1), output_per_million=Decimal(2),
                              cached_input_per_million=Decimal("0.5"), reasoning_output_per_million=Decimal(3),
                              billing_policy={"cached_input": "separate", "reasoning_output": "separate"}))
        session.commit()
    monkeypatch.setattr(vlm, "effective", lambda _: {"api_key": "b3-fake-secret", "base_url": "https://never-billed.invalid/v1",
                                                     "model": "fake-model", "provider_id": "fake-provider", "provider_name": "request label"})
    sent = []

    def post(*args, **kwargs):
        with audit_db() as read:
            row = read.query(AiUsageLog).one()
            assert row.status == "started" and row.request_finished_at is None
            assert row.run_id == run_id and row.document_name == "original label"
            assert read.get(Document, document_id).source_name == "original label"
        sent.append(True)
        return response()

    with audit_db() as business:
        document = business.get(Document, document_id)
        document.source_name = "uncommitted business half-state"
        model = vlm.ExamVLM(business, usage_session=business, job_id=job_id, document_id=document_id,
                            transport=post, prompt_version="unchanged-test-v1")
        with capture_calls() as calls:
            result = model.complete_json_with_usage("unchanged system", "unchanged user", scene="exam_analysis")
        assert len(calls) == 1 and calls[0].call_id == result.call_id
        business.rollback()
    assert sent == [True]
    with audit_db() as session:
        assert session.get(Document, document_id).source_name == "original label"
        row = session.query(AiUsageLog).one()
        assert row.record_kind == "http_attempt" and row.operation_id == operation_id and row.run_id == run_id
        assert row.provider_request_id == "fake-provider-request" and row.response_id == "fake-provider-response"
        assert row.usage_json["cached_tokens"] == 60 and row.usage_json["reasoning_tokens"] == 10
        assert row.estimated_cost == Decimal("0.0001600000") and row.cost_currency == "USD"
        assert row.pricing_snapshot["revision"] == 1 and row.prompt_version == "unchanged-test-v1"
        assert row.application_status == "pending" and row.business_status == "pending"
        dto = AiRequestDetailOut.model_validate(request_out(row))
        assert dto.total_tokens == 140 and dto.cost_currency == "USD" and dto.has_debug is True
        assert "b3-fake-secret" not in json.dumps(row.request_snapshot_json)
        assert "b3-fake-secret" not in json.dumps(row.response_snapshot_json)
    mark_call_business(result.call_id, "failed", application_status="conflict", error="content revision changed", session_factory=audit_db)
    with audit_db() as session:
        row = session.query(AiUsageLog).one()
        assert row.status == "succeeded" and row.parse_status == "succeeded"
        assert row.business_status == "failed" and row.application_status == "conflict"


def test_legacy_recorder_never_commits_business_or_double_records_http(audit_db, tmp_path):
    with audit_db() as business:
        document = Document(source_name="must not commit")
        business.add(document)
        record_ai_usage(business, scene="old", provider_name="legacy", model="m", success=False)
        assert document in business.new and document.id is None
        business.rollback()
    with audit_db() as session:
        row = session.query(AiUsageLog).one()
        assert row.record_kind == "legacy_logical" and row.attempt_no is None and row.call_id is None
        assert row.request_started_at is None and row.usage_known is False
        dto = AiRequestDetailOut.model_validate(row)
        assert dto.prompt_tokens is None and dto.total_tokens is None and dto.latency_ms is None
        assert session.query(Document).count() == 0
    _, attempt = send_http("https://never-billed.invalid", payload={"model": "m"}, headers={}, timeout=1,
                           meta=AttemptMeta("new", "provider", "m"), call_id="real-call", attempt_no=1,
                           post=lambda *a, **k: response(), store=SessionAttemptStore(audit_db), debug_store=DebugStore(tmp_path))
    attempt.mark_parse(True)
    with audit_db() as business:
        with tracked_attempt(attempt):
            record_ai_usage(business, scene="old hook", provider_name="snapshot", model="m", success=True,
                            usage={"prompt_tokens": 100, "completion_tokens": 40})
    with audit_db() as session:
        assert session.query(AiUsageLog).count() == 2
        assert session.query(AiUsageLog).filter(AiUsageLog.record_kind == "http_attempt").count() == 1
        assert session.get(AiUsageLog, attempt.request_id).scene == "old hook"


def test_real_start_transaction_failure_is_fail_closed(audit_db, tmp_path):
    class BadCommit(Session):
        def commit(self):
            raise OSError("local audit unavailable")

    with audit_db() as session:
        factory = sessionmaker(bind=session.get_bind(), class_=BadCommit, autoflush=False, expire_on_commit=False)
    sent = []
    with pytest.raises(AuditUnavailable, match="未调用模型"):
        send_http("https://never-billed.invalid", payload={}, headers={}, timeout=1,
                  meta=AttemptMeta("scene", "p", "m"), call_id="call", attempt_no=1,
                  post=lambda *a, **k: sent.append(True), store=SessionAttemptStore(factory), debug_store=DebugStore(tmp_path))
    assert sent == []
    with audit_db() as session:
        assert session.query(AiUsageLog).count() == 0


def test_real_completion_transaction_failure_does_not_replay_http(audit_db, tmp_path):
    commits = []

    class FailAfterStart(Session):
        def commit(self):
            commits.append(True)
            if len(commits) > 1:
                raise OSError("local completion unavailable")
            return super().commit()

    with audit_db() as session:
        factory = sessionmaker(bind=session.get_bind(), class_=FailAfterStart, autoflush=False, expire_on_commit=False)
    sent = []

    def post(*args, **kwargs):
        sent.append(True)
        return response()

    _, attempt = send_http("https://never-billed.invalid", payload={}, headers={}, timeout=1,
                           meta=AttemptMeta("scene", "p", "m"), call_id="call", attempt_no=1,
                           post=post, store=SessionAttemptStore(factory), debug_store=DebugStore(tmp_path))
    attempt.mark_parse(True)
    assert sent == [True] and attempt.audit_incomplete is True and len(commits) == 7
    with audit_db() as session:
        row = session.query(AiUsageLog).one()
        assert row.status == "started" and row.request_finished_at is None
    assert reusable_response(attempt.request_id, debug_store=DebugStore(tmp_path))["id"] == "fake-provider-response"
    attempt.store = SessionAttemptStore(audit_db)
    attempt.mark_business("failed", error="local save conflict")
    with audit_db() as session:
        assert session.query(AiUsageLog).one().request_finished_at is not None
    assert sent == [True]


def test_cancelled_run_cannot_start_a_new_chargeable_request(audit_db, monkeypatch):
    import app.exam.vlm as vlm

    document_id, job_id, run_id, _ = create_running(audit_db)
    runtime.request_cancel(job_id, run_id=run_id, session_factory=audit_db)
    monkeypatch.setattr(vlm, "effective", lambda _: {"api_key": "fake-secret", "base_url": "https://never-billed.invalid", "model": "m"})
    sent = []
    with audit_db() as session:
        model = vlm.ExamVLM(session, job_id=job_id, run_id=run_id, transport=lambda *a, **k: sent.append(True))
        with pytest.raises(RuntimeError, match="未调用模型"):
            model.complete_json("s", "u", scene="scene")
    with audit_db() as session:
        assert session.query(AiUsageLog).count() == 0
    assert sent == []


def test_reported_missing_details_stay_null_in_db_backed_dto(audit_db, tmp_path):
    _, attempt = send_http("https://never-billed.invalid", payload={}, headers={}, timeout=1,
                           meta=AttemptMeta("scene", "p", "m"), call_id="call", attempt_no=1,
                           post=lambda *a, **k: response({"prompt_tokens": 100, "completion_tokens": 40}),
                           store=SessionAttemptStore(audit_db), debug_store=DebugStore(tmp_path))
    attempt.mark_parse(True)
    with audit_db() as session:
        row = session.query(AiUsageLog).one()
        assert row.cached_tokens == 0 and row.reasoning_tokens == 0  # Old physical compatibility columns.
        assert row.usage_json["cached_tokens"] is None and row.usage_json["reasoning_tokens"] is None
        dto = AiRequestDetailOut.model_validate(row)
        assert dto.total_tokens == 140 and dto.cached_tokens is None and dto.reasoning_tokens is None
        assert dto.estimated_cost is None
