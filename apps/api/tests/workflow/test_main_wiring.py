"""Exercise real Main assembly/auth with isolated ORM, media and frontend bytes."""

from __future__ import annotations

import asyncio
import base64
import importlib
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from starlette.routing import Match, Mount

from app.config import DATA_DIR
from app.db import get_session
from app.models import AnswerEvidence, Document, Problem, ProblemImage, User, UserWrongProblem, utcnow
from app.routes.auth import hash_password


@pytest.fixture
def assembled_main(sessions, tmp_path, monkeypatch):
    from app import config, main

    assert DATA_DIR.is_relative_to(tmp_path.parents[1])
    dist = tmp_path / "apps/web/dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text("<html>B1 isolated SPA</html>")
    (dist / "app.js").write_text("/* B1 isolated frontend asset */")

    def isolated_session():
        with sessions() as session:
            try:
                yield session
            except Exception:
                session.rollback()
                raise

    try:
        with monkeypatch.context() as isolated:
            isolated.setattr(config, "REPO_ROOT", tmp_path)
            importlib.reload(main)
            app = main.app
            app.dependency_overrides[get_session] = isolated_session
            # No context manager: do not initialize workers or run startup jobs.
            client = TestClient(app)
            try:
                yield client, main
            finally:
                client.close()
                app.dependency_overrides.pop(get_session)
    finally:
        importlib.reload(main)


@pytest.fixture
def main_assets(sessions, assets_exam, png_bytes):
    did, pid = assets_exam["document_id"], assets_exam["problem_id"]
    image_rel, answer_rel = f"media/figures/{pid}/test.png", f"media/answers/{did}/test.png"
    for rel in (image_rel, answer_rel):
        path = DATA_DIR / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(png_bytes)
    with sessions() as session:
        image = ProblemImage(problem_id=pid, image_path=image_rel, sort_order=0)
        answer = AnswerEvidence(document_id=did, problem_id=pid, image_path=answer_rel)
        session.add_all([image, answer])
        session.commit()
        entries = [
            (f"document:{did}:original", assets_exam["pdf_path"], (DATA_DIR / assets_exam["pdf_path"]).read_bytes()),
            (f"page:{assets_exam['page_id']}:original", assets_exam["page_path"], png_bytes),
            (f"page:{assets_exam['page_id']}:cleaned", f"media/pages/{did}/cleaned.png", png_bytes),
            (f"image:{image.id}", image_rel, png_bytes),
            (f"answer:{answer.id}", answer_rel, png_bytes),
        ]
    return [{"locator": locator, "urls": [f"/api/assets/{locator}/content", f"/{rel}"],
             "bytes": data, "private": locator.startswith("answer:")} for locator, rel, data in entries]


def _assert_utc(payload):
    if isinstance(payload, dict):
        for key, value in payload.items():
            if key.endswith("_at") and value is not None:
                assert isinstance(value, str) and value.endswith("Z"), (key, value)
                assert datetime.fromisoformat(value).utcoffset() == timedelta(0)
            _assert_utc(value)
    elif isinstance(payload, list):
        for value in payload:
            _assert_utc(value)


def test_main_keeps_spa_and_utf8_auth_ahead_of_static(assembled_main, sessions, assets_exam):
    client, main = assembled_main
    with sessions() as session:
        session.add(User(id="utf8-teacher", username="教师🙂", password_hash=hash_password("凭据✓"), role="admin"))
        session.commit()
    headers = {"Authorization": "Basic " + base64.b64encode("教师🙂:凭据✓".encode()).decode()}
    login = client.post("/api/auth/login", headers=headers)
    assert login.status_code == 200 and login.json()["username"] == "教师🙂"
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": "Basic !invalid!"}).status_code == 401
    assert client.get("/api/auth/me", headers=headers).json()["id"] == "utf8-teacher"
    assert client.get(f"/media/{assets_exam['page_path'].removeprefix('media/')}", headers=headers).status_code == 200
    for path in ("/", "/problems/frontend-only"):
        response = client.get(path)
        assert response.status_code == 200 and response.text == "<html>B1 isolated SPA</html>"
    assert client.get("/app.js").text == "/* B1 isolated frontend asset */"
    missing = client.get("/api/not-a-route")
    assert missing.status_code == 404 and missing.json() == {"detail": "Not Found"}
    assert not any(isinstance(route, Mount) and route.path == "/media" for route in main.app.routes)
    static_index = next(i for i, route in enumerate(main.app.routes) if isinstance(route, Mount) and route.name == "web")
    paths = ("/api/auth/me", f"/api/workflow/documents/{assets_exam['document_id']}",
             f"/api/assets/page:{assets_exam['page_id']}:original/content", f"/{assets_exam['page_path']}")
    for path in paths:
        scope = {"type": "http", "method": "GET", "path": path, "root_path": ""}
        # FastAPI 0.165 retains included routers rather than flattening app.routes.
        first_match = next(i for i, route in enumerate(main.app.routes) if route.matches(scope)[0] is Match.FULL)
        assert first_match < static_index


