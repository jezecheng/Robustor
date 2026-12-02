"""Answer tests never contact a paid provider, a dev server, or real data."""

import httpx
import pytest


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("Real HTTP is forbidden in answer tests; use a fake VLM/transport")

    async def blocked_async(*args, **kwargs):
        blocked(*args, **kwargs)

    monkeypatch.setattr(httpx, "post", blocked)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", blocked)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", blocked_async)


@pytest.fixture
def answer_db(tmp_path, monkeypatch):
    """Real M0 schema, per-test SQLite and fake credentials, without main startup."""
    import json
    from types import SimpleNamespace

    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker

    from app.models import AiProvider, Base, Document, Problem, Solution, User
    from app.routes.auth import hash_password

    monkeypatch.delenv("VLM_API_KEY", raising=False)
    monkeypatch.setenv("RB_SECRET_KEY", "isolated-answer-tests-only")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    engine = create_engine(f"sqlite:///{data_dir / 'answers.db'}", connect_args={"check_same_thread": False, "timeout": 10})

    @event.listens_for(engine, "connect")
    def pragmas(connection, record):
        connection.execute("PRAGMA journal_mode=WAL")

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    document_id, problem_id, admin_id = "d" * 32, "a" * 32, "1" * 32
    with factory() as session:
        session.add_all([
            User(id=admin_id, username="teacher", password_hash=hash_password("test"), role="admin"),
            User(id="2" * 32, username="student", password_hash=hash_password("test"), role="user"),
            Document(id=document_id, source_name="isolated exam", subject="math", publication_status="draft", revision=1),
            Problem(id=problem_id, document_id=document_id, number="1", revision=1, content_revision=1,
                    content_json={"stem": "求 $x$", "options": [], "parts": []},
                    field_meta_json={"answer": {"version": 1, "locked": False}, "steps": {"version": 1, "locked": False}}),
            Solution(id="3" * 32, problem_id=problem_id, kind="analysis", latex=json.dumps({
                "answer": "旧答案", "steps": ["老师原步骤"], "thinking": "老师思路", "teacher_extra": "保留",
                "knowledge": {"direct": [], "prerequisites": []}, "parts": [],
            }, ensure_ascii=False)),
            AiProvider(id="4" * 32, name="fake provider", base_url="https://unit-test.invalid/v1", model="fake-vision",
                       api_key="fake-key-never-send-to-network", is_active=True),
        ])
        session.commit()
    yield SimpleNamespace(factory=factory, data_dir=data_dir, document_id=document_id, problem_id=problem_id,
                          admin_id=admin_id, engine=engine)
    engine.dispose()


@pytest.fixture
def answers_client(answer_db, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.answers import registry
    from app.answers.service import create_recognition
    from app.db import get_session
    from app.models import Job, JobRun
    from app.routes import answers

    app = FastAPI()
    app.include_router(answers.router, prefix="/api")

    def sessions():
        with answer_db.factory() as session:
            yield session

    app.dependency_overrides[get_session] = sessions
    monkeypatch.setattr(registry, "_binding", None)
    registered, queued = {}, []

    def register(kind, handler):
        registered[kind] = handler

    def enqueue(job_id):
        # The dispatcher must see committed B1-guarded Job/Run, not a half-row.
        with answer_db.factory() as session:
            job = session.get(Job, job_id)
            assert job and session.get(JobRun, job.current_run_id)
        queued.append(job_id)
        return True

    registry.install_registry(register, enqueue=enqueue, pool_name="analysis")
    monkeypatch.setattr(answers, "create_recognition", lambda session, request, *, actor_id:
                        create_recognition(session, request, actor_id=actor_id, data_dir=answer_db.data_dir))
    with TestClient(app) as client:
        client.answer_context = answer_db
        client.answer_registered = registered
        client.answer_queued = queued
        yield client


@pytest.fixture
def real_workflow():
    """Dependent tests remain explicitly skipped until the owner is synchronized."""
    pytest.importorskip("app.workflow.service", reason="B1 real core not synchronized; no fake Lock service is substituted")
    from app.answers.dependencies import workflow_api

    return workflow_api()


@pytest.fixture
def fake_ai(answer_db, tmp_path, monkeypatch):
    """Real B3 ExamVLM + explicitly injected zero-network HTTP transport."""
    import json
    from types import SimpleNamespace

    from app.exam import vlm
    from app.observability.debug import DebugStore
    from app.answers.prompts import RECOGNITION_SYSTEM
    from app.answers.verification import CATEGORIES

    monkeypatch.setattr(vlm, "RETRY_DELAYS", (0.0, 0.0))
    state = SimpleNamespace(calls=[], statuses=[], callback=None, payload_override=None, outcome="pass", usage=None,
                            debug=DebugStore(tmp_path / "debug"))

    def default_payload(payload):
        text = payload["messages"][1]["content"][0]["text"]
        if payload["messages"][0]["content"] == RECOGNITION_SYSTEM:
            evidence = json.loads(text.split("\n", 1)[1])
            return {"candidates": [{"number": "1", "evidence_ids": [item["evidence_id"] for item in evidence],
                "answer_latex": r"\begin{aligned}x&=\frac{1}{2}\\y&=\sqrt{x}\end{aligned}",
                "confidence": None, "note": "原图手写错误也保留"}], "notes": "不补步骤、不去手写"}
        target = json.loads(text.split("\n", 1)[1])["targets"][0]
        return {"opinions": [{"code": category, "outcome": state.outcome, "severity": "info", "confidence": 1,
            "problem_id": target["problem_id"], "part_id": target.get("part_id"), "detail": "逐项复核依据"} for category in CATEGORIES],
            "summary": "独立意见，不改保存答案"}

    def transport(url, *, json, headers, timeout):
        import json as json_module

        state.calls.append(json)
        if state.callback:
            state.callback(json, len(state.calls))
        status = state.statuses.pop(0) if state.statuses else 200
        if status != 200:
            return httpx.Response(status, json={"error": "fake transport status"}, request=httpx.Request("POST", url))
        result = state.payload_override(json) if callable(state.payload_override) else state.payload_override or default_payload(json)
        body = {"id": "fake-response-id", "choices": [{"message": {"content": json_module.dumps(result, ensure_ascii=False)}}]}
        if state.usage is not None:
            body["usage"] = state.usage
        return httpx.Response(200, json=body, headers={"x-request-id": "fake-provider-request"}, request=httpx.Request("POST", url))

    state.transport = transport
    state.factory = lambda session, **kwargs: vlm.ExamVLM(session, transport=transport, **kwargs)
    return state
