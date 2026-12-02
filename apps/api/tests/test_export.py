"""导出功能测试 —— Anki .apkg 生成与预览。"""

from __future__ import annotations

import json
import tempfile
import zipfile
from pathlib import Path

import pytest

from app.db import SessionLocal
from app.models import Document, Problem, ProblemImage, ProblemTag, Solution, Tag


@pytest.fixture()
def export_data(client):
    """创建用于导出测试的数据：1 个文档 + 2 道题 + 知识点标签 + 解答。"""
    with SessionLocal() as session:
        # 创建文档（V3：导出可见性由文档发布状态决定）
        document = Document(
            subject="math",
            source_name="export-test",
            page_count=1,
            publication_status="published",
        )
        session.add(document)
        session.flush()

        # 创建题目 1
        problem1 = Problem(
            document_id=document.id,
            subject="math",
            stem_latex="x^2 - 5x + 6 = 0",
            stem_text="求方程 x^2 - 5x + 6 = 0 的解",
            status="confirmed",
        )
        # 创建题目 2
        problem2 = Problem(
            document_id=document.id,
            subject="math",
            stem_latex="\\frac{1}{2} + \\frac{1}{3}",
            stem_text="计算 1/2 + 1/3",
            status="confirmed",
        )
        session.add_all([problem1, problem2])
        session.flush()

        # 创建解答
        solution1_ref = Solution(
            problem_id=problem1.id,
            kind="reference",
            latex="x = 2 \\text{ 或 } x = 3",
            ink_role="answer",
            confidence=1.0,
        )
        solution1_student = Solution(
            problem_id=problem1.id,
            kind="student",
            latex="x = 2",
            ink_role="answer",
            confidence=0.8,
        )
        solution2_ref = Solution(
            problem_id=problem2.id,
            kind="reference",
            latex="\\frac{5}{6}",
            ink_role="answer",
            confidence=1.0,
        )
        session.add_all([solution1_ref, solution1_student, solution2_ref])

        # 获取已存在的标签或创建新的
        tag1 = session.query(Tag).filter(
            Tag.type == "knowledge", Tag.name == "一元二次方程"
        ).first()
        tag2 = session.query(Tag).filter(
            Tag.type == "knowledge", Tag.name == "因式分解"
        ).first()
        tag3 = session.query(Tag).filter(
            Tag.type == "knowledge", Tag.name == "分数运算"
        ).first()

        if not tag3:
            tag3 = Tag(type="knowledge", name="分数运算", normalized_name="分数运算", status="approved")
            session.add(tag3)
            session.flush()

        # 关联标签
        if tag1:
            session.add(ProblemTag(problem_id=problem1.id, tag_id=tag1.id, weight=1.0, source="ai"))
        if tag2:
            session.add(ProblemTag(problem_id=problem1.id, tag_id=tag2.id, weight=0.8, source="ai"))
        if tag3:
            session.add(ProblemTag(problem_id=problem2.id, tag_id=tag3.id, weight=1.0, source="ai"))

        session.commit()

        payload = {
            "document_id": document.id,
            "problem1_id": problem1.id,
            "problem2_id": problem2.id,
        }

    try:
        yield payload
    finally:
        # 清理测试数据
        with SessionLocal() as session:
            problem_ids = (payload["problem1_id"], payload["problem2_id"])
            session.query(ProblemTag).filter(ProblemTag.problem_id.in_(problem_ids)).delete(
                synchronize_session=False
            )
            session.query(Solution).filter(Solution.problem_id.in_(problem_ids)).delete(
                synchronize_session=False
            )
            session.query(ProblemImage).filter(ProblemImage.problem_id.in_(problem_ids)).delete(
                synchronize_session=False
            )
            session.query(Problem).filter(Problem.id.in_(problem_ids)).delete(
                synchronize_session=False
            )
            session.query(Document).filter(Document.id == payload["document_id"]).delete(
                synchronize_session=False
            )
            session.commit()


