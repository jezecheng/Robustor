"""Split / add-parts / soft-archive structural APIs."""

from __future__ import annotations

from app.models import Document, Problem, Solution


def _confirm(session_factory, problem_id):
    with session_factory() as session:
        problem = session.get(Problem, problem_id)
        problem.confirmed_content_revision = problem.content_revision
        session.commit()


def test_split_creates_independent_problems_resets_analysis_and_keeps_source(workflow_client, teacher_auth, sessions, multipart_exam):
    did, pid = multipart_exam["document_id"], multipart_exam["problem_id"]
    url = f"/api/workflow/documents/{did}/problems/{pid}/split"
    response = workflow_client.post(url, auth=teacher_auth, json={
        "expected_revision": 1,
        "children": [
            {"part_ids": ["part-a"], "number": "7"},
            {"part_ids": ["part-b"], "number": "8"},
        ],
    })
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["source_problem_id"] == pid
    assert len(body["new_problem_ids"]) == 2
    assert pid not in body["new_problem_ids"]

    # Source is soft-deleted but preserved (ID, answers and references retained).
    with sessions() as session:
        source = session.get(Problem, pid)
        assert source is not None
        assert source.deleted_at is not None

    # New problems inherit content but reset analysis and confirmation.
    for new_id, part_id in zip(body["new_problem_ids"], ("part-a", "part-b")):
        detail = workflow_client.get(f"/api/workflow/problems/{new_id}", auth=teacher_auth)
        assert detail.status_code == 200, detail.text
        new_body = detail.json()
        assert new_body["source_key"] == f"split:{pid}:{new_id}"
        assert [p["part_id"] for p in new_body["content"]["parts"]] == [part_id]
        assert new_body["content"]["split_source_id"] == pid
        assert new_body["analysis"] is None
        assert new_body["content_confirmed"] is False
        assert new_body["reference_answer"] is None

    # Source answers Solution row is not destroyed.
    with sessions() as session:
        assert session.query(Solution).filter(Solution.problem_id == pid, Solution.kind == "analysis").count() == 1


def test_split_rejects_reusing_one_part_in_two_children(workflow_client, teacher_auth, multipart_exam):
    did, pid = multipart_exam["document_id"], multipart_exam["problem_id"]
    url = f"/api/workflow/documents/{did}/problems/{pid}/split"
    response = workflow_client.post(url, auth=teacher_auth, json={
        "expected_revision": 1,
        "children": [
            {"part_ids": ["part-a"]},
            {"part_ids": ["part-a"]},
        ],
    })
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "part_id_collision"


def test_split_requires_at_least_two_children(workflow_client, teacher_auth, multipart_exam):
    did, pid = multipart_exam["document_id"], multipart_exam["problem_id"]
    url = f"/api/workflow/documents/{did}/problems/{pid}/split"
    response = workflow_client.post(url, auth=teacher_auth, json={
        "expected_revision": 1, "children": [{"part_ids": ["part-a"]}],
    })
    assert response.status_code == 422, response.text


def test_published_document_cannot_split(workflow_client, teacher_auth, sessions, multipart_exam):
    did, pid = multipart_exam["document_id"], multipart_exam["problem_id"]
    with sessions() as session:
        session.get(Document, did).publication_status = "published"
        session.commit()
    response = workflow_client.post(f"/api/workflow/documents/{did}/problems/{pid}/split", auth=teacher_auth, json={
        "expected_revision": 1,
        "children": [{"part_ids": ["part-a"]}, {"part_ids": ["part-b"]}],
    })
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "document_published"


def test_add_parts_assigns_ids_and_keeps_existing_parts(workflow_client, teacher_auth, multipart_exam):
    pid = multipart_exam["problem_id"]
    url = f"/api/workflow/problems/{pid}/parts"
    response = workflow_client.post(url, auth=teacher_auth, json={
        "expected_revision": 1,
        "parts": [{"number": "(3)", "stem": "third"}],
    })
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["problem_id"] == pid
    ids = [p["part_id"] for p in body["parts"]]
    assert ids[:2] == ["part-a", "part-b"]
    assert len(ids) == 3
    new_id = ids[2]
    assert new_id not in {"part-a", "part-b"}
    assert body["parts"][2]["stem"] == "third"
    assert body["parts"][2]["number"] == "(3)"
    assert body["content_revision"] == 2  # bumped, confirmation reset


