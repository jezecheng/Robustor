"""HTTP acceptance against real M0/B1 guards, fake B2 dispatch and fake HTTP only."""

import io
import json
import zipfile
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest

from app.models import AiOperation, AiPricing, AiUsageLog, Document, Job, JobLog, JobRun, Problem, User
from app.observability.attempts import AttemptMeta, SessionAttemptStore, send_http
from app.observability.context import TraceContext, new_call_id
from app.observability.debug import DebugStore
from app.tasks import controller, runtime

ADMIN = ("b3-admin", "fake-password")
READER = ("b3-reader", "fake-password")
NOW = datetime(2026, 12, 2, 1, 0, tzinfo=timezone.utc)
POLICY = {"cached_input": "included", "reasoning_output": "included"}


@pytest.fixture
def transport(audit_db, monkeypatch):
    from app.ingest import dispatcher

    state = {"snapshots": [
        {"kind": "ingest", "capacity": 2, "queued": 0, "running": 0, "worker_alive": True,
         "queued_job_ids": [], "running_job_ids": []},
        {"kind": "analysis", "capacity": 3, "queued": 0, "running": 0, "worker_alive": True,
         "queued_job_ids": [], "running_job_ids": []},
    ], "retries": [], "cancels": []}

    def retry(job_id):
        with audit_db() as session:
            job = session.get(Job, job_id)
            assert job is not None and job.status == "queued"
            assert session.get(JobRun, job.current_run_id).status == "queued"
            assert session.get(Document, job.document_id).publication_status == "draft"
            children = session.query(Job).filter(Job.parent_job_id == job_id).all()
            assert all(child.current_run_id and session.get(JobRun, child.current_run_id).status == "queued" for child in children)
        state["retries"].append(job_id)
        return True

    def cancel(job_id):
        with audit_db() as session:
            job = session.get(Job, job_id)
            assert job.status == "cancel_requested"
            assert all(child.status == "cancel_requested" for child in session.query(Job).filter(Job.parent_job_id == job_id,
                        Job.status.in_(["queued", "running", "cancel_requested"])).all())
        state["cancels"].append(job_id)
        return True

    monkeypatch.setattr(dispatcher, "queue_snapshot", lambda: deepcopy(state["snapshots"]))
    monkeypatch.setattr(dispatcher, "retry_task", retry)
    monkeypatch.setattr(dispatcher, "cancel_task", cancel)
    return state


def generation(factory, outcomes=None):
    from app.exam.analysis_queue import create_generation_jobs
    from app.workflow import prepare_generation

    count = len(outcomes) if outcomes else 2
    with factory() as session:
        document = Document(source_name="math original.pdf", subject="math")
        session.add(document)
        session.flush()
        problems = [Problem(document_id=document.id, number=str(i + 1), subject="math",
                            content_json={"stem": f"original {i}", "parts": []}, stem_latex=f"original {i}",
                            confirmed_content_revision=1, field_meta_json={}) for i in range(count)]
        session.add_all(problems)
        session.commit()
        document_id = document.id
        problem_ids = [p.id for p in problems]
    with factory() as session:
        plan = prepare_generation(session, document_id, problem_ids, update_paths=["answer", "steps"])
        actor = session.query(User).filter(User.username == ADMIN[0]).one()
        operation = runtime.create_operation(session, kind="generate", created_by=actor.id, now=NOW,
                                             object_snapshot={"documents": [{"document_id": document_id, "source_name": "math original.pdf"}],
                                                              "update_paths": ["answer", "steps"]})
        snapshots = {key: snapshot.as_dict() for key, snapshot in plan.snapshots.items()}
        parent_id = create_generation_jobs(session, document_id, problem_ids, plan.source_name,
                                           operation_id=operation.id, snapshots=snapshots)
        parent = session.get(Job, parent_id)
        runtime.enqueue(session, parent, operation_id=operation.id, unit_type="problem", total_units=count, now=NOW)
        children = session.query(Job).filter(Job.parent_job_id == parent_id).order_by(Job.problem_id).all()
        child_ids = []
        for child in children:
            runtime.enqueue(session, child, operation_id=operation.id, unit_type="problem", total_units=1,
                            scene="exam_analysis", model="test-model", subject="math", now=NOW)
            child_ids.append(child.id)
        session.commit()
        operation_id = operation.id
    if outcomes:
        runtime.start(parent_id, now=NOW, session_factory=factory)
        for child_id, outcome in zip(child_ids, outcomes):
            with factory() as session:
                run_id = session.get(Job, child_id).current_run_id
            runtime.start(child_id, run_id=run_id, now=NOW, session_factory=factory)
            runtime.progress(child_id, run_id=run_id, succeeded_units=1 if outcome == "succeeded" else 0,
                             failed_units=0 if outcome == "succeeded" else 1, session_factory=factory)
            runtime.finish(child_id, outcome, run_id=run_id, now=NOW + timedelta(seconds=20), session_factory=factory)
    return document_id, operation_id, parent_id, child_ids, snapshots


