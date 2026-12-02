from __future__ import annotations

import base64
import json

import pytest

from app.models import AiOperation, Document, Problem, Solution, UserWrongProblem


def test_workbench_requires_admin(workflow_client, teacher_auth, student_auth, exam):
    url = f"/api/workflow/documents/{exam['document_id']}"
    assert workflow_client.get(url).status_code == 401
    assert workflow_client.get(url, auth=student_auth).status_code == 403
    response = workflow_client.get(url, auth=teacher_auth)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["publication_status"] == "draft"
    assert body["problems"]["total"] == 1
    assert body["counts"]["confirmed_content_count"] == 0
    assert body["created_at"].endswith("Z")
    assert body["capabilities"]["can_edit"]


def test_old_confirmed_status_cannot_make_draft_public(workflow_client, student_auth, sessions, exam):
    with sessions() as session:
        session.get(Problem, exam["problem_id"]).status = "confirmed"
        session.commit()
    assert workflow_client.get(f"/api/problems/{exam['problem_id']}", auth=student_auth).status_code == 404
    response = workflow_client.get("/api/problems?status=all", auth=student_auth)
    assert response.status_code == 200 and response.json()["total"] == 0
    assert workflow_client.get("/api/documents", auth=student_auth).json() == []
    assert workflow_client.get("/api/stats/overview", auth=student_auth).json()["total"] == 0
    assert workflow_client.get(f"/api/taxonomy/problems/{exam['problem_id']}/path", auth=student_auth).status_code == 404
    assert workflow_client.post("/api/user/wrong-problems", auth=student_auth, json={"problem_id": exam["problem_id"]}).status_code == 404
    assert workflow_client.post("/api/export/preview", auth=student_auth, json={"problem_ids": [exam["problem_id"]]}).status_code == 404
    assert workflow_client.post("/api/export/latex", auth=student_auth,
                                json={"document_id": exam["document_id"], "format": "latex"}).status_code == 404


def test_document_publication_is_authority_even_when_legacy_status_pending(workflow_client, student_auth, sessions, exam):
    with sessions() as session:
        session.get(Document, exam["document_id"]).publication_status = "published"
        session.commit()
    detail = workflow_client.get(f"/api/problems/{exam['problem_id']}", auth=student_auth)
    assert detail.status_code == 200, detail.text
    assert detail.json()["status"] == "confirmed"
    assert workflow_client.get("/api/problems?status=all", auth=student_auth).json()["total"] == 1
    assert workflow_client.get("/api/stats/overview", auth=student_auth).json()["total"] == 1
    assert workflow_client.get("/api/documents", auth=student_auth).json()[0]["problem_count"] == 1


def test_revision_guard_null_clear_and_unknown_fields_preserved(workflow_client, teacher_auth, sessions, multipart_exam):
    problem_id = multipart_exam["problem_id"]
    with sessions() as session:
        row = session.query(Solution).filter(Solution.problem_id == problem_id, Solution.kind == "analysis").one()
        value = json.loads(row.latex)
        value["unknown_compatibility"] = {"keep": 7}
        value["parts"][0]["unknown_part"] = "preserve"
        row.latex = json.dumps(value)
        session.commit()
    url = f"/api/workflow/problems/{problem_id}/analysis"
    for revision in (None, 0, True):
        payload = {"methods": []}
        if revision is not None:
            payload["expected_revision"] = revision
        assert workflow_client.patch(url, auth=teacher_auth, json=payload).status_code == 422
    response = workflow_client.patch(url, auth=teacher_auth,
                                     json={"expected_revision": 1, "parts": [{"part_id": "part-a", "answer": "edited A"}], "methods": None})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["analysis"]["unknown_compatibility"] == {"keep": 7}
    assert body["analysis"]["parts"][0]["unknown_part"] == "preserve"
    assert body["analysis"]["parts"][1]["answer"] == "old B"
    assert body["analysis"]["methods"] == []
    assert body["analysis"]["answer"] == body["reference_answer"] == "(1) edited A\n\n(2) old B"
    conflict = workflow_client.patch(url, auth=teacher_auth, json={"expected_revision": 1, "methods": ["must not overwrite"]})
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "revision_conflict"
    assert conflict.json()["detail"]["current_revision"] == body["revision"]
    cleared = workflow_client.patch(f"/api/workflow/problems/{problem_id}/content", auth=teacher_auth,
                                    json={"expected_revision": body["revision"], "options": None, "title": None})
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["content"]["options"] == []
    assert len(cleared.json()["content"]["parts"]) == 2


