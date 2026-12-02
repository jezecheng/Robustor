import json

import pytest

from app.models import AiOperation, Document, Job, Problem, Solution
from app.workflow.errors import WorkflowError
from app.workflow.generation import dispatch_generation, prepare_generation
from app.workflow.service import build_ai_snapshot, patch_problem_analysis, read_analysis


def test_actual_b2_builder_persists_original_b1_snapshot_and_receipt_idempotency(sessions, exam, monkeypatch):
    from app.ingest import dispatcher

    dispatched = []
    def dispatch(parent_id, *, session_factory=None):
        with (session_factory or sessions)() as fresh:
            parent = fresh.get(Job, parent_id)
            assert parent is not None and parent.job_kind == "analyze"
            child = fresh.query(Job).filter(Job.parent_job_id == parent_id).one()
            snapshot = json.loads(child.detail_json)["snapshot"]
            assert snapshot["problem_id"] == exam["problem_id"]
            assert snapshot["input_basis"]["stem_latex"] == "1+1=?"
            assert snapshot["input_basis"]["prompt_version"] == "subject-exam-v8"
            assert "api_key" not in snapshot["input_basis"]
        dispatched.append(parent_id)
        return True
    monkeypatch.setattr(dispatcher, "dispatch", dispatch)
    with sessions() as session:
        problem = session.get(Problem, exam["problem_id"])
        problem.confirmed_content_revision = problem.content_revision
        session.commit()
        first_plan = prepare_generation(session, exam["document_id"], update_paths=["answer"])
        first = dispatch_generation(session, first_plan, actor_id="admin", client_idempotency_key="same-action")
        second_plan = prepare_generation(session, exam["document_id"], update_paths=["answer"])
        assert not second_plan.problem_ids  # Active child, but the request scope is retained for replay.
        second = dispatch_generation(session, second_plan, actor_id="admin", client_idempotency_key="same-action")
        assert first.operation_id == second.operation_id and first.job_id == second.job_id
        assert session.query(AiOperation).count() == 1
        assert session.query(Job).count() == 2
        assert session.get(Document, exam["document_id"]).publication_status == "draft"
        different_plan = prepare_generation(session, exam["document_id"], update_paths=["steps"])
        with pytest.raises(WorkflowError) as exc:
            dispatch_generation(session, different_plan, actor_id="admin", client_idempotency_key="same-action")
        assert exc.value.code == "idempotency_conflict"
    assert dispatched == [first.job_id, first.job_id]


def test_snapshot_input_facts_cannot_be_replaced_with_stale_meta_or_credentials(sessions, exam):
    with sessions() as session:
        snapshot = build_ai_snapshot(session, exam["problem_id"], ["answer"], input_basis={
            "stem_latex": "STALE", "api_key": "must-not-store", "Authorization": "must-not-store",
            "headers": {"X-Api-Key": "must-not-store", "apiKey": "must-not-store", "token": "must-not-store"},
            "extra": {"password": "must-not-store", "image_data": "data:image/png;base64,secret", "safe": 1},
        })
        assert snapshot.input_basis["stem_latex"] == "1+1=?"
        assert snapshot.input_basis["extra"] == {"safe": 1}
        assert "must-not-store" not in json.dumps(snapshot.as_dict())


def test_legacy_ai_solution_adapter_keeps_knowledge_tags_on_field_patch(sessions, exam):
    with sessions() as session:
        problem = session.get(Problem, exam["problem_id"])
        session.add(Solution(problem_id=problem.id, kind="ai", latex=json.dumps({
            "answer": "2", "knowledge_points": ["legacy knowledge"], "thinking_path": "legacy thought", "custom": 9,
        })))
        session.commit()
        patch_problem_analysis(session, problem.id, {"answer": "edited"}, expected_revision=problem.revision, actor_id="admin")
        session.commit()
        payload = read_analysis(session, problem)
        assert payload["knowledge"]["direct"] == ["legacy knowledge"]
        assert payload["thinking"] == "legacy thought"
        assert payload["custom"] == 9 and payload["knowledge_points"] == ["legacy knowledge"]
