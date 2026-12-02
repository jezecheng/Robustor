import json

import pytest

from app.answers import service
from app.answers.workers import run_recognition, run_verification
from app.models import AiUsageLog, AnswerRecognition, AnswerVerification, Document, Job, JobRun, Problem, Solution, utcnow

from .test_core import analysis, picture, run_ocr, run_verify, upload, verification


def retry(context, real_workflow, job_id):
    from app.tasks import runtime

    with context.factory() as session:
        job = session.get(Job, job_id)
        real_workflow.ensure_draft(session, job.document_id)
        operation = runtime.create_operation(session, kind="retry", created_by=context.admin_id,
            retry_of_job_id=job.id, retry_of_operation_id=job.operation_id, root_operation_id=job.operation_id)
        runtime.enqueue(session, job, operation_id=operation.id, pool="analysis", confirmed_uncertain=True)
        session.commit()
    return operation.id


def test_audit_start_failure_never_sends_http_or_changes_teacher_answer(answers_client, real_workflow, fake_ai):
    from app.exam.vlm import ExamVLM
    context = answers_client.answer_context

    class FailAuditStart:
        def start(self, fields):
            raise OSError("fake pre-send audit unavailable")

        def update(self, identity, fields):
            pytest.fail("no attempt should be sent or completed")

    def factory(session, **kwargs):
        kwargs["audit_store"] = FailAuditStart()
        return ExamVLM(session, transport=fake_ai.transport, **kwargs)

    receipt = upload(answers_client).json()
    run_recognition(receipt["job_id"], session_factory=context.factory, vlm_factory=factory,
                    data_dir=context.data_dir, debug_store=fake_ai.debug)
    with context.factory() as session:
        row = session.get(AnswerRecognition, receipt["id"])
        assert row.status == "failed" and "未调用模型" in row.error
        assert session.query(AiUsageLog).count() == 0
    assert fake_ai.calls == [] and analysis(context)["answer"] == "旧答案"


def test_end_audit_failure_does_not_resend_http_and_keeps_unknown_attempt(answers_client, real_workflow, fake_ai):
    from app.exam.vlm import ExamVLM
    from app.observability.attempts import SessionAttemptStore
    context = answers_client.answer_context

    class FailAuditEnd(SessionAttemptStore):
        def update(self, identity, fields):
            raise OSError("fake local audit completion unavailable")

    def factory(session, **kwargs):
        kwargs["audit_store"] = FailAuditEnd(context.factory)
        return ExamVLM(session, transport=fake_ai.transport, **kwargs)

    receipt = upload(answers_client).json()
    run_recognition(receipt["job_id"], session_factory=context.factory, vlm_factory=factory,
                    data_dir=context.data_dir, debug_store=fake_ai.debug)
    with context.factory() as session:
        assert session.get(AnswerRecognition, receipt["id"]).input_snapshot_json["response_saved"]
        assert session.get(Job, receipt["job_id"]).status == "succeeded"
        row = session.query(AiUsageLog).one()
        assert row.status == "unknown" and row.request_finished_at is None
        assert row.usage_known is False and row.estimated_cost is None
    assert len(fake_ai.calls) == 1


def test_unclosed_attempt_interrupts_without_blindly_repeating_ocr(answers_client, real_workflow, fake_ai):
    context = answers_client.answer_context
    receipt = upload(answers_client).json()
    with context.factory() as session:
        job = session.get(Job, receipt["job_id"])
        session.add(AiUsageLog(job_id=job.id, run_id=job.current_run_id, operation_id=job.operation_id,
            call_id="5" * 32, attempt_no=1, record_kind="http_attempt", status="started",
            request_started_at=utcnow(), request_finished_at=None, usage_known=False))
        session.commit()
    record = run_ocr(answers_client, fake_ai, receipt).json()
    assert record["status"] == "interrupted" and "可能已收费" in record["error"]
    assert fake_ai.calls == []
    with context.factory() as session:
        assert session.query(AiUsageLog).one().status == "interrupted"


