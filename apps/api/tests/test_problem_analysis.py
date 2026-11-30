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


def test_manual_analysis_marks_and_clears_source(client, analysis_data):
    problem_id = analysis_data["manual_id"]

    response = client.put(
        f"/api/problems/{problem_id}/analysis",
        json={"answer": "x=1", "methods": ["韦达定理"], "confidence": 0.8},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["analysis_source"] == "manual"
    assert data["analysis_status"] == "done"

    response = client.put(f"/api/problems/{problem_id}/analysis", json={})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["analysis_source"] == ""
    assert data["analysis_status"] == "pending"


def test_analyze_manual_problem_requires_force(client, analysis_data, monkeypatch):
    problem_id = analysis_data["manual_id"]
    client.put(f"/api/problems/{problem_id}/analysis", json={"answer": "x=1"})

    calls: list[tuple] = []

    def fake_create(session, document_id, problem_ids, source_name):
        calls.append((document_id, list(problem_ids), source_name))
        return "job-1"

    monkeypatch.setattr(problems_routes, "create_analysis_jobs", fake_create)

    response = client.post(f"/api/problems/{problem_id}/analyze", json={})
    assert response.status_code == 409
    assert not calls

    response = client.post(f"/api/problems/{problem_id}/analyze", json={"force": True})
    assert response.status_code == 202, response.text
    assert response.json() == {"problem_id": problem_id, "job_id": "job-1"}
    assert calls and calls[0][1] == [problem_id]


def test_analyze_document_skips_manual_problems(client, analysis_data, monkeypatch):
    client.put(
        f"/api/problems/{analysis_data['manual_id']}/analysis",
        json={"answer": "2"},
    )

    captured: dict[str, list[str]] = {}

    def fake_create(session, document_id, problem_ids, source_name):
        captured["problem_ids"] = list(problem_ids)
        return "job-doc"

    monkeypatch.setattr(documents_routes, "create_analysis_jobs", fake_create)

    response = client.post(f"/api/documents/{analysis_data['document_id']}/analyze")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["queued"] == 1
    assert data["skipped_manual"] == 1
    assert data["skipped_active"] == 0
    assert data["job_id"] == "job-doc"
    assert captured["problem_ids"] == [analysis_data["auto_id"]]