def attempt(factory, *, operation_id=None, job_id=None, usage="known", body_text='{"answer":"42"}', code=200):
    context = TraceContext(operation_id=operation_id, job_id=job_id)
    body = {"id": "fake-service-response", "choices": [{"message": {"content": body_text}, "finish_reason": "stop"}]}
    if usage == "known":
        body["usage"] = {"prompt_tokens": 20, "completion_tokens": 10}
    elif isinstance(usage, dict):
        body["usage"] = usage
    _, trace = send_http("https://never-billed.invalid/v1", payload={"model": "test-model", "temperature": 0,
        "messages": [{"role": "system", "content": "unchanged system"}, {"role": "user", "content": [
            {"type": "text", "text": "unchanged user"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,YWJjZA=="}}]}]},
        headers={"Authorization": "Bearer fake-secret"}, timeout=1,
        meta=AttemptMeta("exam_analysis", "fake-provider", "test-model", context=context), call_id=new_call_id(), attempt_no=1,
        post=lambda *a, **k: httpx.Response(code, json=body, headers={"x-request-id": "fake-service-request"},
                                          request=httpx.Request("POST", "https://never-billed.invalid/v1")),
        store=SessionAttemptStore(factory))
    if code == 200:
        trace.mark_parse(body_text.startswith("{"))
    return trace


def pricing(client, *, currency="USD", input_rate="1", output_rate="2", **extra):
    return client.put("/api/ai-pricing", auth=ADMIN, json={"model": "test-model", "currency": currency,
        "input_per_million": input_rate, "output_per_million": output_rate, "billing_policy": POLICY, **extra})


@pytest.mark.parametrize("path", ["/api/tasks", "/api/tasks/missing", "/api/tasks/missing/events",
    "/api/operations/missing", "/api/ai-usage/requests", "/api/ai-usage/summary",
    "/api/ai-usage/requests/missing", "/api/ai-usage/requests/missing/debug",
    "/api/ai-usage/requests/missing/debug.zip", "/api/ai-pricing"])
def test_all_read_debug_routes_require_teacher(audit_client, path):
    assert audit_client.get(path).status_code == 401
    assert audit_client.get(path, auth=READER).status_code == 403


@pytest.mark.parametrize("path,body", [("/api/tasks/missing/cancel", None), ("/api/tasks/missing/retry", {}),
                                       ("/api/ai-pricing", {"model": "m", "currency": "USD"})])
def test_write_routes_require_teacher(audit_client, path, body):
    method = audit_client.put if path == "/api/ai-pricing" else audit_client.post
    assert method(path, json=body).status_code == 401
    assert method(path, json=body, auth=READER).status_code == 403


def test_tasks_public_pool_capacity_fifo_and_parent_exclusion(audit_client, audit_db, transport):
    _, _, parent_id, children, _ = generation(audit_db)
    transport["snapshots"][1].update(running=1, running_job_ids=[parent_id], queued=len(children), queued_job_ids=children)
    response = audit_client.get("/api/tasks", auth=ADMIN)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["total"] == 1 and data["server_now"].endswith("Z")
    pool = next(pool for pool in data["pools"] if pool["kind"] == "analysis")
    assert pool == {"kind": "analysis", "capacity": 3, "queued": 2, "running": 0}
    child = audit_client.get(f"/api/tasks/{children[1]}", auth=ADMIN).json()
    assert child["detail"]["queue_position"] == 2 and child["progress"] == 0


def test_counts_only_public_snapshot_does_not_invent_queue_order(audit_client, audit_db, transport):
    _, _, _, children, _ = generation(audit_db)
    transport["snapshots"] = [{"kind": "analysis", "capacity": 7, "queued": 2, "running": 3, "worker_alive": True}]
    response = audit_client.get("/api/tasks", auth=ADMIN)
    assert response.status_code == 200, response.text
    assert response.json()["pools"] == [{"kind": "analysis", "capacity": 7, "queued": 2, "running": 3}]
    child = audit_client.get(f"/api/tasks/{children[0]}", auth=ADMIN).json()
    assert child["detail"]["queue_position"] is None
    assert child["estimate"]["estimated_start_at"] is None and child["estimate"]["remaining_low_seconds"] is None


def test_cancel_commit_precedes_b2_parent_propagation(audit_client, audit_db, transport):
    _, _, parent, children, _ = generation(audit_db)
    response = audit_client.post(f"/api/tasks/{parent}/cancel", auth=ADMIN)
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "cancel_requested"
    assert transport["cancels"] == [parent]
    with audit_db() as session:
        assert all(session.get(JobRun, session.get(Job, child).current_run_id).status == "cancel_requested" for child in children)
        assert session.query(AiUsageLog).count() == 0


def test_cancel_no_run_keeps_legacy_history_unknown(audit_client, audit_db, transport):
    with audit_db() as session:
        job = Job(job_kind="ingest", status="queued", document_id=None)
        session.add(job)
        session.commit()
        job_id = job.id
    response = audit_client.post(f"/api/tasks/{job_id}/cancel", auth=ADMIN)
    assert response.status_code == 202, response.text
    assert response.json()["current_run"] is None and response.json()["started_at"] is None
    with audit_db() as session:
        assert session.query(JobRun).count() == 0


def test_retry_failed_children_new_operation_preserves_original_snapshots(audit_client, audit_db, transport):
    doc, old_op, parent, children, snapshots = generation(audit_db, ["succeeded", "failed"])
    with audit_db() as session:
        old_runs = [(run.id, run.finished_at) for run in session.query(JobRun).all()]
        failed_problem = session.get(Job, children[1]).problem_id
    response = audit_client.post(f"/api/tasks/{parent}/retry", auth=ADMIN, json={"client_idempotency_key": "retry-one"})
    assert response.status_code == 202, response.text
    data = response.json()
    assert data["id"] != parent and data["status"] == "queued" and data["detail"]["root_operation_id"] == old_op
    with audit_db() as session:
        target = session.get(Job, data["id"])
        new_op = session.get(AiOperation, target.operation_id)
        assert new_op.kind == "retry" and new_op.retry_of_job_id == parent and new_op.root_operation_id == old_op
        new_children = session.query(Job).filter(Job.parent_job_id == target.id).all()
        assert len(new_children) == 1 and new_children[0].problem_id == failed_problem
        assert json.loads(new_children[0].detail_json)["snapshot"] == snapshots[failed_problem]
        assert session.get(Job, children[0]).status == "succeeded"
        assert session.get(Job, children[1]).status == "failed"
        assert all(session.get(JobRun, run_id).finished_at == finished for run_id, finished in old_runs)
        assert session.query(AiUsageLog).count() == 0
    again = audit_client.post(f"/api/tasks/{parent}/retry", auth=ADMIN, json={"client_idempotency_key": "retry-one"})
    assert again.status_code == 202 and again.json()["id"] == data["id"]
    assert transport["retries"] == [data["id"], data["id"]]


@pytest.mark.parametrize("change", ["published", "content", "manual", "locked"])
def test_retry_uses_actual_b1_guards_without_rebasing_manual_content(audit_client, audit_db, transport, change):
    doc, _, parent, children, _ = generation(audit_db, ["failed", "failed"])
    with audit_db() as session:
        if change == "published":
            session.get(Document, doc).publication_status = "published"
        for child in children:
            problem = session.get(Problem, session.get(Job, child).problem_id)
            if change == "content":
                problem.content_revision += 1
                problem.confirmed_content_revision = problem.content_revision
            elif change in ("manual", "locked"):
                problem.field_meta_json = {path: {"version": 2 if change == "manual" else 0,
                    "locked": change == "locked", "source": "manual"} for path in ("answer", "steps")}
        session.commit()
        operation_count, run_count = session.query(AiOperation).count(), session.query(JobRun).count()
    response = audit_client.post(f"/api/tasks/{parent}/retry", auth=ADMIN, json={})
    assert response.status_code == 409, response.text
    with audit_db() as session:
        assert session.query(AiOperation).count() == operation_count and session.query(JobRun).count() == run_count
    assert transport["retries"] == []


def test_retry_unclosed_external_attempt_requires_ack(audit_client, audit_db, transport):
    _, _, parent, children, _ = generation(audit_db, ["failed", "failed"])
    with audit_db() as session:
        child = session.get(Job, children[0])
        session.add(AiUsageLog(job_id=child.id, run_id=child.current_run_id, operation_id=child.operation_id,
                              record_kind="http_attempt", status="unknown", call_id="unfinished", attempt_no=1,
                              request_started_at=NOW.replace(tzinfo=None), usage_known=False))
        session.commit()
    blocked = audit_client.post(f"/api/tasks/{parent}/retry", auth=ADMIN, json={})
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "possible_charge_requires_acknowledgement"
    response = audit_client.post(f"/api/tasks/{parent}/retry", auth=ADMIN,
                                 json={"acknowledge_possible_charge": True, "client_idempotency_key": "ack-retry"})
    assert response.status_code == 202, response.text
    with audit_db() as session:
        original = session.query(AiUsageLog).one()
        assert original.request_finished_at is None and original.usage_known is False


def test_parent_requests_and_summary_share_filters_including_descendants(audit_client, audit_db, transport):
    _, operation, parent, children, _ = generation(audit_db)
    runtime.start(parent, session_factory=audit_db)
    for child in children:
        runtime.start(child, session_factory=audit_db)
        attempt(audit_db, operation_id=operation, job_id=child)
    params = {"job_id": parent, "request_status": "succeeded"}
    requests = audit_client.get("/api/ai-usage/requests", auth=ADMIN, params=params)
    summary = audit_client.get("/api/ai-usage/summary", auth=ADMIN, params=params)
    assert requests.status_code == summary.status_code == 200
    assert requests.json()["total"] == summary.json()["totals"]["http_attempt_count"] == 2
    assert requests.json()["filters"] == summary.json()["filters"]
    assert summary.json()["totals"]["operation_count"] == 1
    direct = audit_client.get("/api/ai-usage/requests", auth=ADMIN, params={"job_id": parent, "include_descendants": False})
    assert direct.json()["total"] == 0


def test_http_json_and_business_failure_are_separate_in_http_api(audit_client, audit_db):
    assert pricing(audit_client).status_code == 200
    parsing = attempt(audit_db, body_text="invalid model JSON")
    business = attempt(audit_db)
    business.mark_business("failed", application_status="conflict", error="saved revision changed")
    unknown = attempt(audit_db, usage="unknown", code=500)
    parse_row = audit_client.get(f"/api/ai-usage/requests/{parsing.request_id}", auth=ADMIN).json()
    business_row = audit_client.get(f"/api/ai-usage/requests/{business.request_id}", auth=ADMIN).json()
    unknown_row = audit_client.get(f"/api/ai-usage/requests/{unknown.request_id}", auth=ADMIN).json()
    assert parse_row["http_status"] == 200 and parse_row["status"] == "failed" and parse_row["parse_status"] == "failed"
    assert business_row["status"] == "succeeded" and business_row["business_status"] == "failed" and business_row["application_status"] == "conflict"
    assert unknown_row["total_tokens"] is None and unknown_row["estimated_cost"] is None
    summary = audit_client.get("/api/ai-usage/summary", auth=ADMIN).json()["totals"]
    assert summary["http_attempt_count"] == 3 and summary["succeeded_count"] == 1 and summary["failed_count"] == 2
    assert summary["total_tokens"] is None and summary["costs"][0]["estimated_cost"] is None


def test_debug_zip_authorized_redacted_and_no_physical_path(audit_client, audit_db):
    trace = attempt(audit_db)
    debug = audit_client.get(f"/api/ai-usage/requests/{trace.request_id}/debug", auth=ADMIN)
    archive = audit_client.get(f"/api/ai-usage/requests/{trace.request_id}/debug.zip", auth=ADMIN)
    assert debug.status_code == archive.status_code == 200
    assert debug.headers["cache-control"] == archive.headers["cache-control"] == "no-store"
    assert debug.json()["request_parameters"]["system_prompt"] == "unchanged system"
    assert debug.json()["request_parameters"]["image_count"] == 1
    with zipfile.ZipFile(io.BytesIO(archive.content)) as files:
        assert set(files.namelist()) == {"request.json", "response.json", "metadata.json"}
        content = "\n".join(files.read(name).decode() for name in files.namelist())
    assert "fake-secret" not in content and "YWJjZA==" not in content and "base64," not in content
    assert str(DebugStore().root) not in content
    assert audit_client.get(f"/api/ai-usage/requests/{trace.request_id}/debug.zip", auth=READER).status_code == 403


def test_pricing_revision_unknown_partial_and_historical_currency_snapshot(audit_client, audit_db):
    response = pricing(audit_client)
    assert response.status_code == 200, response.text
    first = attempt(audit_db)
    update = pricing(audit_client, input_rate="9", output_rate="9", expected_revision=1)
    assert update.status_code == 200 and update.json()["revision"] == 2
    assert pricing(audit_client, expected_revision=1).status_code == 409
    historical = audit_client.get(f"/api/ai-usage/requests/{first.request_id}", auth=ADMIN).json()
    assert historical["pricing_snapshot"]["revision"] == 1 and Decimal(historical["estimated_cost"]) == Decimal("0.00004")
    assert pricing(audit_client, expected_revision=2, is_active=False).status_code == 200
    assert pricing(audit_client, currency="CNY", input_rate="2", output_rate="4").status_code == 200
    second = attempt(audit_db)
    summary = audit_client.get("/api/ai-usage/summary", auth=ADMIN).json()
    costs = {row["currency"]: Decimal(row["estimated_cost"]) for row in summary["totals"]["costs"]}
    assert costs == {"USD": Decimal("0.00004"), "CNY": Decimal("0.00008")}
    assert {row["currency"] for bucket in summary["series"] for row in bucket["costs"]} == {"USD", "CNY"}
    assert audit_client.get(f"/api/ai-usage/requests/{second.request_id}", auth=ADMIN).json()["cost_currency"] == "CNY"
    assert pricing(audit_client, input_rate="0.000000001").status_code == 422


def test_fixture_replay_is_not_http_usage_or_success_history(audit_client, audit_db):
    with audit_db() as session:
        row = AiUsageLog(record_kind="http_attempt", status="succeeded", usage_known=True,
            request_snapshot_json={"execution_mode": "fixture_replay"}, usage_json={"prompt_tokens": 999, "completion_tokens": 999, "total_tokens": 1998})
        session.add(row)
        session.commit()
        row_id = row.id
    requests = audit_client.get("/api/ai-usage/requests", auth=ADMIN).json()
    summary = audit_client.get("/api/ai-usage/summary", auth=ADMIN).json()
    assert requests["total"] == summary["totals"]["http_attempt_count"] == 0
    assert audit_client.get(f"/api/ai-usage/requests/{row_id}", auth=ADMIN).status_code == 404


def test_global_event_cursor_rejects_local_seq_and_keeps_every_child(audit_client, audit_db, transport):
    _, _, parent, children, _ = generation(audit_db)
    for child in children:
        runtime.event(child, "another local seq", session_factory=audit_db)
    bad = audit_client.get(f"/api/tasks/{parent}/events", auth=ADMIN,
                           params={"include_descendants": True, "after_seq": 1})
    assert bad.status_code == 422
    events, after = [], 0
    while True:
        response = audit_client.get(f"/api/tasks/{parent}/events", auth=ADMIN,
                                    params={"include_descendants": True, "after_id": after, "limit": 2})
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["next_seq"] is None
        if not page["items"]:
            break
        events.extend(row["id"] for row in page["items"])
        after = page["items"][-1]["id"]
    with audit_db() as session:
        assert events == [row.id for row in session.query(JobLog).order_by(JobLog.id)]
