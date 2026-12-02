from __future__ import annotations

import threading
import time

from app.ingest.pool import PoolStopping, WorkerPool


def test_idle_consumers_shutdown_and_restart():
    pool = WorkerPool("test", 3, lambda job_id, stop: None)
    pool.start()
    assert pool.snapshot()["worker_alive"]
    assert pool.shutdown(timeout=1)
    assert not pool.snapshot()["worker_alive"]
    pool.start()
    assert pool.snapshot()["worker_alive"]
    assert pool.shutdown(timeout=1)


def test_dispatch_deduplicates_queued_and_running_atomically():
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def handler(job_id, stop):
        calls.append(job_id)
        entered.set()
        assert release.wait(2)

    pool = WorkerPool("test", 2, handler)
    try:
        assert pool.enqueue("job")
        assert entered.wait(1)
        results = []
        threads = [threading.Thread(target=lambda: results.append(pool.enqueue("job"))) for _ in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert results == [False] * 20
        assert pool.snapshot()["running"] == 1
        assert calls == ["job"]
    finally:
        release.set()
        assert pool.shutdown(timeout=2)


def test_shutdown_is_bounded_and_is_not_cancel_success():
    entered, release = threading.Event(), threading.Event()
    observed_stop = []

    def handler(job_id, stop):
        entered.set()
        release.wait(3)
        observed_stop.append(stop.is_set())

    pool = WorkerPool("test", 1, handler)
    assert pool.enqueue("running")
    assert entered.wait(1)
    assert pool.enqueue("not_started")
    start = time.monotonic()
    assert not pool.shutdown(timeout=0.02)
    assert time.monotonic() - start < 0.5
    assert pool.snapshot()["running"] == 1
    assert pool.snapshot()["queued"] == 0
    try:
        pool.enqueue("new")
    except PoolStopping:
        pass
    else:
        raise AssertionError("must not restart while an external call is still in flight")
    release.set()
    assert pool.shutdown(timeout=2)
    assert observed_stop == [True]


def test_handler_failure_does_not_kill_consumer():
    completed = threading.Event()

    def handler(job_id, stop):
        if job_id == "bad":
            raise RuntimeError("test")
        completed.set()

    pool = WorkerPool("test", 1, handler)
    try:
        pool.enqueue("bad")
        pool.enqueue("good")
        assert completed.wait(1)
    finally:
        assert pool.shutdown(timeout=1)
