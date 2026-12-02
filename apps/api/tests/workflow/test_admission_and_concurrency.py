from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.models import AiOperation, AnswerVerification, Document, Job, Problem, Solution
from app.workflow.errors import WorkflowError
from app.workflow.fields import make_snapshot, merge_ai_candidate
from app.workflow.generation import dispatch_generation, prepare_generation
from app.workflow.service import apply_ai_candidate, build_ai_snapshot, patch_problem_analysis, patch_problem_content


def test_v3_admission_commits_before_using_b2_enqueue(sessions, exam, monkeypatch):
    from app.exam import analysis_queue
    from app.ingest import dispatcher

    calls = []
    def build(session, document_id, problem_ids, source_name, *, operation_id, snapshots):
        assert problem_ids == [exam["problem_id"]]
        assert snapshots[problem_ids[0]]["content_revision"] == 1
        assert session.get(AiOperation, operation_id)
        parent = Job(document_id=document_id, operation_id=operation_id, job_kind="analyze", status="queued")
        session.add(parent)
        session.flush()
        session.add(Job(document_id=document_id, problem_id=problem_ids[0], parent_job_id=parent.id,
                        operation_id=operation_id, job_kind="analyze_problem", status="queued"))
        session.flush()
        return parent.id
    def enqueue(job_id, *, session_factory=None):
        with (session_factory or sessions)() as fresh:
            row = fresh.get(Job, job_id)
            assert row is not None  # Not merely a pending row in the API Session.
            assert row.job_kind == "analyze"
            assert fresh.query(Job).filter(Job.parent_job_id == row.id, Job.problem_id == exam["problem_id"]).count() == 1
        calls.append(job_id)
    monkeypatch.setattr(analysis_queue, "create_generation_jobs", build)
    monkeypatch.setattr(dispatcher, "dispatch", enqueue)
    with sessions() as session:
        problem = session.get(Problem, exam["problem_id"])
        problem.confirmed_content_revision = problem.content_revision
        session.commit()
        plan = prepare_generation(session, exam["document_id"], update_paths=["answer"])
        result = dispatch_generation(session, plan, actor_id="admin")
    assert result.operation_id and result.job_id
    assert len(calls) == 1


def test_missing_v3_builder_never_falls_back_to_unsafe_queue(sessions, exam, monkeypatch):
    from app.exam import analysis_queue

    called = []
    def old_builder(session, document_id, problem_ids, source_name):
        called.append("must not call")
    monkeypatch.setattr(analysis_queue, "create_analysis_jobs", old_builder)
    monkeypatch.setattr(analysis_queue, "create_generation_jobs", None)
    with sessions() as session:
        problem = session.get(Problem, exam["problem_id"])
        problem.confirmed_content_revision = problem.content_revision
        session.commit()
        plan = prepare_generation(session, exam["document_id"])
        with pytest.raises(WorkflowError) as exc:
            dispatch_generation(session, plan, actor_id="admin")
        assert exc.value.code == "generation_worker_unavailable"
        assert not called
        assert not session.query(Job).count()


def test_only_root_scope_snapshot_includes_unchanged_child_dependencies():
    content = {"stem": "shared", "parts": [{"part_id": "a", "number": "1", "stem": "first"}]}
    meta = {"parts/a/steps": {"version": 4, "source": "manual"}}
    snapshot = make_snapshot(problem_id="p", document_id="d", content_revision=1,
                             field_meta=meta, update_paths=["steps"])
    result = merge_ai_candidate({"steps": ["old overview"], "parts": [{"part_id": "a", "steps": ["old child"]}]},
                                 {"steps": ["new overview"]}, content=content, snapshot=snapshot, field_meta=meta,
                                 content_revision=1, publication_status="draft", problem_id="p", document_id="d", update_paths=["steps"])
    assert result.applied == ("steps",)
    assert not result.conflicts


def test_pending_solution_edits_are_rejected_not_discarded(sessions, multipart_exam):
    with sessions() as session:
        snapshot = build_ai_snapshot(session, multipart_exam["problem_id"], ["methods"])
        session.commit()
        row = session.scalar(select(Solution).where(Solution.problem_id == multipart_exam["problem_id"], Solution.kind == "analysis"))
        row.latex = json.dumps({"answer": "pending human editing"})
        with pytest.raises(WorkflowError) as exc:
            apply_ai_candidate(session, multipart_exam["problem_id"], {"methods": ["AI"]}, snapshot, ["methods"])
        assert exc.value.code == "pending_workflow_changes"
        assert row.latex == '{"answer": "pending human editing"}'
        session.rollback()


def test_late_candidate_rechecks_latest_publication(sessions, exam):
    with sessions() as session:
        snapshot = build_ai_snapshot(session, exam["problem_id"], ["answer"])
        session.commit()
    with sessions() as session:
        session.get(Document, exam["document_id"]).publication_status = "published"
        session.commit()
    with sessions() as session:
        result = apply_ai_candidate(session, exam["problem_id"], {"answer": "late AI"}, snapshot, ["answer"])
        assert not result.applied
        assert [issue.code for issue in result.conflicts] == ["document_published"]
        assert not session.query(Solution).count()


def test_content_and_answer_edits_expire_verification(sessions, exam):
    with sessions() as session:
        problem = patch_problem_analysis(session, exam["problem_id"], {"answer": "2"}, expected_revision=1, actor_id="admin")
        opinion = AnswerVerification(problem_id=problem.id, document_id=problem.document_id, status="passed",
                                     content_revision=problem.content_revision, answer_revision=problem.revision)
        session.add(opinion)
        session.commit()
        opinion_id, revision = opinion.id, problem.revision
        patch_problem_content(session, problem.id, {"stem": "new content"}, expected_revision=revision, actor_id="admin")
        session.commit()
    with sessions() as session:
        assert session.get(AnswerVerification, opinion_id).is_stale


def test_active_child_repeat_admission_skips_not_duplicate(sessions, exam):
    with sessions() as session:
        problem = session.get(Problem, exam["problem_id"])
        problem.confirmed_content_revision = problem.content_revision
        session.add(Job(document_id=problem.document_id, problem_id=problem.id, job_kind="analyze_problem", status="queued"))
        session.commit()
        plan = prepare_generation(session, exam["document_id"])
        assert plan.problem_ids == []
        assert [item["code"] for item in plan.skipped] == ["active_write_task"]
