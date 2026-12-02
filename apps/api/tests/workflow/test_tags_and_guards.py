from __future__ import annotations

import json

from app.models import Document, Page, Problem, ProblemTag, Region, Solution, Tag
from app.textutil import normalize_name


def test_vocabulary_merge_cannot_covertly_change_published_content(workflow_client, teacher_auth, sessions, exam):
    with sessions() as session:
        source = Tag(name="source literal", normalized_name=normalize_name("source literal"), type="knowledge", status="approved")
        target = Tag(name="target literal", normalized_name=normalize_name("target literal"), type="knowledge", status="approved")
        session.add_all([source, target])
        session.flush()
        session.add(ProblemTag(problem_id=exam["problem_id"], tag_id=source.id))
        session.add(Solution(problem_id=exam["problem_id"], kind="analysis",
                             latex=json.dumps({"answer": "2", "knowledge": {"direct": [source.name]}})))
        session.get(Document, exam["document_id"]).publication_status = "published"
        session.commit()
        source_id, target_id = source.id, target.id
    result = workflow_client.post("/api/tags/merge", auth=teacher_auth, json={"from_id": source_id, "to_id": target_id})
    assert result.status_code == 409, result.text
    with sessions() as session:
        assert session.get(Tag, source_id).name == "source literal"
        assert session.get(ProblemTag, (exam["problem_id"], source_id))
        assert "source literal" in session.query(Solution).filter(Solution.kind == "analysis").one().latex


def test_draft_vocabulary_merge_updates_canonical_json_and_derived_links(workflow_client, teacher_auth, sessions, exam):
    with sessions() as session:
        source = Tag(name="old literal", normalized_name=normalize_name("old literal"), type="knowledge", status="approved")
        target = Tag(name="new literal", normalized_name=normalize_name("new literal"), type="knowledge", status="approved")
        session.add_all([source, target])
        session.flush()
        session.add(ProblemTag(problem_id=exam["problem_id"], tag_id=source.id))
        session.add(Solution(problem_id=exam["problem_id"], kind="analysis",
                             latex=json.dumps({"answer": "2", "knowledge": {"direct": [source.name], "prerequisites": ["keep prerequisite"]}})))
        session.commit()
        source_id, target_id = source.id, target.id
    result = workflow_client.post("/api/tags/merge", auth=teacher_auth, json={"from_id": source_id, "to_id": target_id})
    assert result.status_code == 200, result.text
    with sessions() as session:
        payload = json.loads(session.query(Solution).filter(Solution.kind == "analysis").one().latex)
        assert payload["knowledge"]["direct"] == ["new literal"]
        assert payload["knowledge"]["prerequisites"] == ["keep prerequisite"]
        assert session.get(ProblemTag, (exam["problem_id"], target_id))
        assert not session.get(Tag, source_id)


def test_region_and_merge_reorder_published_guards(workflow_client, teacher_auth, student_auth, sessions, assets_exam):
    with sessions() as session:
        session.get(Document, assets_exam["document_id"]).publication_status = "published"
        second = Problem(document_id=assets_exam["document_id"], stem_latex="second", content_json={"stem": "second", "parts": []})
        session.add(second)
        a = Region(document_id=assets_exam["document_id"], page_id=assets_exam["page_id"], problem_id=assets_exam["problem_id"], bbox=[0.1, 0.1, 0.2, 0.2])
        b = Region(document_id=assets_exam["document_id"], page_id=assets_exam["page_id"], problem_id=assets_exam["problem_id"], bbox=[0.2, 0.2, 0.2, 0.2])
        session.add_all([a, b])
        session.commit()
        region_a, region_b, second_id = a.id, b.id, second.id
    requests = [
        ("PATCH", f"/api/regions/{region_a}", {"bbox": [0, 0, 1, 1]}),
        ("DELETE", f"/api/regions/{region_a}", None),
        ("POST", "/api/regions/merge", {"region_ids": [region_a, region_b]}),
        ("POST", "/api/problems/merge", {"source_id": second_id, "target_id": assets_exam["problem_id"]}),
        ("POST", "/api/workflow/problems/merge?expected_revision=1", {"source_id": second_id, "target_id": assets_exam["problem_id"]}),
    ]
    for method, url, body in requests:
        response = workflow_client.request(method, url, json=body, auth=teacher_auth)
        assert response.status_code == 409, response.text
        assert workflow_client.request(method, url, json=body, auth=student_auth).status_code == 403
