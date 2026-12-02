"""旧入口安全守卫的负例测试。

覆盖 routes/exam.py 的两类守卫：
1. HTTP 入口整体失败关闭 —— 旧写入/删除路由对任何角色都返回 409，
   非 admin（学生）更会先被 403 挡下；读取已发布内容仍可访问。
2. 复用型辅助函数的纵深防御 —— _import_paper_problems /
   _mark_wrong_problems / _attach_figures 一旦面向已发布试卷，必须
   以 409 published_read_only 拒绝，且不改动/删除任何数据。
"""

from __future__ import annotations

import base64
import io

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import get_session
from app.models import Base, Document, Problem, ProblemImage, User
from app.routes.auth import hash_password
from app.routes.exam import (
    _attach_figures,
    _import_paper_problems,
    _mark_wrong_problems,
    router as exam_router,
)

ADMIN = ("teacher", "test")
STUDENT = ("student", "test")


@pytest.fixture
def db(tmp_path, monkeypatch):
    from app import storage as storage_module

    root = tmp_path / "data"
    root.mkdir()
    monkeypatch.setattr(storage_module, "DATA_DIR", root)
    engine = create_engine(f"sqlite:///{root / 'test.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        session.add_all([
            User(id="teacher", username="teacher", password_hash=hash_password("test"), role="admin"),
            User(id="student", username="student", password_hash=hash_password("test"), role="user"),
        ])
        session.commit()
    yield factory, root
    engine.dispose()


@pytest.fixture
def client(db):
    factory, _root = db

    def sessions():
        with factory() as session:
            yield session

    app = FastAPI()
    app.include_router(exam_router, prefix="/api")
    app.dependency_overrides[get_session] = sessions
    with TestClient(app) as test_client:
        yield test_client


def _seed(factory, publication_status="draft"):
    with factory() as session:
        document = Document(id="doc-1", subject="math", source_name="卷子",
                            publication_status=publication_status, page_count=1)
        problem = Problem(id="prob-1", document_id="doc-1", subject="math",
                          section="一、选择题", number="1", stem_latex="A", stem_text="A", status="draft")
        session.add_all([document, problem])
        session.commit()


def _png_dataurl(color="red"):
    stream = io.BytesIO()
    with Image.new("RGB", (1, 1), color) as image:
        image.save(stream, format="PNG")
    return "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode("ascii")


# ---------------------------------------------------------------- HTTP 入口守卫

def test_unauthenticated_cannot_reach_legacy_exam(client):
    assert client.get("/api/exam/jobs").status_code == 401


def test_student_is_forbidden_from_legacy_exam_entry(client, db):
    """学生（非 admin）连读取任务列表都被 403 挡下，更不可能修改。"""
    _seed(db[0])
    assert client.get("/api/exam/jobs", auth=STUDENT).status_code == 403
    # 学生尝试触发旧导入写入 -> 先撞 403，绝不会落到写库逻辑
    resp = client.post("/api/exam/import-selected", auth=STUDENT,
                       json={"job_id": "j", "mode": "paper"})
    assert resp.status_code == 403


def test_admin_legacy_write_is_closed_with_409(client, db):
    """即便是 admin，旧导入/删除写入路由也整体失败关闭为 409。"""
    _seed(db[0])
    resp = client.post("/api/exam/import-selected", auth=ADMIN,
                       json={"job_id": "j", "mode": "paper"})
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "workflow_route_required"

    deletion = client.delete("/api/exam/jobs/any-id", auth=ADMIN)
    assert deletion.status_code == 409


def test_published_content_stays_untouched_after_blocked_writes(client, db):
    """被拒的旧写入不得改动已发布题目。"""
    _seed(db[0], publication_status="published")
    client.post("/api/exam/import-selected", auth=ADMIN, json={"job_id": "j", "mode": "paper"})
    with db[0]() as session:
        assert session.get(Document, "doc-1").publication_status == "published"
        assert session.get(Problem, "prob-1").status == "draft"


# ------------------------------------------------- 复用辅助函数的纵深防御（已发布只读）

def test_import_paper_problems_refuses_published_document(db):
    """整卷入库助手面向已发布试卷必须 409，且不得确认/删除任何题目。"""
    factory, _root = db
    _seed(factory, publication_status="published")
    with factory() as session:
        with pytest.raises(HTTPException) as error:
            _import_paper_problems(
                session, "doc-1",
                [{"section": "一、选择题", "number": "1", "stem": "改写后的题干"}],
                {}, [],
            )
    assert error.value.status_code == 409
    assert error.value.detail["code"] == "published_read_only"
    with factory() as session:
        problem = session.get(Problem, "prob-1")
        assert problem is not None
        assert problem.status == "draft"
        assert problem.stem_latex == "A"


def test_mark_wrong_problems_refuses_published_document(db):
    factory, _root = db
    _seed(factory, publication_status="published")
    with factory() as session:
        with pytest.raises(HTTPException) as error:
            _mark_wrong_problems(
                session, "doc-1", ["1"],
                [{"number": "1", "section": "一、选择题", "stem": "A"}], {},
            )
    assert error.value.status_code == 409
    assert error.value.detail["code"] == "published_read_only"
    with factory() as session:
        assert session.get(Problem, "prob-1").is_wrong is False


def test_attach_figures_refuses_published_document(db):
    factory, _root = db
    _seed(factory, publication_status="published")
    with factory() as session:
        problem = session.get(Problem, "prob-1")
        with pytest.raises(HTTPException) as error:
            _attach_figures(session, problem, [_png_dataurl()])
    assert error.value.status_code == 409
    assert error.value.detail["code"] == "published_read_only"
    with factory() as session:
        assert session.query(ProblemImage).filter(ProblemImage.problem_id == "prob-1").count() == 0


def test_draft_helpers_still_work(db):
    """守卫只拦已发布：草稿试卷仍可正常整卷入库。"""
    factory, _root = db
    _seed(factory, publication_status="draft")
    with factory() as session:
        imported = _import_paper_problems(
            session, "doc-1",
            [{"section": "一、选择题", "number": "1", "stem": "A"}],
            {}, [],
        )
    assert imported == ["prob-1"]
    with factory() as session:
        assert session.get(Problem, "prob-1").status == "confirmed"
