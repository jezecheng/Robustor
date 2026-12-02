import base64
import io
import json
import threading

import pytest
from PIL import Image

from app.answers import service
from app.answers.workers import run_recognition, run_verification
from app.models import (
    AiOperation, AiUsageLog, AnswerEvidence, AnswerRecognition, AnswerVerification,
    AuditEvent, Document, Job, JobRun, Problem, ProblemImage, Solution,
)


def picture():
    output = io.BytesIO()
    Image.new("RGB", (20, 20), "white").save(output, format="PNG")
    return output.getvalue()


def upload(client, *, revision=1, document=False, key=None, part_id=None, images=1):
    context = client.answer_context
    values = {"expected_revision": str(revision), "document_id" if document else "problem_id": context.document_id if document else context.problem_id}
    if key:
        values["client_idempotency_key"] = key
    if part_id:
        values["part_id"] = part_id
    return client.post("/api/answers/recognize", auth=("teacher", "test"), files=[
        *[(name, (None, value)) for name, value in values.items()],
        *[("files", (f"answer-{i}.png", picture(), "image/png")) for i in range(images)],
    ])


def run_ocr(client, fake_ai, response):
    context = client.answer_context
    run_recognition(response["job_id"], session_factory=context.factory, vlm_factory=fake_ai.factory,
                    data_dir=context.data_dir, debug_store=fake_ai.debug)
    return client.get(f"/api/answers/recognitions/{response['id']}", auth=("teacher", "test"))


def apply(client, record, *, part_id=None, revision=1, paths=()):
    return client.post(f"/api/answers/recognitions/{record['id']}/apply", auth=("teacher", "test"), json={
        "items": [{"candidate_id": record["candidates"][0]["candidate_id"], "problem_id": client.answer_context.problem_id,
                   "part_id": part_id, "expected_revision": revision}], "confirmed_locked_paths": list(paths),
    })


def error_code(response):
    body = response.json()
    return body.get("code") or body.get("detail", {}).get("code")


def verification(client, *, document=False, revision=1, part_id=None):
    context = client.answer_context
    return client.post("/api/answers/verify", auth=("teacher", "test"), json={
        "expected_revision": revision, "document_id" if document else "problem_id": context.document_id if document else context.problem_id,
        **({"part_id": part_id} if part_id else {}),
    })


def run_verify(client, fake_ai, receipt):
    context = client.answer_context
    run_verification(receipt["job_id"], session_factory=context.factory, vlm_factory=fake_ai.factory,
                     data_dir=context.data_dir, debug_store=fake_ai.debug)
    with context.factory() as session:
        return service.verification_out(session, receipt["id"]).model_dump(mode="json")


def analysis(context, problem_id=None):
    with context.factory() as session:
        row = session.query(Solution).filter(Solution.problem_id == (problem_id or context.problem_id), Solution.kind == "analysis").one()
        return json.loads(row.latex)


def test_real_admission_originals_candidate_first_and_guarded_application(answers_client, real_workflow, fake_ai):
    context = answers_client.answer_context
    original = analysis(context)
    response = upload(answers_client, images=2)
    assert response.status_code == 202, response.text
    queued = response.json()
    assert queued["status"] == "queued" and queued["candidates"] == []
    assert queued["created_at"].endswith("Z") and len(queued["evidence"]) == 2
    assert all(item["image_url"].startswith("/api/assets/answer:") for item in queued["evidence"])
    with context.factory() as session:
        assert session.get(Document, context.document_id).publication_status == "draft"
        assert session.get(Problem, context.problem_id).revision == 1
        assert session.query(ProblemImage).count() == 0
        assert session.query(AiOperation).one().kind == "recognize"
        assert session.query(JobRun).one().status == "queued"
        for evidence in session.query(AnswerEvidence):
            assert (context.data_dir / evidence.image_path).read_bytes() == picture()
    recognized = run_ocr(answers_client, fake_ai, queued)
    assert recognized.status_code == 200, recognized.text
    record = recognized.json()
    assert record["status"] == "succeeded" and record["candidates"][0]["confidence"] is None
    assert analysis(context) == original  # Model success alone is not an answer write.
    assert fake_ai.calls[0]["messages"][1]["content"][1]["image_url"]["url"] == "data:image/png;base64," + base64.b64encode(picture()).decode()
    applied = apply(answers_client, record)
    assert applied.status_code == 200, applied.text
    changed = analysis(context)
    assert changed["answer"] == record["candidates"][0]["answer_latex"]
    assert changed["steps"] == original["steps"] and changed["thinking"] == original["thinking"]
    assert changed["teacher_extra"] == "保留"
    assert applied.json()["candidates"][0]["match_status"] == "applied"
    with context.factory() as session:
        assert session.get(Problem, context.problem_id).analysis_source == "manual"
        metadata = session.get(Problem, context.problem_id).field_meta_json["answer"]
        assert metadata["source"] == "ocr" and metadata["source_operation_id"] == record["operation_id"]
        assert metadata["source_call_id"]
        assert session.get(Document, context.document_id).publication_status == "draft"
        assert session.query(Solution).filter(Solution.kind == "reference").one().latex == changed["answer"]
        assert session.query(AuditEvent).filter(AuditEvent.action == "answer.recognition.apply").count() == 1


