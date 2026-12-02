from __future__ import annotations

import base64
import os

from app.config import DATA_DIR
from app.models import AnswerEvidence, Document, Page, Problem, ProblemImage
from app.workflow.assets import add_problem_image


def test_page_pdf_cleaned_and_legacy_binaries_recheck_publication(workflow_client, teacher_auth, student_auth, sessions, assets_exam, png_bytes):
    did, page_id = assets_exam["document_id"], assets_exam["page_id"]
    urls = [f"/api/assets/document:{did}:original/content", f"/api/assets/page:{page_id}:original/content",
            f"/api/assets/page:{page_id}:cleaned/content", f"/media/{assets_exam['page_path'].removeprefix('media/')}"]
    for url in urls:
        assert workflow_client.get(url).status_code == 401
        assert workflow_client.get(url, auth=student_auth).status_code == 404
        teacher = workflow_client.get(url, auth=teacher_auth)
        assert teacher.status_code == 200, teacher.text
        assert teacher.headers["cache-control"] == "private, no-store"
        assert teacher.headers["x-content-type-options"] == "nosniff"
    with sessions() as session:
        session.get(Document, did).publication_status = "published"
        session.commit()
    for url in urls:
        assert workflow_client.get(url, auth=student_auth).status_code == 200
    with sessions() as session:
        session.get(Document, did).publication_status = "draft"
        session.commit()
    for url in urls:
        assert workflow_client.get(url, auth=student_auth).status_code == 404


def test_pdf_stream_supports_range_and_returns_actual_bytes(workflow_client, teacher_auth, assets_exam):
    url = f"/api/assets/document:{assets_exam['document_id']}:original/content"
    response = workflow_client.get(url, auth=teacher_auth, headers={"Range": "bytes=0-7"})
    assert response.status_code == 206, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-range"].startswith("bytes 0-7/")
    assert response.content == b"%PDF-1.4"
    assert workflow_client.get(url, auth=teacher_auth, headers={"Range": "bytes=9000-"}).status_code == 416
    assert workflow_client.get(url, auth=teacher_auth, headers={"Range": "bytes=0-1,4-5"}).status_code == 416


def test_resource_ownership_unknown_paths_and_symlinks_are_not_filesystem_fallback(workflow_client, teacher_auth, sessions, assets_exam, png_bytes):
    unknown = DATA_DIR / "media/debug/unknown.png"
    unknown.parent.mkdir(parents=True, exist_ok=True)
    unknown.write_bytes(png_bytes)
    assert workflow_client.get("/media/debug/unknown.png", auth=teacher_auth).status_code == 404
    assert workflow_client.get("/media/%252e%252e/debug/unknown.png", auth=teacher_auth).status_code == 404
    outside = DATA_DIR.parent / "outside-secret.png"
    outside.write_bytes(png_bytes)
    link = DATA_DIR / f"media/pages/{assets_exam['document_id']}/symlink.png"
    link.symlink_to(outside)
    with sessions() as session:
        session.get(Page, assets_exam["page_id"]).image_path = str(link.relative_to(DATA_DIR))
        session.commit()
    url = f"/api/assets/page:{assets_exam['page_id']}:original/content"
    assert workflow_client.get(url, auth=teacher_auth).status_code == 404
    with sessions() as session:
        session.get(Page, assets_exam["page_id"]).image_path = "media/../../outside-secret.png"
        session.commit()
    assert workflow_client.get(url, auth=teacher_auth).status_code == 404


def test_answer_evidence_is_admin_only_even_for_published_document(workflow_client, teacher_auth, student_auth, sessions, assets_exam, png_bytes):
    rel = f"media/answers/{assets_exam['document_id']}/handwritten.png"
    path = DATA_DIR / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png_bytes)
    with sessions() as session:
        session.get(Document, assets_exam["document_id"]).publication_status = "published"
        evidence = AnswerEvidence(document_id=assets_exam["document_id"], problem_id=assets_exam["problem_id"], image_path=rel)
        session.add(evidence)
        session.commit()
        evidence_id = evidence.id
    assert workflow_client.get(f"/api/assets/answer:{evidence_id}/content", auth=student_auth).status_code == 404
    assert workflow_client.get(f"/media/{rel.removeprefix('media/')}", auth=student_auth).status_code == 404
    assert workflow_client.get(f"/api/assets/answer:{evidence_id}/content", auth=teacher_auth).content == png_bytes


def test_image_upload_validates_bytes_and_invalidates_content_confirmation(workflow_client, teacher_auth, student_auth, sessions, exam, png_bytes):
    pid = exam["problem_id"]
    with sessions() as session:
        problem = session.get(Problem, pid)
        problem.confirmed_content_revision = problem.content_revision
        session.commit()
    endpoint = f"/api/workflow/problems/{pid}/images?expected_revision=1"
    invalid = workflow_client.post(endpoint, auth=teacher_auth,
                                   json={"image_data": "data:image/png;base64," + base64.b64encode(b"not an image").decode()})
    assert invalid.status_code == 422, invalid.text
    uploaded = workflow_client.post(endpoint, auth=teacher_auth,
                                    json={"image_data": "data:image/png;base64," + base64.b64encode(png_bytes).decode(), "caption": "diagram"})
    assert uploaded.status_code == 201, uploaded.text
    image = uploaded.json()
    assert image["sort_order"] == 0
    assert image["image_url"].startswith("/api/assets/image:")
    assert workflow_client.get(image["image_url"], auth=student_auth).status_code == 404
    assert workflow_client.get(image["image_url"], auth=teacher_auth).status_code == 200
    with sessions() as session:
        problem = session.get(Problem, pid)
        assert problem.confirmed_content_revision is None
        assert problem.content_revision == 2
        revision = problem.revision
    deleted = workflow_client.delete(f"/api/workflow/problems/{pid}/images/{image['id']}?expected_revision={revision}", auth=teacher_auth)
    assert deleted.status_code == 204, deleted.text
    assert workflow_client.get(image["image_url"], auth=teacher_auth).status_code == 404


def test_rollback_removes_only_new_uncommitted_image(sessions, exam, png_bytes):
    with sessions() as session:
        image = add_problem_image(session, exam["problem_id"], png_bytes, expected_revision=1, actor_id="admin")
        path = DATA_DIR / image.image_path
        assert path.is_file()
        session.rollback()
        assert not path.exists()
    with sessions() as session:
        assert not session.query(ProblemImage).count()