def test_preview_returns_count_and_sample(client, admin_auth, export_data):
    """预览返回正确的题目数量和示例 HTML。"""
    response = client.post(
        "/api/export/preview",
        auth=admin_auth,
        json={
            "problem_ids": [export_data["problem1_id"], export_data["problem2_id"]],
            "config": {
                "front": ["stem"],
                "back": ["answer", "wrong", "knowledge"],
                "group_by": "knowledge",
                "include_tags": True,
            },
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()

    assert data["count"] == 2
    assert data["sample"] is not None
    assert "front_html" in data["sample"]
    assert "back_html" in data["sample"]
    # 检查 HTML 包含关键内容
    assert "robustor-card" in data["sample"]["front_html"]
    assert "stem" in data["sample"]["front_html"]


def test_preview_with_filter(client, admin_auth, export_data):
    """使用筛选条件预览。"""
    response = client.post(
        "/api/export/preview",
        auth=admin_auth,
        json={
            "filter": {"subject": "math"},
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    # 至少包含测试创建的 2 道数学题
    assert data["count"] >= 2


def test_preview_rejects_nonexistent_problem_id(client, admin_auth):
    """V3：请求不存在/已下架的题目 ID 直接报 404，而非静默返回 count=0。"""
    response = client.post(
        "/api/export/preview",
        auth=admin_auth,
        json={"problem_ids": ["nonexistent-id"]},
    )
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "problem_not_found"


def test_preview_empty_result(client, admin_auth):
    """没有匹配题目的筛选条件返回 count=0。"""
    response = client.post(
        "/api/export/preview",
        auth=admin_auth,
        json={"filter": {"subject": "nonexistent-subject"}},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["count"] == 0
    assert data["sample"] is None


def test_export_anki_generates_valid_apkg(client, admin_auth, export_data):
    """导出生成有效的 .apkg 文件。"""
    response = client.post(
        "/api/export/anki",
        auth=admin_auth,
        json={
            "problem_ids": [export_data["problem1_id"], export_data["problem2_id"]],
            "config": {
                "front": ["stem"],
                "back": ["answer", "wrong", "knowledge"],
                "group_by": "knowledge",
                "include_tags": True,
                "deck_name": "测试牌组",
            },
        },
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/octet-stream"
    assert "attachment" in response.headers.get("content-disposition", "")

    # 验证是有效的 ZIP 文件（.apkg 是 ZIP 格式）
    with tempfile.NamedTemporaryFile(suffix=".apkg", delete=False) as tmp:
        tmp.write(response.content)
        tmp_path = tmp.name

    try:
        with zipfile.ZipFile(tmp_path, "r") as zf:
            names = zf.namelist()
            # .apkg 应包含 collection.anki2 和 media 文件
            assert "collection.anki2" in names or "collection.anki21" in names
            assert "media" in names
    finally:
        Path(tmp_path).unlink()


def test_export_anki_empty_returns_400(client, admin_auth):
    """没有可导出题目时返回 400 错误（空筛选结果）。"""
    response = client.post(
        "/api/export/anki",
        auth=admin_auth,
        json={"filter": {"subject": "nonexistent-subject"}},
    )
    assert response.status_code == 400
    assert "没有可导出的题目" in response.json()["detail"]


def test_export_anki_rejects_nonexistent_problem_id(client, admin_auth):
    """V3：导出不存在的题目 ID 直接报 404。"""
    response = client.post(
        "/api/export/anki",
        auth=admin_auth,
        json={"problem_ids": ["nonexistent-id"]},
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "problem_not_found"


def test_export_with_subject_grouping(client, admin_auth, export_data):
    """按科目分组导出。"""
    response = client.post(
        "/api/export/anki",
        auth=admin_auth,
        json={
            "problem_ids": [export_data["problem1_id"]],
            "config": {
                "front": ["stem"],
                "back": ["answer"],
                "group_by": "subject",
                "include_tags": False,
            },
        },
    )
    assert response.status_code == 200


def test_export_with_document_grouping(client, admin_auth, export_data):
    """按文档分组导出（单一牌组）。"""
    response = client.post(
        "/api/export/anki",
        auth=admin_auth,
        json={
            "problem_ids": [export_data["problem1_id"], export_data["problem2_id"]],
            "config": {
                "front": ["stem", "images"],
                "back": ["answer", "wrong", "knowledge"],
                "group_by": "document",
                "include_tags": True,
            },
        },
    )
    assert response.status_code == 200


def test_preview_includes_latex_content(client, admin_auth, export_data):
    """预览 HTML 包含 LaTeX 内容。"""
    response = client.post(
        "/api/export/preview",
        auth=admin_auth,
        json={
            "problem_ids": [export_data["problem1_id"]],
            "config": {
                "front": ["stem"],
                "back": ["answer", "wrong"],
            },
        },
    )
    assert response.status_code == 200
    data = response.json()
    # 检查 LaTeX 内容被正确包含
    assert "x" in data["sample"]["front_html"]  # LaTeX 中的 x


def test_preview_marks_ai_answer_with_confidence(client, admin_auth, export_data):
    """AI 生成的答案在导出预览中带信心指数标识，且不泄露原始 JSON。"""
    with SessionLocal() as session:
        problem = session.get(Problem, export_data["problem1_id"])
        problem.analysis_source = "ai"
        session.add(
            Solution(
                problem_id=problem.id,
                kind="analysis",
                latex=json.dumps({"answer": "x=2 或 x=3", "confidence": 0.62}),
                ink_role="print",
                confidence=0.62,
            )
        )
        session.commit()

    response = client.post(
        "/api/export/preview",
        auth=admin_auth,
        json={
            "problem_ids": [export_data["problem1_id"]],
            "config": {"front": ["stem"], "back": ["answer"]},
        },
    )
    assert response.status_code == 200, response.text
    back_html = response.json()["sample"]["back_html"]
    assert "答案由 AI 生成" in back_html
    assert "信心指数 62%" in back_html
    assert "confidence" not in back_html


def test_preview_hides_ai_notice_for_manual_answer(client, admin_auth, export_data):
    """人工校正过的题目不显示 AI 标识。"""
    with SessionLocal() as session:
        problem = session.get(Problem, export_data["problem1_id"])
        problem.analysis_source = "manual"
        session.add(
            Solution(
                problem_id=problem.id,
                kind="analysis",
                latex=json.dumps({"answer": "x=2 或 x=3", "confidence": 0.62}),
                ink_role="print",
                confidence=0.62,
            )
        )
        session.commit()

    response = client.post(
        "/api/export/preview",
        auth=admin_auth,
        json={
            "problem_ids": [export_data["problem1_id"]],
            "config": {"front": ["stem"], "back": ["answer"]},
        },
    )
    assert response.status_code == 200, response.text
    assert "答案由 AI 生成" not in response.json()["sample"]["back_html"]


def test_export_filter_by_weak_only(client, admin_auth, export_data):
    """薄弱点筛选（无 wrong mark 时应为空）。"""
    response = client.post(
        "/api/export/preview",
        auth=admin_auth,
        json={
            "filter": {"weak_only": True},
        },
    )
    assert response.status_code == 200
    # 测试数据没有 wrong mark，所以应该没有匹配
    # 这里只验证 API 能正常处理 weak_only 参数
