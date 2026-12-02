from __future__ import annotations

import threading

from app.ingest import worker
from app.ingest.payload import save_payload_reference, save_source
from app.ingest.pool import WorkerPool
from app.models import AiUsageLog, Document, Job, utcnow


def _job(factory, pdf_bytes):
    original = save_source("document", "test.pdf", pdf_bytes)
    with factory() as session:
        session.add(Document(id="document", source_name="test.pdf", original_file_path=original, source_ingest_job_id="job", publication_status="draft"))
        session.add(Job(id="job", document_id="document", job_kind="ingest", status="queued"))
        session.commit()
    save_payload_reference("job", original_file_path=original, source_name="test.pdf", subject="math", extra={"document_id": "document", "source_job_id": "job"})
    return original


def test_cancel_requested_waits_for_inflight_call_to_finish(task_db, pdf_bytes, monkeypatch):
    from app import db
    from app.ingest import queue

    factory, root = task_db
    original = _job(factory, pdf_bytes)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(db, "SessionLocal", factory)
    entered, release = threading.Event(), threading.Event()

    def fake_stages(**kwargs):
        entered.set()
        assert release.wait(3)
        return {"stages": {}}

    monkeypatch.setattr(worker, "run_stages", fake_stages)
    thread = threading.Thread(target=worker._run_job, args=("job",))
    thread.start()
    try:
        assert entered.wait(1)
        assert queue.cancel_job("job")
        with factory() as session:
            assert session.get(Job, "job").status == "cancel_requested"
        assert thread.is_alive()  # Still no claim that the external call stopped.
    finally:
        release.set()
        thread.join(2)
    assert not thread.is_alive()
    with factory() as session:
        assert session.get(Job, "job").status == "cancelled"
        assert session.get(Document, "document").publication_status == "draft"
    assert (root / original).read_bytes() == pdf_bytes


def test_shutdown_interruption_is_bounded_and_keeps_source(task_db, pdf_bytes, monkeypatch):
    factory, root = task_db
    original = _job(factory, pdf_bytes)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    entered, release = threading.Event(), threading.Event()

    def fake_stages(**kwargs):
        entered.set()
        assert release.wait(3)
        return {"stages": {}}

    monkeypatch.setattr(worker, "run_stages", fake_stages)
    pool = WorkerPool("test-ingest", 1, lambda job_id, stop: worker._run_job(job_id, stop_event=stop))
    pool.enqueue("job")
    try:
        assert entered.wait(1)
        assert not pool.shutdown(timeout=0.01)
        with factory() as session:
            assert session.get(Job, "job").status == "running"
    finally:
        release.set()
        assert pool.shutdown(timeout=2)
    with factory() as session:
        assert session.get(Job, "job").status == "interrupted"
    assert (root / original).read_bytes() == pdf_bytes


def test_restart_never_auto_replays_unclosed_external_attempt(task_db, pdf_bytes, monkeypatch):
    from app.ingest import queue

    factory, root = task_db
    _job(factory, pdf_bytes)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    dispatched = []
    monkeypatch.setattr(queue, "enqueue", lambda job_id: dispatched.append(job_id))
    with factory() as session:
        session.add(AiUsageLog(job_id="job", record_kind="http_attempt", status="started", request_started_at=utcnow(), request_finished_at=None))
        session.commit()
    worker.resume_pending()
    assert not dispatched
    with factory() as session:
        job = session.get(Job, "job")
        assert job.status == "interrupted"
        assert "可能已收费" in job.error


def test_restart_recovers_never_sent_queued_job(task_db, pdf_bytes, monkeypatch):
    from app.ingest import queue

    factory, root = task_db
    _job(factory, pdf_bytes)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    dispatched = []
    monkeypatch.setattr(queue, "enqueue", lambda job_id: dispatched.append(job_id))
    worker.resume_pending()
    assert dispatched == ["job"]
    with factory() as session:
        assert session.get(Job, "job").status == "queued"


def test_empty_extraction_keeps_document_and_original(task_db, pdf_bytes, monkeypatch):
    factory, root = task_db
    original = _job(factory, pdf_bytes)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setattr(worker, "run_stages", lambda **kwargs: {"stages": {"extract": {"stats": {"problems_found": 0}}, "draft": {"stats": {"problems_created": 0}}}})
    worker._run_job("job")
    with factory() as session:
        assert session.get(Job, "job").status == "failed"
        assert session.get(Document, "document")
        assert session.get(Document, "document").publication_status == "draft"
    assert (root / original).read_bytes() == pdf_bytes
