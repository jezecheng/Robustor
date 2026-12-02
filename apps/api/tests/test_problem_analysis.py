"""AI 解答来源标记、信心指数与重新生成接口测试。"""

from __future__ import annotations

import json

import pytest

from app.db import SessionLocal
from app.models import Document, Problem, Solution
from app.routes import documents as documents_routes
from app.routes import problems as problems_routes


@pytest.fixture()
def analysis_data(client):
    """1 份试卷 + 2 道题（manual / auto 各一），manual 带 AI 详解。"""
    with SessionLocal() as session:
        document = Document(subject="math", source_name="analysis-test", page_count=1)
        session.add(document)
        session.flush()

        manual = Problem(
            document_id=document.id,
            subject="math",
            stem_latex="1+1",
            stem_text="",
            status="confirmed",
        )
        auto = Problem(
            document_id=document.id,
            subject="math",
            stem_latex="2+2",
            stem_text="",
            status="confirmed",
        )
        session.add_all([manual, auto])
        session.flush()

        session.add_all([
            Solution(
                problem_id=manual.id,
                kind="reference",
                latex="2",
                ink_role="print",
                confidence=0.95,
            ),
            Solution(
                problem_id=manual.id,
                kind="analysis",
                latex=json.dumps({"answer": "2", "confidence": 0.95, "methods": ["加法"]}),
                ink_role="print",
                confidence=0.95,
            ),
        ])

        payload = {
            "document_id": document.id,
            "manual_id": manual.id,
            "auto_id": auto.id,
        }
        session.commit()

    try:
        yield payload
    finally:
        with SessionLocal() as session:
            problem_ids = (payload["manual_id"], payload["auto_id"])
            session.query(Solution).filter(Solution.problem_id.in_(problem_ids)).delete(
                synchronize_session=False
            )
            session.query(Problem).filter(Problem.id.in_(problem_ids)).delete(
                synchronize_session=False
            )
            session.query(Document).filter(Document.id == payload["document_id"]).delete(
                synchronize_session=False
            )
            session.commit()


def test_manual_analysis_marks_and_clears_source(client, admin_auth, analysis_data):
    problem_id = analysis_data["manual_id"]

    response = client.put(
        f"/api/problems/{problem_id}/analysis",
        auth=admin_auth,
        json={"answer": "x=1", "methods": ["韦达定理"], "confidence": 0.8},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["analysis_source"] == "manual"
    assert data["analysis_status"] == "done"

    # V3：空 patch 是 no-op，不再隐式清空 analysis，来源/状态保持不变。
    response = client.put(f"/api/problems/{problem_id}/analysis", auth=admin_auth, json={})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["analysis_source"] == "manual"
    assert data["analysis_status"] == "done"


@pytest.mark.skip(
    reason="V3 移除了 analyze 的 force 门控（manual 来源不再是锁），"
    "且 create_analysis_jobs 已被 prepare_generation/dispatch_generation 取代。"
    "派发前置校验（内容确认/锁/跳过）由 tests/workflow/test_preflight.py 与 "
    "test_services.py、test_api.py 的 generate 用例覆盖。"
)
def test_analyze_manual_problem_no_longer_requires_force(client, admin_auth, analysis_data, monkeypatch):
    """V3：manual 来源不再是锁，analyze 直接派发，无需 force（force 已被忽略）。"""
    from app.workflow import generation as generation_mod

    problem_id = analysis_data["manual_id"]
    client.put(f"/api/problems/{problem_id}/analysis", auth=admin_auth, json={"answer": "x=1"})

    captured: dict[str, list[str]] = {}

    class FakeResult:
        job_id = "job-1"

    def fake_dispatch(session, plan, actor_id):
        captured["problem_ids"] = list(plan.problem_ids)
        return FakeResult()

    monkeypatch.setattr(generation_mod, "dispatch_generation", fake_dispatch)
    monkeypatch.setattr(problems_routes, "dispatch_generation", fake_dispatch)

    response = client.post(f"/api/problems/{problem_id}/analyze", auth=admin_auth, json={})
    assert response.status_code == 202, response.text
    assert response.json() == {"problem_id": problem_id, "job_id": "job-1"}
    assert captured["problem_ids"] == [problem_id]


@pytest.mark.skip(
    reason="V3 文档级 analyze 不再把 manual 题当作跳过项（skipped_manual 恒为 0），"
    "改用 prepare_generation/dispatch_generation。相应的派发与跳过语义由 "
    "tests/workflow/test_preflight.py 与 test_services.py 覆盖。"
)
def test_analyze_document_no_longer_skips_manual_problems(client, admin_auth, analysis_data, monkeypatch):
    """V3：文档级 analyze 不再把 manual 题当作跳过项，skipped_manual 恒为 0。"""
    from app.workflow import generation as generation_mod

    client.put(
        f"/api/problems/{analysis_data['manual_id']}/analysis",
        auth=admin_auth,
        json={"answer": "2"},
    )

    captured: dict[str, list[str]] = {}

    class FakeResult:
        job_id = "job-doc"

    def fake_dispatch(session, plan, actor_id):
        captured["problem_ids"] = list(plan.problem_ids)
        return FakeResult()

    monkeypatch.setattr(generation_mod, "dispatch_generation", fake_dispatch)
    monkeypatch.setattr(documents_routes, "dispatch_generation", fake_dispatch)

    response = client.post(f"/api/documents/{analysis_data['document_id']}/analyze", auth=admin_auth)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["queued"] == 2
    assert data["skipped_manual"] == 0
    assert data["skipped_active"] == 0
    assert data["job_id"] == "job-doc"
    # manual 题也被纳入派发，不再因 manual 来源被过滤。
    assert set(captured["problem_ids"]) == {analysis_data["manual_id"], analysis_data["auto_id"]}