def test_add_parts_rejects_caller_supplied_id(workflow_client, teacher_auth, multipart_exam):
    pid = multipart_exam["problem_id"]
    url = f"/api/workflow/problems/{pid}/parts"
    response = workflow_client.post(url, auth=teacher_auth, json={
        "expected_revision": 1, "parts": [{"part_id": "chosen", "stem": "x"}],
    })
    # part_id is not a declared field on ProblemPartAddIn -> 422 (extra forbidden).
    assert response.status_code == 422, response.text


def test_published_document_cannot_add_parts(workflow_client, teacher_auth, sessions, multipart_exam):
    did, pid = multipart_exam["document_id"], multipart_exam["problem_id"]
    with sessions() as session:
        session.get(Document, did).publication_status = "published"
        session.commit()
    response = workflow_client.post(f"/api/workflow/problems/{pid}/parts", auth=teacher_auth, json={
        "expected_revision": 1, "parts": [{"stem": "third"}],
    })
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "document_published"


def test_archive_sets_timestamp_hides_from_default_list_but_queryable(workflow_client, teacher_auth, exam):
    did = exam["document_id"]
    response = workflow_client.post(f"/api/workflow/documents/{did}/archive", auth=teacher_auth,
                                    json={"expected_revision": 1, "reason": "duplicate"})
    assert response.status_code == 201 or response.status_code == 200, response.text
    body = response.json()
    assert body["document_id"] == did
    assert body["archived_at"].endswith("Z")
    assert body["revision"] == 2

    # Hidden from default list.
    default = workflow_client.get("/api/workflow/documents", auth=teacher_auth)
    assert default.status_code == 200
    assert did not in [item["id"] for item in default.json()["items"]]

    # Visible with include_archived=true.
    included = workflow_client.get("/api/workflow/documents?include_archived=true", auth=teacher_auth)
    assert did in [item["id"] for item in included.json()["items"]]

    # Direct admin read still works and reports archived_at.
    detail = workflow_client.get(f"/api/workflow/documents/{did}", auth=teacher_auth)
    assert detail.status_code == 200, detail.text
    assert detail.json()["archived_at"] is not None


def test_archive_not_physical_delete_preserves_problems(workflow_client, teacher_auth, sessions, exam):
    did, pid = exam["document_id"], exam["problem_id"]
    workflow_client.post(f"/api/workflow/documents/{did}/archive", auth=teacher_auth, json={"expected_revision": 1})
    with sessions() as session:
        assert session.get(Document, did) is not None
        assert session.get(Problem, pid) is not None


def test_archive_is_idempotent_guarded(workflow_client, teacher_auth, exam):
    did = exam["document_id"]
    first = workflow_client.post(f"/api/workflow/documents/{did}/archive", auth=teacher_auth, json={"expected_revision": 1})
    assert first.status_code in (200, 201), first.text
    second = workflow_client.post(f"/api/workflow/documents/{did}/archive", auth=teacher_auth,
                                  json={"expected_revision": first.json()["revision"]})
    assert second.status_code == 409, second.text
    assert second.json()["detail"]["code"] == "document_already_archived"


def test_published_document_cannot_archive(workflow_client, teacher_auth, sessions, exam):
    did = exam["document_id"]
    with sessions() as session:
        session.get(Document, did).publication_status = "published"
        session.commit()
    response = workflow_client.post(f"/api/workflow/documents/{did}/archive", auth=teacher_auth, json={"expected_revision": 1})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "document_published"


def test_archive_requires_admin(workflow_client, student_auth, exam):
    did = exam["document_id"]
    assert workflow_client.post(f"/api/workflow/documents/{did}/archive", json={"expected_revision": 1}).status_code == 401
    assert workflow_client.post(f"/api/workflow/documents/{did}/archive", auth=student_auth,
                                json={"expected_revision": 1}).status_code == 403