def test_idempotent_receipt_reuses_originals_job_operation_and_no_second_ai(answers_client, real_workflow, fake_ai):
    first = upload(answers_client, key="same-images").json()
    record = run_ocr(answers_client, fake_ai, first).json()
    assert apply(answers_client, record).status_code == 200
    repeated = upload(answers_client, key="same-images")
    assert repeated.status_code == 202 and repeated.json()["id"] == first["id"]
    with answers_client.answer_context.factory() as session:
        assert session.query(Job).count() == 1 and session.query(AiOperation).count() == 1
        assert session.query(AnswerEvidence).count() == 1
    assert len(fake_ai.calls) == 1


def test_http_retry_actual_attempts_unknown_usage_and_price(answers_client, real_workflow, fake_ai):
    fake_ai.statuses = [503, 200]
    receipt = upload(answers_client).json()
    assert run_ocr(answers_client, fake_ai, receipt).json()["status"] == "succeeded"
    with answers_client.answer_context.factory() as session:
        rows = session.query(AiUsageLog).order_by(AiUsageLog.attempt_no).all()
        assert len(rows) == 2 and [row.attempt_no for row in rows] == [1, 2]
        assert len({row.call_id for row in rows}) == 1
        assert [row.http_status for row in rows] == [503, 200]
        assert rows[1].application_status == "candidate_saved"
        assert all(row.record_kind == "http_attempt" and row.run_id and row.operation_id for row in rows)
        assert all(row.estimated_cost is None for row in rows)
        assert rows[1].usage_known is False and all(value is None for value in rows[1].usage_json.values())
        assert session.query(JobRun).one().run_no == 1
        assert all("base64" not in json.dumps(row.request_snapshot_json) for row in rows)
    assert len(fake_ai.calls) == 2


def test_invalid_model_candidate_is_business_failure_without_answer_change(answers_client, real_workflow, fake_ai):
    original = analysis(answers_client.answer_context)
    fake_ai.payload_override = {"not_candidates": []}
    receipt = upload(answers_client).json()
    record = run_ocr(answers_client, fake_ai, receipt).json()
    assert record["status"] == "failed" and record["error"]
    assert analysis(answers_client.answer_context) == original
    with answers_client.answer_context.factory() as session:
        row = session.query(AiUsageLog).one()
        assert row.http_status == 200 and row.parse_status == "succeeded"
        assert row.business_status == "failed" and row.application_status == "failed"


def test_apply_locked_block_requires_exact_teacher_confirmation_preserves_lock(answers_client, real_workflow, fake_ai):
    context = answers_client.answer_context
    with context.factory() as session:
        problem = session.get(Problem, context.problem_id)
        problem.field_meta_json = {"answer": {"version": 1, "locked": True}, "steps": {"version": 1}}
        session.commit()
    record = run_ocr(answers_client, fake_ai, upload(answers_client).json()).json()
    blocked = apply(answers_client, record)
    assert blocked.status_code == 409 and error_code(blocked) == "locked_field_confirmation_required"
    assert analysis(context)["answer"] == "旧答案"
    accepted = apply(answers_client, record, paths=["answer"])
    assert accepted.status_code == 200, accepted.text
    with context.factory() as session:
        assert session.get(Problem, context.problem_id).field_meta_json["answer"]["locked"] is True


@pytest.mark.parametrize("field", ["answer", "stem"])
def test_midflight_manual_change_kept_candidate_stale_and_not_overwritten(answers_client, real_workflow, fake_ai, field):
    context = answers_client.answer_context

    def edit(payload, attempt):
        with context.factory() as session:
            if field == "answer":
                real_workflow.patch_problem_analysis(session, context.problem_id, {"answer": "老师最新答案"}, expected_revision=1, actor_id=context.admin_id)
            else:
                from app.workflow.service import patch_problem_content
                patch_problem_content(session, context.problem_id, {"stem": "老师改后题干"}, expected_revision=1, actor_id=context.admin_id)
            session.commit()

    fake_ai.callback = edit
    record = run_ocr(answers_client, fake_ai, upload(answers_client).json()).json()
    assert record["status"] == "succeeded" and record["candidates"][0]["match_status"] == "stale"
    blocked = apply(answers_client, record, revision=2)
    assert blocked.status_code == 409 and error_code(blocked) == "answer_candidate_stale"
    if field == "answer":
        assert analysis(context)["answer"] == "老师最新答案"
    else:
        with context.factory() as session:
            assert session.get(Problem, context.problem_id).content_json["stem"] == "老师改后题干"


