from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from app.exam import analysis_queue
from app.models import AiOperation, Document, Job, Problem


def _data(factory):
    with factory() as session:
        session.add(Document(id="document", publication_status="draft", source_name="test.pdf"))
        session.add(Problem(id="problem", document_id="document", status="draft", content_revision=1, confirmed_content_revision=1))
        session.add(AiOperation(id="operation", kind="generate", created_by="teacher"))
        session.commit()
    return {"problem": {"content_revision": 1, "field_versions": {"answer": 0}, "update_paths": ["answer"]}}


def test_generation_jobs_are_snapshot_admission_only_and_do_not_commit(task_db):
    factory, root = task_db
    snapshots = _data(factory)
    with factory() as session:
        parent_id = analysis_queue.create_generation_jobs(session, "document", ["problem"], "test.pdf", operation_id="operation", snapshots=snapshots)
        assert parent_id
        assert session.query(Job).count() == 2
        session.rollback()
    with factory() as session:
        assert session.query(Job).count() == 0


def test_same_operation_generation_reused_and_snapshot_not_mutated(task_db):
    factory, root = task_db
    snapshots = _data(factory)
    with factory() as session:
        first = analysis_queue.create_generation_jobs(session, "document", ["problem"], "test.pdf", operation_id="operation", snapshots=snapshots)
        second = analysis_queue.create_generation_jobs(session, "document", ["problem"], "test.pdf", operation_id="operation", snapshots=snapshots)
        assert first == second
        snapshots["problem"]["content_revision"] = 2
        child = session.query(Job).filter(Job.parent_job_id == first).one()
        assert child.problem_id == "problem"
        assert child.operation_id == "operation"
        assert json.loads(child.detail_json)["snapshot"]["content_revision"] == 1
        assert session.query(Job).count() == 2
        session.commit()


def test_concurrent_different_generation_operations_deduplicate_atomically(task_db):
    factory, root = task_db
    snapshots = _data(factory)
    with factory() as session:
        session.add(AiOperation(id="other-operation", kind="generate", created_by="teacher"))
        session.commit()
    barrier = threading.Barrier(2)

    def admit(operation_id):
        barrier.wait()
        with factory() as session:
            try:
                result = analysis_queue.create_generation_jobs(session, "document", ["problem"], "test.pdf", operation_id=operation_id, snapshots=snapshots)
                session.commit()
                return result
            except HTTPException as error:
                session.rollback()
                return error.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(admit, ["operation", "other-operation"]))
    assert results.count(409) == 1
    with factory() as session:
        assert session.query(Job).count() == 2


def test_legacy_unversioned_generation_is_blocked_without_calling_model(task_db, monkeypatch):
    factory, root = task_db
    _data(factory)
    with factory() as session:
        with pytest.raises(HTTPException) as error:
            analysis_queue.create_analysis_jobs(session, "document", ["problem"], "test.pdf")
        assert error.value.status_code == 409
        assert session.query(Job).count() == 0


def test_generation_execution_is_explicitly_pending_real_b1_b3_hooks(task_db, monkeypatch):
    factory, root = task_db
    snapshots = _data(factory)
    monkeypatch.setattr(analysis_queue, "SessionLocal", factory)
    with factory() as session:
        parent_id = analysis_queue.create_generation_jobs(session, "document", ["problem"], "test.pdf", operation_id="operation", snapshots=snapshots)
        session.commit()
        child_id = session.query(Job).filter(Job.parent_job_id == parent_id).one().id
    analysis_queue._run_analyze_problem(child_id)
    with factory() as session:
        child = session.get(Job, child_id)
        assert child.status == "queued"
        assert "未调用模型" in child.error
