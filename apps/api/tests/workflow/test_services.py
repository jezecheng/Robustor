from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.models import AuditEvent, Document, Job, Problem, ProblemTag, Review, Solution, Tag, UserWrongProblem
from app.workflow.errors import WorkflowError
from app.workflow.fields import default_update_paths
from app.workflow.generation import prepare_generation
from app.workflow.lifecycle import confirm_problem_content, publish_document, withdraw_document
from app.workflow.service import (
    apply_ai_candidate, build_ai_snapshot, patch_problem_analysis, patch_problem_content, read_analysis, set_problem_locks, sync_derived,
)
from app.workflow.structure import merge_problems, reorder_problems, soft_delete_problem


def test_save_confirmation_ai_success_do_not_publish(sessions, exam):
    with sessions() as session:
        problem = session.get(Problem, exam["problem_id"])
        patch_problem_analysis(session, problem.id, {"answer": "2"}, expected_revision=problem.revision, actor_id="admin")
        confirm_problem_content(session, problem.id, expected_revision=problem.revision, actor_id="admin")
        snapshot = build_ai_snapshot(session, problem.id, ["steps"])
        session.commit()
    with sessions() as session:
        result = apply_ai_candidate(session, exam["problem_id"], {"steps": ["fake AI"]}, snapshot, ["steps"])
        assert result.applied == ("steps",)
        session.commit()
        problem = session.get(Problem, exam["problem_id"])
        document = session.get(Document, exam["document_id"])
        assert document.publication_status == "draft"
        assert problem.status == "pending"
        assert problem.confirmed_content_revision == problem.content_revision


def test_publish_withdraw_preserves_identity_locks_answers_notes(sessions, exam):
    with sessions() as session:
        problem = session.get(Problem, exam["problem_id"])
        patch_problem_analysis(session, problem.id, {"answer": "2"}, expected_revision=problem.revision, actor_id="admin")
        confirm_problem_content(session, problem.id, expected_revision=problem.revision, actor_id="admin")
        set_problem_locks(session, problem.id, {"answer": True}, expected_revision=problem.revision, actor_id="admin")
        item = UserWrongProblem(user_id="student", problem_id=problem.id, note="keep my note")
        session.add(item)
        session.flush()
        document = session.get(Document, exam["document_id"])
        published = publish_document(session, document.id, expected_revision=document.revision, actor_id="admin", answers_confirmed=True)
        assert published.publication_status == "published"
        assert problem.status == "confirmed"
        session.commit()
        withdrawn = withdraw_document(session, document.id, expected_revision=document.revision, actor_id="admin")
        session.commit()
        assert withdrawn.publication_status == "draft"
        assert problem.id == exam["problem_id"] and problem.source_key == "source:immutable"
        assert read_analysis(session, problem)["answer"] == "2"
        assert problem.field_meta_json["answer"]["locked"]
        assert session.get(UserWrongProblem, item.id).note == "keep my note"
        assert session.scalar(select(AuditEvent).where(AuditEvent.action == "document.publish"))
        assert session.scalar(select(AuditEvent).where(AuditEvent.action == "document.withdraw"))


def test_version_conflict_is_machine_readable_and_does_not_commit(sessions, exam):
    with sessions() as session:
        problem = session.get(Problem, exam["problem_id"])
        patch_problem_content(session, problem.id, {"stem": "updated"}, expected_revision=problem.revision, actor_id="admin")
        session.commit()
        revision = problem.revision
        with pytest.raises(WorkflowError) as exc:
            patch_problem_content(session, problem.id, {"stem": "must not win"}, expected_revision=1, actor_id="admin")
        assert exc.value.status_code == 409
        assert exc.value.detail["code"] == "revision_conflict"
        assert exc.value.detail["current_revision"] == revision
        session.rollback()
    with sessions() as session:
        assert session.get(Problem, exam["problem_id"]).stem_latex == "updated"


