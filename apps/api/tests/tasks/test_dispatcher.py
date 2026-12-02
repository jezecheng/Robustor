from __future__ import annotations

from app.ingest import dispatcher
from app.models import Job


def test_type_correct_dispatch_and_no_retry_of_running(task_db, monkeypatch):
    from app.ingest import queue
    from app.exam import analysis_queue

    factory, root = task_db
    monkeypatch.setattr(dispatcher, "SessionLocal", factory)
    ingested, analyzed = [], []
    monkeypatch.setattr(queue, "enqueue", lambda job_id: ingested.append(job_id) or True)
    monkeypatch.setattr(analysis_queue, "enqueue_analysis", lambda job_id: analyzed.append(job_id) or True)
    with factory() as session:
        session.add_all([
            Job(id="extract", job_kind="ingest", status="queued"),
            Job(id="generate", job_kind="analyze_problem", status="queued"),
            Job(id="running", job_kind="analyze_problem", status="running"),
            Job(id="interrupted", job_kind="analyze_problem", status="interrupted"),
        ])
        session.commit()
    assert dispatcher.dispatch("extract")
    assert dispatcher.enqueue_generation(["generate", "generate"]) == 1
    assert ingested == ["extract"]
    assert analyzed == ["generate"]
    assert not dispatcher.retry_task("running")
    assert not dispatcher.retry_task("interrupted")
    assert not dispatcher.dispatch("absent")


def test_cancel_propagates_only_runtime_persisted_requests(task_db, monkeypatch):
    from app.ingest import queue
    from app.exam import analysis_queue

    factory, root = task_db
    monkeypatch.setattr(dispatcher, "SessionLocal", factory)
    ingested, analyzed = [], []
    monkeypatch.setattr(queue, "signal_cancel", ingested.append)
    monkeypatch.setattr(analysis_queue, "signal_cancel", analyzed.append)
    with factory() as session:
        session.add_all([
            Job(id="extract", job_kind="ingest", status="cancel_requested"),
            Job(id="parent", job_kind="analyze", status="cancel_requested"),
            Job(id="child", job_kind="analyze_problem", parent_job_id="parent", status="cancel_requested"),
            Job(id="running", job_kind="analyze_problem", status="running"),
        ])
        session.commit()
    assert dispatcher.cancel_task("extract")
    assert dispatcher.cancel_task("parent")
    assert not dispatcher.cancel_task("running")
    assert ingested == ["extract"]
    assert analyzed == ["child"]
    with factory() as session:
        assert session.get(Job, "child").status == "cancel_requested"


def test_lifespan_closes_both_idle_pools():
    dispatcher.start_workers()
    assert all(pool["worker_alive"] for pool in dispatcher.queue_snapshot())
    assert dispatcher.shutdown_workers(timeout=1) == {"ingest": True, "analysis": True}
    assert not any(pool["worker_alive"] for pool in dispatcher.queue_snapshot())
