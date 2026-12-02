"""Tests use real M0 ORM in an isolated DB, without app.main/worker startup."""

from __future__ import annotations

import io
import socket
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.db import get_session
from app.models import Base, Document, Page, Problem, Solution, User
from app.routes.auth import hash_password
from app.workflow.content import normalize_content


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("workflow tests must not use real HTTP/TCP")
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)


@pytest.fixture
def sessions(tmp_path):
    approved = Path("/private/var/folders/ms/hth0clgn7m3fjszhn71m7t600000gn/T/opencode").resolve()
    assert tmp_path.resolve().is_relative_to(approved), "run with an approved --basetemp"
    engine = create_engine(f"sqlite:///{tmp_path / 'workflow.db'}", connect_args={"check_same_thread": False})
    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as session:
        session.add_all([User(id="admin", username="teacher", password_hash=hash_password("test"), role="admin"),
                         User(id="student", username="student", password_hash=hash_password("test"), role="user")])
        session.commit()
    yield factory
    engine.dispose()


@pytest.fixture
def workflow_client(sessions):
    from app.routes import assets, documents, export, problems, regions, stats, tags, taxonomy, user, workflow
    app = FastAPI()
    for module in (workflow, assets, documents, problems, regions, export, stats, tags, taxonomy, user):
        app.include_router(module.router, prefix="/api")
    app.include_router(assets.legacy_router)
    def isolated_session():
        with sessions() as session:
            try:
                yield session
            except Exception:
                session.rollback()
                raise
    app.dependency_overrides[get_session] = isolated_session
    with TestClient(app) as client:
        yield client


@pytest.fixture
def teacher_auth():
    return ("teacher", "test")


@pytest.fixture
def student_auth():
    return ("student", "test")


@pytest.fixture
def exam(sessions):
    with sessions() as session:
        document = Document(source_name="test-exam.pdf", subject="math", publication_status="draft", created_by="admin")
        session.add(document)
        session.flush()
        problem = Problem(document_id=document.id, source_key="source:immutable", number="7", section="一",
                          order_index=0, stem_latex="1+1=?", stem_text="1+1=?", status="pending",
                          content_json=normalize_content({"stem": "1+1=?", "custom": {"keep": 1}}))
        session.add(problem)
        session.commit()
        return {"document_id": document.id, "problem_id": problem.id}


@pytest.fixture
def multipart_exam(sessions, exam):
    with sessions() as session:
        problem = session.get(Problem, exam["problem_id"])
        problem.content_json = normalize_content({"stem": "shared passage", "parts": [
            {"part_id": "part-a", "number": "(1)", "stem": "first"},
            {"part_id": "part-b", "number": "(2)", "stem": "second"},
        ]})
        problem.stem_latex = "shared passage\n\n(1). first\n\n(2). second"
        problem.confirmed_content_revision = problem.content_revision
        session.add(Solution(problem_id=problem.id, kind="analysis", latex='{"answer":"(1) A\\n\\n(2) old B","knowledge":{"direct":["manual A tag","old B tag"]},"parts":[{"part_id":"part-a","number":"(1)","answer":"A","knowledge":{"direct":["manual A tag"]}},{"part_id":"part-b","number":"(2)","answer":"old B","knowledge":{"direct":["old B tag"]}}]}'))
        problem.field_meta_json = {"parts/part-a/answer": {"version": 1, "source": "manual"},
                                   "parts/part-a/knowledge.direct": {"version": 1, "source": "manual"}}
        session.commit()
    return exam


@pytest.fixture
def png_bytes():
    output = io.BytesIO()
    Image.new("RGB", (12, 8), "white").save(output, format="PNG")
    return output.getvalue()


@pytest.fixture
def assets_exam(sessions, exam, png_bytes):
    from app.config import DATA_DIR
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    page_path = f"media/pages/{exam['document_id']}/original.png"
    cleaned_path = f"media/pages/{exam['document_id']}/cleaned.png"
    pdf_path = f"media/uploads/{exam['document_id']}.pdf"
    for rel, data in ((page_path, png_bytes), (cleaned_path, png_bytes), (pdf_path, b"%PDF-1.4\ncontrolled original\n%%EOF")):
        path = DATA_DIR / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    with sessions() as session:
        document = session.get(Document, exam["document_id"])
        document.original_file_path = pdf_path
        document.page_count = 1
        page = Page(document_id=document.id, idx=1, image_path=page_path, cleaned_image_path=cleaned_path,
                    width=12, height=8, status="ready")
        session.add(page)
        session.commit()
        return {**exam, "page_id": page.id, "page_path": page_path, "pdf_path": pdf_path}
