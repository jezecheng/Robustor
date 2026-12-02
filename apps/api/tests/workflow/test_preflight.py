from app.models import Problem
from app.workflow.generation import preflight_ai_attempt, prepare_generation
from app.workflow.service import patch_problem_analysis, set_problem_locks


def test_every_child_answer_locked_is_not_billable_root_summary(sessions, multipart_exam):
    with sessions() as session:
        problem = set_problem_locks(session, multipart_exam["problem_id"], {
            "parts/part-a/answer": True, "parts/part-b/answer": True,
        }, expected_revision=1, actor_id="admin")
        session.commit()
        plan = prepare_generation(session, problem.document_id, update_paths=["answer"])
        assert not plan.problem_ids
        assert plan.skipped[0]["code"] == "no_updateable_paths"


def test_preflight_locks_added_after_queue_skip_before_http(sessions, multipart_exam):
    with sessions() as session:
        problem = session.get(Problem, multipart_exam["problem_id"])
        plan = prepare_generation(session, problem.document_id, update_paths=["answer"])
        snapshot = plan.snapshots[problem.id]
        paths = plan.update_paths[problem.id]
        session.commit()
        set_problem_locks(session, problem.id, {"answer": True}, expected_revision=problem.revision, actor_id="admin")
        session.commit()
    with sessions() as session:
        attempt = preflight_ai_attempt(session, multipart_exam["problem_id"], snapshot, paths)
        assert not attempt.should_call
        assert {issue.code for issue in attempt.skipped} == {"field_locked"}
        assert attempt.snapshot.field_versions == snapshot.field_versions


def test_preflight_manual_edit_preserves_old_queue_versions_no_paid_request(sessions, exam):
    with sessions() as session:
        problem = session.get(Problem, exam["problem_id"])
        problem.confirmed_content_revision = problem.content_revision
        session.commit()
        plan = prepare_generation(session, problem.document_id, update_paths=["answer"])
        snapshot = plan.snapshots[problem.id]
        session.commit()
        patch_problem_analysis(session, problem.id, {"answer": "new manual"}, expected_revision=problem.revision, actor_id="admin")
        session.commit()
    with sessions() as session:
        attempt = preflight_ai_attempt(session, exam["problem_id"], snapshot, plan.update_paths[exam["problem_id"]])
        assert not attempt.should_call
        assert [issue.code for issue in attempt.conflicts] == ["field_version_conflict"]
        assert attempt.snapshot == snapshot