def test_save_confirm_publish_withdraw_are_separate_and_notes_stay_private(workflow_client, teacher_auth, student_auth, sessions, exam):
    pid, did = exam["problem_id"], exam["document_id"]
    saved = workflow_client.patch(f"/api/workflow/problems/{pid}/analysis", auth=teacher_auth,
                                  json={"expected_revision": 1, "answer": "2"})
    assert saved.status_code == 200, saved.text
    assert saved.json()["publication_status"] == "draft"
    confirmed = workflow_client.post(f"/api/workflow/problems/{pid}/confirm-content", auth=teacher_auth,
                                      json={"expected_revision": saved.json()["revision"]})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["publication_status"] == "draft"
    assert workflow_client.get(f"/api/problems/{pid}", auth=student_auth).status_code == 404
    document = workflow_client.get(f"/api/workflow/documents/{did}", auth=teacher_auth).json()
    publish_url = f"/api/workflow/documents/{did}/publish"
    assert workflow_client.post(publish_url, auth=teacher_auth, json={"expected_revision": document["revision"]}).status_code == 422
    published = workflow_client.post(publish_url, auth=teacher_auth,
                                      json={"expected_revision": document["revision"], "confirm_final_answers": True})
    assert published.status_code == 200, published.text
    item = workflow_client.post("/api/user/wrong-problems", auth=student_auth, json={"problem_id": pid, "note": "my private note"}).json()
    withdrawn = workflow_client.post(f"/api/workflow/documents/{did}/withdraw", auth=teacher_auth,
                                      json={"expected_revision": published.json()["revision"], "reason": "correction"})
    assert withdrawn.status_code == 200, withdrawn.text
    changed = workflow_client.patch(f"/api/workflow/problems/{pid}/content", auth=teacher_auth,
                                    json={"expected_revision": withdrawn.json()["problems"]["items"][0]["revision"], "stem": "SECRET EDITING STEM"})
    assert changed.status_code == 200, changed.text
    with sessions() as session:
        global_revision = session.get(Problem, pid).revision
    updated_note = workflow_client.patch(f"/api/user/wrong-problems/{item['id']}", auth=student_auth, json={"note": "keep editing my note"})
    assert updated_note.status_code == 200, updated_note.text
    body = updated_note.json()
    assert body["note"] == "keep editing my note"
    assert body["problem"]["available"] is False
    assert body["problem"]["stem_latex"] == ""
    assert "SECRET" not in updated_note.text
    reviewed = workflow_client.post(f"/api/user/wrong-problems/{item['id']}/review", auth=student_auth)
    assert reviewed.status_code == 200 and reviewed.json()["review_count"] == 1
    with sessions() as session:
        assert session.get(Problem, pid).revision == global_revision
        assert session.get(UserWrongProblem, item["id"]).note == "keep editing my note"
    assert workflow_client.get(f"/api/problems/{pid}", auth=student_auth).status_code == 404
    assert workflow_client.post("/api/export/preview", auth=student_auth, json={"problem_ids": [pid]}).status_code == 404