def test_content_changed_while_queued_stops_before_paid_http(answers_client, real_workflow, fake_ai):
    context = answers_client.answer_context
    receipt = upload(answers_client).json()
    from app.workflow.service import patch_problem_content
    with context.factory() as session:
        patch_problem_content(session, context.problem_id, {"stem": "已改"}, expected_revision=1, actor_id=context.admin_id)
        session.commit()
    assert run_ocr(answers_client, fake_ai, receipt).json()["status"] == "failed"
    assert fake_ai.calls == []


def test_published_cannot_create_ocr_verify_skip_or_apply_but_admin_can_read_history(answers_client, real_workflow, fake_ai):
    context = answers_client.answer_context
    record = run_ocr(answers_client, fake_ai, upload(answers_client).json()).json()
    with context.factory() as session:
        session.get(Document, context.document_id).publication_status = "published"
        session.commit()
    for response in [upload(answers_client), verification(answers_client),
                     answers_client.post("/api/answers/verification/skip", auth=("teacher", "test"), json={"problem_id": context.problem_id, "expected_revision": 1}),
                     apply(answers_client, record)]:
        assert response.status_code == 409 and error_code(response) == "document_published"
    assert answers_client.get(f"/api/answers/recognitions/{record['id']}", auth=("teacher", "test")).status_code == 200
    assert answers_client.get(f"/api/answers/recognitions/{record['id']}", auth=("student", "test")).status_code == 403


def test_multipart_stable_part_patch_keeps_sibling_and_unknown_fields(answers_client, real_workflow, fake_ai):
    context = answers_client.answer_context
    with context.factory() as session:
        problem = session.get(Problem, context.problem_id)
        problem.content_json = {"stem": "多小问", "parts": [{"part_id": "part-b", "number": "2", "stem": "第二问"}, {"part_id": "part-a", "number": "1", "stem": "第一问"}]}
        row = session.query(Solution).filter(Solution.kind == "analysis").one()
        row.latex = json.dumps({"answer": "原汇总", "teacher_extra": "keep", "parts": [
            {"part_id": "part-b", "number": "2", "answer": "老师第二问", "steps": ["第二问步骤"], "teacher_note": "keep-b"},
            {"part_id": "part-a", "number": "1", "answer": "老师第一问", "steps": ["第一问步骤"], "teacher_note": "keep-a"},
        ]}, ensure_ascii=False)
        session.commit()
    record = run_ocr(answers_client, fake_ai, upload(answers_client, part_id="part-a").json()).json()
    assert record["candidates"][0]["part_id"] == "part-a"
    applied = apply(answers_client, record, part_id="part-a")
    assert applied.status_code == 200, applied.text
    value = analysis(context)
    parts = {part["part_id"]: part for part in value["parts"]}
    assert parts["part-b"]["answer"] == "老师第二问" and parts["part-b"]["steps"] == ["第二问步骤"]
    assert parts["part-a"]["steps"] == ["第一问步骤"] and parts["part-a"]["teacher_note"] == "keep-a"
    assert value["teacher_extra"] == "keep"


def test_verify_opinions_independent_and_answer_edit_marks_stale(answers_client, real_workflow, fake_ai):
    context = answers_client.answer_context
    original = analysis(context)
    response = verification(answers_client)
    assert response.status_code == 202, response.text
    receipt = response.json()
    assert receipt["status"] == "running" and receipt["created_at"].endswith("Z")
    opinion = run_verify(answers_client, fake_ai, receipt)
    assert opinion["status"] == "passed" and not opinion["is_stale"]
    assert {item["code"] for item in opinion["opinions"]} == {"correctness", "completeness", "latex", "consistency"}
    assert analysis(context) == original
    text = fake_ai.calls[0]["messages"][1]["content"][0]["text"]
    target = json.loads(text.split("\n", 1)[1])["targets"][0]
    assert target["content"]["stem"] == "求 $x$" and target["standard_answer"]["answer"] == "旧答案"
    with context.factory() as session:
        real_workflow.patch_problem_analysis(session, context.problem_id, {"answer": "人工新答案"}, expected_revision=1, actor_id=context.admin_id)
        session.commit()
    with context.factory() as session:
        assert service.verification_out(session, receipt["id"]).is_stale
        assert session.get(AnswerVerification, receipt["id"]).is_stale