def test_durable_response_reused_offline_with_b1_guard_not_second_http(answers_client, real_workflow, fake_ai):
    from app.tasks import runtime
    context = answers_client.answer_context
    receipt = upload(answers_client).json()
    started = runtime.start(receipt["job_id"], session_factory=context.factory)
    with context.factory() as session:
        row = session.get(AnswerRecognition, receipt["id"])
        snapshot = row.input_snapshot_json
        vlm = fake_ai.factory(session, job_id=receipt["job_id"], run_id=started["run_id"],
                             operation_id=started["operation_id"], prompt_version=snapshot["prompt_version"],
                             debug_store=fake_ai.debug)
    from app.answers.prompts import RECOGNITION_SCENE, RECOGNITION_SYSTEM, recognition_user
    with runtime.request_context(receipt["job_id"], run_id=started["run_id"], session_factory=context.factory):
        vlm.complete_json(RECOGNITION_SYSTEM, recognition_user(snapshot["evidence"]), scene=RECOGNITION_SCENE,
                          images=[("image/png", picture())])
    # Simulate a crash AFTER a durable response but BEFORE candidate commit. The
    # response remains in controlled B3 storage; only this temporary DB is changed.
    with context.factory() as session:
        job = session.get(Job, receipt["job_id"])
        job.status = "queued"
        session.get(JobRun, job.current_run_id).status = "queued"
        session.commit()
    assert run_ocr(answers_client, fake_ai, receipt).json()["status"] == "succeeded"
    assert len(fake_ai.calls) == 1
    with context.factory() as session:
        assert session.query(AiUsageLog).one().application_status == "candidate_saved"
    assert analysis(context)["answer"] == "旧答案"


def test_retry_preserves_candidate_history_and_reuses_saved_receipt(answers_client, real_workflow, fake_ai, monkeypatch):
    from app.tasks import runtime
    context = answers_client.answer_context
    original_finish = runtime.finish
    count = 0

    def fail_once(*args, **kwargs):
        nonlocal count
        count += 1
        if count == 1:
            raise RuntimeError("fake task finalization failure after candidate commit")
        return original_finish(*args, **kwargs)

    monkeypatch.setattr(runtime, "finish", fail_once)
    receipt = upload(answers_client).json()
    old = run_ocr(answers_client, fake_ai, receipt).json()
    assert old["status"] == "failed" and len(old["candidates"]) == 1
    new_operation_id = retry(context, real_workflow, receipt["job_id"])
    run_recognition(receipt["job_id"], session_factory=context.factory, vlm_factory=fake_ai.factory,
                    data_dir=context.data_dir, debug_store=fake_ai.debug)
    with context.factory() as session:
        job = session.get(Job, receipt["job_id"])
        current_id = json.loads(job.detail_json)["recognition_id"]
        assert current_id != receipt["id"] and job.operation_id == new_operation_id
        current = service.recognition_out(session, current_id)
        assert current.status == "succeeded" and current.candidates[0].candidate_id == old["candidates"][0]["candidate_id"]
        assert session.get(AnswerRecognition, receipt["id"]).status == "failed"
        assert session.query(JobRun).count() == 2 and session.query(AiUsageLog).count() == 1
    assert len(fake_ai.calls) == 1


def test_partial_verification_retry_only_failed_target_and_new_run_history(answers_client, real_workflow, fake_ai):
    context = answers_client.answer_context
    other_id = "b" * 32
    with context.factory() as session:
        session.add(Problem(id=other_id, document_id=context.document_id, number="2", content_json={"stem": "另一题", "parts": []}))
        session.add(Solution(problem_id=other_id, kind="analysis", latex=json.dumps({"answer": "另一题答案"})))
        session.commit()
    fake_ai.statuses = [200, 400]
    receipt = verification(answers_client, document=True).json()
    original = run_verify(answers_client, fake_ai, receipt)
    assert original["status"] == "failed"
    with context.factory() as session:
        job = session.get(Job, receipt["job_id"])
        assert job.status == "partial_failed"
        old_run_id = job.current_run_id
        old_finished = session.get(JobRun, old_run_id).finished_at
        assert len(session.get(AnswerVerification, receipt["id"]).input_snapshot_json["completed_targets"]) == 1
    new_operation_id = retry(context, real_workflow, receipt["job_id"])
    run_verification(receipt["job_id"], session_factory=context.factory, vlm_factory=fake_ai.factory,
                     data_dir=context.data_dir, debug_store=fake_ai.debug)
    with context.factory() as session:
        job = session.get(Job, receipt["job_id"])
        assert job.status == "succeeded" and job.current_run_id != old_run_id
        assert session.get(JobRun, old_run_id).finished_at == old_finished
        new_id = json.loads(job.detail_json)["verification_id"]
        assert new_id != receipt["id"]
        current = service.verification_out(session, new_id)
        assert current.status == "passed" and len(current.opinions) == 8
        assert session.get(AnswerVerification, receipt["id"]).status == "failed"
        rows = session.query(AiUsageLog).filter(AiUsageLog.operation_id == new_operation_id).all()
        assert len(rows) == 1 and rows[0].problem_id == other_id
        assert session.query(JobRun).count() == 2
    assert len(fake_ai.calls) == 3


