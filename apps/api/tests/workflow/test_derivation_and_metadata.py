import json

import pytest
from sqlalchemy import select

from app.models import AuditEvent, Document, Job, Problem, Solution
from app.workflow.errors import WorkflowError
from app.workflow.generation import prepare_generation
from app.workflow.guards import active_write_jobs
from app.workflow.service import apply_ai_candidate, build_ai_snapshot, patch_problem_content, sync_derived


def test_content_number_edit_refreshes_derived_reference_without_rematching_ids(sessions, multipart_exam):
    with sessions() as session:
        problem = sync_derived(session, multipart_exam["problem_id"])
        session.commit()
        problem = patch_problem_content(session, problem.id, {"parts": [{"part_id": "part-a", "number": "99"}]},
                                          expected_revision=problem.revision, actor_id="admin")
        session.commit()
        reference = session.scalar(select(Solution).where(Solution.problem_id == problem.id, Solution.kind == "reference"))
        assert reference.latex == "99 A\n\n(2) old B"
        assert problem.content_json["parts"][0]["part_id"] == "part-a"
        assert problem.confirmed_content_revision is None


def test_invalid_current_field_version_is_not_assumed_unedited_or_billable(sessions, exam):
    with sessions() as session:
        problem = session.get(Problem, exam["problem_id"])
        problem.confirmed_content_revision = problem.content_revision
        problem.field_meta_json = {"answer": {"version": "corrupt", "locked": False}}
        session.commit()
        with pytest.raises(WorkflowError) as exc:
            prepare_generation(session, problem.document_id, update_paths=["answer"])
        assert exc.value.code == "invalid_field_metadata"
        assert not session.query(Job).count()


def test_source_and_bound_job_with_null_document_id_still_block_publish(sessions, exam):
    with sessions() as session:
        source = Job(document_id=None, job_kind="ingest", status="running")
        bound = Job(document_id=None, problem_id=exam["problem_id"], job_kind="analyze_problem", status="queued")
        session.add_all([source, bound])
        session.flush()
        session.get(Document, exam["document_id"]).source_ingest_job_id = source.id
        session.commit()
        assert {job.id for job in active_write_jobs(session, exam["document_id"])} == {source.id, bound.id}


def test_applied_fields_and_audit_link_to_actual_operation_call(sessions, exam):
    with sessions() as session:
        snapshot = build_ai_snapshot(session, exam["problem_id"], ["answer"])
        session.commit()
        result = apply_ai_candidate(session, exam["problem_id"], {"answer": "2"}, snapshot, ["answer"],
                                    operation_id="operation", call_id="call", job_id="job")
        session.commit()
        assert result.applied == ("answer",)
        meta = session.get(Problem, exam["problem_id"]).field_meta_json["answer"]
        assert meta["source_operation_id"] == "operation" and meta["source_call_id"] == "call"
        audit = session.scalar(select(AuditEvent).where(AuditEvent.action == "problem.candidate.apply"))
        assert audit.operation_id == "operation" and audit.job_id == "job"
        assert audit.detail_json["call_id"] == "call"