def test_unknown_self_confident_model_never_becomes_passed(answers_client, real_workflow, fake_ai):
    fake_ai.outcome = "unknown"
    receipt = verification(answers_client).json()
    opinion = run_verify(answers_client, fake_ai, receipt)
    assert opinion["status"] == "warning"
    assert all(item["severity"] == "warning" and "confidence" not in item for item in opinion["opinions"])


def test_verification_queued_stale_never_calls_model(answers_client, real_workflow, fake_ai):
    context = answers_client.answer_context
    receipt = verification(answers_client).json()
    with context.factory() as session:
        real_workflow.patch_problem_analysis(session, context.problem_id, {"answer": "更新后"}, expected_revision=1, actor_id=context.admin_id)
        session.commit()
    opinion = run_verify(answers_client, fake_ai, receipt)
    assert opinion["status"] == "failed" and opinion["is_stale"] and fake_ai.calls == []


def test_midflight_verification_opinion_kept_stale_without_changing_new_answer(answers_client, real_workflow, fake_ai):
    context = answers_client.answer_context

    def edit(payload, index):
        with context.factory() as session:
            real_workflow.patch_problem_analysis(session, context.problem_id, {"answer": "老师改动"}, expected_revision=1, actor_id=context.admin_id)
            session.commit()

    fake_ai.callback = edit
    opinion = run_verify(answers_client, fake_ai, verification(answers_client).json())
    assert opinion["status"] == "passed" and opinion["is_stale"]
    assert analysis(context)["answer"] == "老师改动"


def test_skip_records_explicit_actor_reason_and_no_ai_task(answers_client, real_workflow, fake_ai):
    context = answers_client.answer_context
    response = answers_client.post("/api/answers/verification/skip", auth=("teacher", "test"), json={
        "problem_id": context.problem_id, "expected_revision": 1, "reason": "老师自行核对后明确跳过",
    })
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt["status"] == "skipped" and receipt["created_by"] == context.admin_id
    assert receipt["skip_reason"] == "老师自行核对后明确跳过" and receipt["job_id"] is None
    assert receipt["answer_field_versions"] == {"answer": 1, "steps": 1}
    with context.factory() as session:
        assert session.query(Job).count() == 0 and session.query(AiUsageLog).count() == 0
        assert session.query(AuditEvent).one().action == "answer.verification.skip"
        real_workflow.patch_problem_analysis(session, context.problem_id, {"answer": "改动"}, expected_revision=1, actor_id=context.admin_id)
        session.commit()
    with context.factory() as session:
        assert service.verification_out(session, receipt["id"]).is_stale
    assert fake_ai.calls == []


def test_whole_document_distinct_version_bases_and_attributed_calls(answers_client, real_workflow, fake_ai):
    context = answers_client.answer_context
    other_id = "b" * 32
    with context.factory() as session:
        session.add(Problem(id=other_id, document_id=context.document_id, number="2", revision=5, content_revision=3,
            content_json={"stem": "另一题", "parts": []}, field_meta_json={"answer": {"version": 8}, "steps": {"version": 7}}))
        session.add(Solution(problem_id=other_id, kind="analysis", latex=json.dumps({"answer": "另一题答案"})))
        session.commit()
    response = verification(answers_client, document=True)
    assert response.status_code == 202, response.text
    receipt = response.json()
    assert receipt["content_revision"] is None and receipt["answer_revision"] is None
    assert receipt["answer_field_versions"][f"problems/{context.problem_id}/answer"] == 1
    assert receipt["answer_field_versions"][f"problems/{other_id}/answer"] == 8
    opinion = run_verify(answers_client, fake_ai, receipt)
    assert opinion["status"] == "passed" and len(opinion["opinions"]) == 8
    with context.factory() as session:
        bases = session.get(AnswerVerification, receipt["id"]).input_snapshot_json["version_basis"]
        assert bases[context.problem_id]["content_revision"] == 1 and bases[other_id]["content_revision"] == 3
        assert {row.problem_id for row in session.query(AiUsageLog)} == {context.problem_id, other_id}
        assert session.query(JobRun).one().work_units["succeeded"] == 2
        latest = service.latest_verification_for_problem(session, context.problem_id)
        assert latest.id == receipt["id"] and latest.problem_id is None
        assert latest.content_revision is None and not latest.is_stale
    assert len(fake_ai.calls) == 2