def test_verify_saved_ocr_evidence_attached_and_binary_admin_only(answers_client, real_workflow, fake_ai, monkeypatch):
    from .test_core import apply
    context = answers_client.answer_context
    record = run_ocr(answers_client, fake_ai, upload(answers_client).json()).json()
    assert apply(answers_client, record).status_code == 200
    receipt = verification(answers_client, revision=2).json()
    assert run_verify(answers_client, fake_ai, receipt)["status"] == "passed"
    request = fake_ai.calls[-1]["messages"][1]["content"]
    assert len(request) == 2 and request[1]["image_url"]["url"].startswith("data:image/png;base64,")
    source = json.loads(request[0]["text"].split("\n", 1)[1])
    assert source["targets"][0]["evidence_ids"] == [record["evidence"][0]["id"]]
    assets = pytest.importorskip("app.routes.assets", reason="B1 asset route not synchronized; not replaced by a fake binary endpoint")
    from app.workflow import assets as asset_service
    original_open = asset_service._open_asset
    # B1 defaults bind the process RB_DATA_DIR at import time; this fixture uses
    # an even narrower per-test data root. Keep its actual safe descriptor reader.
    monkeypatch.setattr(asset_service, "_open_asset", lambda path: original_open(path, root=context.data_dir))
    answers_client.app.include_router(assets.router, prefix="/api")
    url = record["evidence"][0]["image_url"]
    allowed = answers_client.get(url, auth=("teacher", "test"))
    assert allowed.status_code == 200 and allowed.content == picture(), allowed.text
    assert allowed.headers["cache-control"] == "private, no-store"
    assert answers_client.get(url, auth=("student", "test")).status_code == 404
    assert answers_client.get(url).status_code == 401


def test_corrupt_original_or_changed_model_stops_without_http(answers_client, real_workflow, fake_ai):
    from app.models import AiProvider, AnswerEvidence
    context = answers_client.answer_context
    receipt = upload(answers_client).json()
    with context.factory() as session:
        evidence = session.query(AnswerEvidence).one()
        (context.data_dir / evidence.image_path).write_bytes(b"corrupt")
    assert run_ocr(answers_client, fake_ai, receipt).json()["status"] == "failed"
    assert fake_ai.calls == []
    other = upload(answers_client).json()
    with context.factory() as session:
        session.query(AiProvider).one().model = "different-after-queue"
        session.commit()
    assert run_ocr(answers_client, fake_ai, other).json()["status"] == "failed"
    assert fake_ai.calls == []


def test_same_provider_model_but_changed_endpoint_stops_before_http(answers_client, real_workflow, fake_ai):
    from app.models import AiProvider
    context = answers_client.answer_context
    receipt = upload(answers_client).json()
    with context.factory() as session:
        session.query(AiProvider).one().base_url = "https://different-endpoint.invalid/v1"
        session.commit()
    assert run_ocr(answers_client, fake_ai, receipt).json()["status"] == "failed"
    assert fake_ai.calls == []


def test_business_rollback_removes_only_new_originals_no_job(answers_client, real_workflow, monkeypatch):
    from app.tasks import runtime
    context = answers_client.answer_context
    original = runtime.enqueue

    def unavailable(*args, **kwargs):
        raise RuntimeError("test forced rollback before commit")

    monkeypatch.setattr(runtime, "enqueue", unavailable)
    with pytest.raises(RuntimeError, match="test forced rollback"):
        upload(answers_client)
    monkeypatch.setattr(runtime, "enqueue", original)
    assert not list(context.data_dir.glob("private/answers/**/*.*"))
    with context.factory() as session:
        assert session.query(Job).count() == 0
        assert session.query(AnswerRecognition).count() == 0
    assert analysis(context)["answer"] == "旧答案"