def test_stale_worker_identity_map_cannot_overwrite_later_unlocked_manual_edit(sessions, exam):
    with sessions() as session:
        snapshot = build_ai_snapshot(session, exam["problem_id"], ["answer", "steps"])
        session.commit()
    with sessions() as stale_worker:
        stale_worker.get(Problem, exam["problem_id"])
        stale_worker.get(Document, exam["document_id"])
        with sessions() as teacher:
            patch_problem_analysis(teacher, exam["problem_id"], {"answer": "human latest"}, expected_revision=1, actor_id="admin")
            teacher.commit()
        result = apply_ai_candidate(stale_worker, exam["problem_id"], {"answer": "AI stale", "steps": ["AI allowed"]},
                                    snapshot, ["answer", "steps"])
        assert result.applied == ("steps",)
        assert [issue.code for issue in result.conflicts] == ["field_version_conflict"]
        stale_worker.commit()
    with sessions() as session:
        problem = session.get(Problem, exam["problem_id"])
        assert read_analysis(session, problem)["answer"] == "human latest"
        assert read_analysis(session, problem)["steps"] == ["AI allowed"]


def test_content_change_invalidates_confirmation_and_late_ai(sessions, exam):
    with sessions() as session:
        problem = session.get(Problem, exam["problem_id"])
        confirm_problem_content(session, problem.id, expected_revision=1, actor_id="admin")
        snapshot = build_ai_snapshot(session, problem.id, ["answer"])
        session.commit()
        patch_problem_content(session, problem.id, {"options": ["A. new"]}, expected_revision=problem.revision, actor_id="admin")
        session.commit()
    with sessions() as session:
        result = apply_ai_candidate(session, exam["problem_id"], {"answer": "stale"}, snapshot, ["answer"])
        assert not result.applied
        assert [issue.code for issue in result.conflicts] == ["content_revision_conflict"]
        assert session.get(Problem, exam["problem_id"]).confirmed_content_revision is None
        assert not session.query(Solution).filter(Solution.kind == "analysis").count()


def test_all_root_modules_locked_skips_whole_multipart_before_fee(sessions, multipart_exam):
    with sessions() as session:
        problem = session.get(Problem, multipart_exam["problem_id"])
        locks = {path: True for path in default_update_paths({"parts": []})}
        set_problem_locks(session, problem.id, locks, expected_revision=problem.revision, actor_id="admin")
        session.commit()
        plan = prepare_generation(session, problem.document_id)
        assert plan.problem_ids == []
        assert [row["code"] for row in plan.skipped] == ["no_updateable_paths"]


def test_multipart_part_lock_preserves_reference_summary_and_problem_tags(sessions, multipart_exam):
    with sessions() as session:
        problem = sync_derived(session, multipart_exam["problem_id"])
        snapshot = build_ai_snapshot(session, problem.id, ["answer", "knowledge.direct", "parts/part-a/answer",
                                                          "parts/part-b/answer", "parts/part-a/knowledge.direct", "parts/part-b/knowledge.direct"])
        session.commit()
        set_problem_locks(session, problem.id, {"parts/part-a/answer": True, "parts/part-a/knowledge.direct": True},
                          expected_revision=problem.revision, actor_id="admin")
        session.commit()
    with sessions() as session:
        result = apply_ai_candidate(session, multipart_exam["problem_id"], {
            "answer": "(1) BAD A\n\n(2) new B", "knowledge": {"direct": ["BAD A tag", "new B tag"]}, "parts": [
                {"part_id": "part-a", "answer": "BAD A", "knowledge": {"direct": ["BAD A tag"]}},
                {"part_id": "part-b", "answer": "new B", "knowledge": {"direct": ["new B tag"]}},
            ]}, snapshot, snapshot.update_paths)
        session.commit()
        problem = session.get(Problem, multipart_exam["problem_id"])
        analysis = read_analysis(session, problem)
        reference = session.scalar(select(Solution).where(Solution.problem_id == problem.id, Solution.kind == "reference"))
        assert analysis["answer"] == reference.latex == "(1) A\n\n(2) new B"
        rows = session.execute(select(ProblemTag, Tag).join(Tag, Tag.id == ProblemTag.tag_id)).all()
        assert {tag.name for _, tag in rows} == {"manual A tag", "new B tag"}
        assert next(link.source for link, tag in rows if tag.name == "manual A tag") == "manual"
        assert "parts/part-b/answer" in result.applied
        assert "parts/part-a/answer" not in result.applied