def test_main_asset_visibility_publish_withdraw_utc_and_reference_retention(
    assembled_main, sessions, exam, main_assets, teacher_auth, student_auth,
):
    client, _ = assembled_main
    did, pid = exam["document_id"], exam["problem_id"]
    assert client.get(f"/api/workflow/documents/{did}", auth=student_auth).status_code == 403
    for entry in main_assets:
        for url in entry["urls"]:
            anonymous = client.get(url)
            assert anonymous.status_code == 401 and "Basic" in anonymous.headers["www-authenticate"]
            assert client.get(url, auth=student_auth).status_code == 404
            teacher = client.get(url, auth=teacher_auth)
            assert teacher.status_code == 200 and teacher.content == entry["bytes"]
            assert teacher.headers["cache-control"] == "private, no-store"
            assert teacher.headers["x-content-type-options"] == "nosniff"
    ranged = client.get(f"/api/assets/document:{did}:original/content", auth=teacher_auth, headers={"Range": "bytes=0-7"})
    assert ranged.status_code == 206 and ranged.content == b"%PDF-1.4"
    assert ranged.headers["content-range"].startswith("bytes 0-7/")
    saved = client.patch(f"/api/workflow/problems/{pid}/analysis", auth=teacher_auth,
                         json={"expected_revision": 1, "answer": "2"})
    assert saved.status_code == 200, saved.text
    _assert_utc(saved.json())
    confirmed = client.post(f"/api/workflow/problems/{pid}/confirm-content", auth=teacher_auth,
                            json={"expected_revision": saved.json()["revision"]})
    assert confirmed.status_code == 200, confirmed.text
    draft = client.get(f"/api/workflow/documents/{did}", auth=teacher_auth)
    assert draft.status_code == 200 and draft.json()["publication_status"] == "draft"
    _assert_utc(draft.json())
    published = client.post(f"/api/workflow/documents/{did}/publish", auth=teacher_auth,
                            json={"expected_revision": draft.json()["revision"], "confirm_final_answers": True})
    assert published.status_code == 200 and published.json()["published_at"].endswith("Z"), published.text
    _assert_utc(published.json())
    for entry in main_assets:
        for url in entry["urls"]:
            student = client.get(url, auth=student_auth)
            assert student.status_code == (404 if entry["private"] else 200), student.text
            if not entry["private"]:
                assert student.content == entry["bytes"]
    added = client.post("/api/user/wrong-problems", auth=student_auth, json={"problem_id": pid, "note": "private retained note"})
    assert added.status_code == 200 and added.json()["problem_id"] == pid, added.text
    withdrawn = client.post(f"/api/workflow/documents/{did}/withdraw", auth=teacher_auth,
                            json={"expected_revision": published.json()["revision"], "reason": "integration check"})
    assert withdrawn.status_code == 200 and withdrawn.json()["withdrawn_at"].endswith("Z"), withdrawn.text
    _assert_utc(withdrawn.json())
    for entry in main_assets:
        for url in entry["urls"]:
            assert client.get(url, auth=student_auth).status_code == 404
            teacher = client.get(url, auth=teacher_auth)
            assert teacher.status_code == 200 and teacher.content == entry["bytes"]
    archive = client.delete(f"/api/documents/{did}", auth=teacher_auth)
    assert archive.status_code == 409 and archive.json()["detail"]["code"] == "document_archive_contract_required"
    with sessions() as session:
        assert session.get(Document, did) is not None and session.get(Problem, pid) is not None
        assert session.get(UserWrongProblem, added.json()["id"]).note == "private retained note"


def test_main_media_never_falls_through_to_filesystem_or_spa(assembled_main, teacher_auth, student_auth, png_bytes):
    client, _ = assembled_main
    for rel in ("media/debug/unregistered.png", "media/crops/unregistered.png"):
        path = DATA_DIR / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(png_bytes)
        assert client.get(f"/{rel}").status_code == 401
        for auth in (teacher_auth, student_auth):
            blocked = client.get(f"/{rel}", auth=auth)
            assert blocked.status_code == 404 and blocked.content != png_bytes
    for path in ("/media/%252e%252e/debug/unregistered.png", "/api/assets/image:unknown/content"):
        assert client.get(path, auth=teacher_auth).status_code == 404


def test_main_deleted_problem_assets_remain_teacher_only(assembled_main, sessions, exam, main_assets, teacher_auth, student_auth):
    client, _ = assembled_main
    with sessions() as session:
        session.get(Document, exam["document_id"]).publication_status = "published"
        problem = session.get(Problem, exam["problem_id"])
        problem.deleted_at, problem.deleted_by = utcnow(), "admin"
        session.commit()
    for entry in main_assets:
        if not entry["locator"].startswith(("image:", "answer:")):
            continue
        for url in entry["urls"]:
            assert client.get(url, auth=student_auth).status_code == 404
            teacher = client.get(url, auth=teacher_auth)
            assert teacher.status_code == 200 and teacher.content == entry["bytes"]


@pytest.mark.parametrize("failure", ["body", "resume_pending_ingest"])
def test_main_shutdown_finally_is_preserved(assembled_main, sessions, monkeypatch, failure):
    from app.routes import auth

    _, main = assembled_main
    calls = []
    monkeypatch.setattr(main, "ensure_dirs", lambda: None)
    monkeypatch.setattr(main, "init_db", lambda: None)
    monkeypatch.setattr(main, "seed_all", lambda: None)
    monkeypatch.setattr(main, "SessionLocal", sessions)
    monkeypatch.setattr(main, "import_taxonomy", lambda session: None)
    monkeypatch.setattr(auth, "ensure_admin_user", lambda session: None)

    def resume(name):
        calls.append(name)
        if failure == name:
            raise RuntimeError("isolated startup failure")

    for name in ("resume_pending", "resume_pending_ingest", "resume_pending_analysis"):
        monkeypatch.setattr(main, name, lambda name=name: resume(name))
    monkeypatch.setattr(main, "shutdown_workers", lambda **kwargs: calls.append(("shutdown", kwargs)))

    async def run():
        async with main.lifespan(main.app):
            raise RuntimeError("isolated body failure")

    with pytest.raises(RuntimeError, match="isolated"):
        asyncio.run(run())
    assert calls[-1] == ("shutdown", {"wait": True, "timeout": 10})