def test_whole_document_duplicate_number_saved_ambiguous_then_teacher_binds_id(answers_client, real_workflow, fake_ai):
    context = answers_client.answer_context
    other_id = "b" * 32
    with context.factory() as session:
        session.add(Problem(id=other_id, document_id=context.document_id, number="1", section="另一大题", revision=5,
            content_json={"stem": "同号另一题", "parts": []}, field_meta_json={"answer": {"version": 2}}))
        session.add(Solution(problem_id=other_id, kind="analysis", latex=json.dumps({"answer": "保留的另一答案"})))
        session.commit()
    record = run_ocr(answers_client, fake_ai, upload(answers_client, document=True).json()).json()
    candidate = record["candidates"][0]
    assert candidate["match_status"] == "ambiguous" and candidate["problem_id"] is None
    with context.factory() as session:
        stored = session.get(AnswerRecognition, record["id"]).candidates_json[0]
        assert stored["match_status"] == "ambiguous" and stored["problem_id"] is None
    response = answers_client.post(f"/api/answers/recognitions/{record['id']}/apply", auth=("teacher", "test"), json={"items": [
        {"candidate_id": candidate["candidate_id"], "problem_id": other_id, "expected_revision": 5},
    ]})
    assert response.status_code == 200, response.text
    assert analysis(context)["answer"] == "旧答案"
    assert analysis(context, other_id)["answer"] == candidate["answer_latex"]


def test_whole_skip_reachable_by_problem_adapter_with_distinct_versions(answers_client, real_workflow):
    context = answers_client.answer_context
    other_id = "b" * 32
    with context.factory() as session:
        session.add(Problem(id=other_id, document_id=context.document_id, number="2", revision=6, content_revision=4,
            content_json={"stem": "另一题", "parts": []}, field_meta_json={"answer": {"version": 9}}))
        session.commit()
    response = answers_client.post("/api/answers/verification/skip", auth=("teacher", "test"), json={
        "document_id": context.document_id, "expected_revision": 1, "reason": "整卷人工复核后跳过",
    })
    assert response.status_code == 200, response.text
    output = response.json()
    assert output["content_revision"] is None and output["answer_revision"] is None
    assert output["answer_field_versions"][f"problems/{other_id}/answer"] == 9
    with context.factory() as session:
        assert service.latest_verification_for_problem(session, other_id).id == output["id"]
        assert service.latest_verification_for_problem(session, context.problem_id).status == "skipped"
        assert session.query(Job).count() == 0 and session.query(AiUsageLog).count() == 0


def test_duplicate_dispatch_and_cancel_safe_points_never_apply_model_answer(answers_client, real_workflow, fake_ai):
    from app.tasks import runtime
    context = answers_client.answer_context
    receipt = upload(answers_client).json()

    def duplicate(payload, index):
        run_recognition(receipt["job_id"], session_factory=context.factory, vlm_factory=fake_ai.factory,
                        data_dir=context.data_dir, debug_store=fake_ai.debug)

    fake_ai.callback = duplicate
    assert run_ocr(answers_client, fake_ai, receipt).json()["status"] == "succeeded"
    assert len(fake_ai.calls) == 1 and analysis(context)["answer"] == "旧答案"
    second = upload(answers_client).json()
    runtime.request_cancel(second["job_id"], session_factory=context.factory)
    assert run_ocr(answers_client, fake_ai, second).json()["status"] == "cancelled"
    assert len(fake_ai.calls) == 1


def test_cancel_during_http_retains_attempt_but_not_applied_candidate(answers_client, real_workflow, fake_ai):
    from app.tasks import runtime
    context = answers_client.answer_context
    receipt = upload(answers_client).json()
    fake_ai.callback = lambda payload, index: runtime.request_cancel(receipt["job_id"], session_factory=context.factory)
    record = run_ocr(answers_client, fake_ai, receipt).json()
    assert record["status"] == "cancelled" and record["candidates"] == []
    with context.factory() as session:
        assert session.query(AiUsageLog).count() == 1
        assert session.get(Job, receipt["job_id"]).status == "cancelled"
    assert analysis(context)["answer"] == "旧答案"


def test_stop_event_interrupts_before_any_http(answers_client, real_workflow, fake_ai):
    context = answers_client.answer_context
    receipt = upload(answers_client).json()
    stop = threading.Event()
    stop.set()
    run_recognition(receipt["job_id"], stop, session_factory=context.factory, vlm_factory=fake_ai.factory,
                    data_dir=context.data_dir, debug_store=fake_ai.debug)
    with context.factory() as session:
        assert session.get(Job, receipt["job_id"]).status == "interrupted"
    assert fake_ai.calls == []