def test_manual_locked_edit_needs_explicit_path_and_keeps_lock(sessions, exam):
    with sessions() as session:
        problem = set_problem_locks(session, exam["problem_id"], {"answer": True}, expected_revision=1, actor_id="admin")
        session.commit()
        revision = problem.revision
        with pytest.raises(WorkflowError) as exc:
            patch_problem_analysis(session, problem.id, {"answer": "human"}, expected_revision=revision, actor_id="admin")
        assert exc.value.code == "locked_field_confirmation_required"
        session.rollback()
        problem = patch_problem_analysis(session, problem.id, {"answer": "human"}, expected_revision=revision, actor_id="admin",
                                           confirmed_locked_paths=["answer"])
        session.commit()
        assert problem.field_meta_json["answer"]["locked"]
        assert read_analysis(session, problem)["answer"] == "human"


def test_publish_blocks_active_and_unconfirmed_or_incomplete(sessions, exam):
    with sessions() as session:
        document = session.get(Document, exam["document_id"])
        with pytest.raises(WorkflowError) as exc:
            publish_document(session, document.id, expected_revision=document.revision, actor_id="admin", answers_confirmed=True)
        assert {row["code"] for row in exc.value.detail["publish_blockers"]} == {"content_not_confirmed", "answers_incomplete"}
        session.rollback()
        problem = session.get(Problem, exam["problem_id"])
        patch_problem_analysis(session, problem.id, {"answer": "2"}, expected_revision=problem.revision, actor_id="admin")
        confirm_problem_content(session, problem.id, expected_revision=problem.revision, actor_id="admin")
        session.add(Job(document_id=document.id, problem_id=problem.id, job_kind="analyze_problem", status="cancel_requested"))
        session.commit()
        with pytest.raises(WorkflowError) as exc:
            publish_document(session, document.id, expected_revision=document.revision, actor_id="admin", answers_confirmed=True)
        assert "active_write_tasks" in {row["code"] for row in exc.value.detail["publish_blockers"]}


def test_reorder_changes_only_order_index(sessions, exam):
    with sessions() as session:
        first = session.get(Problem, exam["problem_id"])
        first.confirmed_content_revision = first.content_revision
        second = Problem(document_id=first.document_id, number="7", section="一", order_index=1,
                         stem_latex="second", content_json={"stem": "second", "parts": []})
        session.add(second)
        session.commit()
        document = session.get(Document, first.document_id)
        rows = reorder_problems(session, document.id, [second.id, first.id], expected_revision=document.revision, actor_id="admin")
        session.commit()
        assert [row.id for row in rows] == [second.id, first.id]
        assert first.number == second.number == "7"
        assert first.confirmed_content_revision == first.content_revision


def test_delete_and_merge_keep_user_items_review_and_source_solutions(sessions, exam):
    with sessions() as session:
        source = session.get(Problem, exam["problem_id"])
        target = Problem(document_id=source.document_id, number="8", stem_latex="target", content_json={"stem": "target", "parts": []}, source_key="keep-target")
        session.add(target)
        session.flush()
        item = UserWrongProblem(user_id="student", problem_id=source.id, note="source note")
        review = Review(problem_id=source.id)
        solution = Solution(problem_id=source.id, kind="analysis", latex=json.dumps({"answer": "keep source answer"}))
        session.add_all([item, review, solution])
        session.commit()
        document = session.get(Document, source.document_id)
        merged = merge_problems(session, source.id, target.id, expected_revision=document.revision, actor_id="admin")
        session.commit()
        assert merged.id == target.id and merged.source_key == "keep-target"
        assert source.deleted_at and source.merged_into_id == target.id
        assert session.get(UserWrongProblem, item.id).note == "source note"
        assert session.get(Review, review.id)
        assert session.get(Solution, solution.id).latex == '{"answer": "keep source answer"}'
        deleted = soft_delete_problem(session, target.id, expected_revision=target.revision, actor_id="admin")
        session.commit()
        assert deleted.id == target.id and deleted.deleted_at
        assert session.get(UserWrongProblem, item.id).problem_id == source.id


def test_services_flush_but_caller_rollback_discards_changes(sessions, exam):
    with sessions() as session:
        patch_problem_analysis(session, exam["problem_id"], {"answer": "not committed"}, expected_revision=1, actor_id="admin")
        session.rollback()
    with sessions() as session:
        assert not session.query(Solution).count()
        assert not session.query(AuditEvent).count()
        assert session.get(Problem, exam["problem_id"]).revision == 1