@pytest.mark.parametrize("method,path,payload", [
    ("POST", "/api/problems", {"document_id": "$did", "stem_latex": "overwrite"}),
    ("PATCH", "/api/problems/$pid", {"stem_latex": "overwrite"}),
    ("PUT", "/api/problems/$pid/analysis", {"answer": "overwrite"}),
    ("PUT", "/api/problems/$pid/solutions", []),
    ("PUT", "/api/problems/$pid/tags", {"knowledge": [], "method": []}),
    ("POST", "/api/problems/$pid/analyze", {"force": True}),
    ("DELETE", "/api/problems/$pid", None),
    ("POST", "/api/problems/$pid/images", {"image_data": "$png"}),
    ("DELETE", "/api/problems/$pid/images/missing", None),
    ("POST", "/api/problems/reorder", {"items": [{"id": "$pid", "number": "999", "section": "wrong"}]}),
    ("PATCH", "/api/documents/$did", {"source_name": "overwrite.pdf"}),
    ("POST", "/api/documents/$did/analyze", None),
    ("DELETE", "/api/documents/$did", None),
    ("PATCH", "/api/workflow/problems/$pid/content", {"expected_revision": 1, "stem": "overwrite"}),
    ("PATCH", "/api/workflow/problems/$pid/analysis", {"expected_revision": 1, "answer": "overwrite"}),
    ("PUT", "/api/workflow/problems/$pid/locks", {"expected_revision": 1, "locks": {"answer": False}}),
    ("POST", "/api/workflow/problems/$pid/confirm-content", {"expected_revision": 1}),
    ("POST", "/api/workflow/problems/$pid/generate", {"expected_revision": 1}),
])
def test_published_is_read_only_and_non_admin_cannot_write(method, path, payload, workflow_client, teacher_auth, student_auth, sessions, exam, png_bytes):
    with sessions() as session:
        session.get(Document, exam["document_id"]).publication_status = "published"
        session.commit()
    substitutions = {"$did": exam["document_id"], "$pid": exam["problem_id"], "$png": "data:image/png;base64," + base64.b64encode(png_bytes).decode()}
    for key, value in substitutions.items():
        path = path.replace(key, value)
    def substitute(value):
        if isinstance(value, str):
            return substitutions.get(value, value)
        if isinstance(value, list):
            return [substitute(item) for item in value]
        if isinstance(value, dict):
            return {key: substitute(item) for key, item in value.items()}
        return value
    payload = substitute(payload)
    forbidden = workflow_client.request(method, path, json=payload, auth=student_auth)
    assert forbidden.status_code == 403, forbidden.text
    readonly = workflow_client.request(method, path, json=payload, auth=teacher_auth)
    assert readonly.status_code == 409, readonly.text
    assert readonly.json()["detail"]["code"] == "document_published"


def test_force_rejected_and_all_locked_no_fee_or_fake_task(workflow_client, teacher_auth, sessions, multipart_exam):
    pid = multipart_exam["problem_id"]
    url = f"/api/workflow/problems/{pid}/generate"
    assert workflow_client.post(url, auth=teacher_auth, json={"expected_revision": 1, "force": True}).status_code == 422
    locks = workflow_client.put(f"/api/workflow/problems/{pid}/locks", auth=teacher_auth, json={"expected_revision": 1, "locks": {
        "answer": True, "steps": True, "thinking": True, "knowledge.direct": True, "knowledge.prerequisites": True,
        "methods": True, "mistakes": True, "difficulty": True,
    }})
    assert locks.status_code == 200, locks.text
    result = workflow_client.post(url, auth=teacher_auth, json={"expected_revision": locks.json()["revision"]})
    assert result.status_code == 409, result.text
    assert result.json()["detail"]["code"] == "no_updateable_paths"
    with sessions() as session:
        assert not session.query(AiOperation).count()


def test_manual_supplement_has_new_stable_id_and_never_auto_confirms(workflow_client, teacher_auth, exam):
    result = workflow_client.post(f"/api/workflow/documents/{exam['document_id']}/problems", auth=teacher_auth,
                                  json={"expected_revision": 1, "stem": "missed question", "number": "7", "section": "一"})
    assert result.status_code == 201, result.text
    body = result.json()
    assert body["id"] != exam["problem_id"]
    assert body["source_key"] == f"manual:{body['id']}"
    assert body["number"] == "7" and body["order_index"] == 1
    assert body["publication_status"] == "draft" and not body["content_confirmed"]


def test_workbench_problem_directory_has_explicit_pagination_no_50_limit(workflow_client, teacher_auth, sessions, exam):
    with sessions() as session:
        for index in range(1, 205):
            session.add(Problem(document_id=exam["document_id"], number=str(index), order_index=index,
                                stem_latex=f"Q{index}", content_json={"stem": f"Q{index}", "parts": []}))
        session.commit()
    document = workflow_client.get(f"/api/workflow/documents/{exam['document_id']}", auth=teacher_auth)
    assert document.status_code == 200, document.text
    assert document.json()["problems"]["total"] == 205
    assert len(document.json()["problems"]["items"]) == 200
    page = workflow_client.get(f"/api/workflow/documents/{exam['document_id']}/problems?page=2&size=200", auth=teacher_auth)
    assert page.status_code == 200, page.text
    assert len(page.json()["items"]) == 5 and page.json()["total"] == 205
