"""Ingest Queue 单元测试。

测试任务队列、取消、状态等功能。
"""

from __future__ import annotations

import pytest


class TestEnqueue:
    """enqueue 函数测试。"""

    def test_enqueue_adds_to_queue(self):
        """测试入队添加到队列。"""
        from app.ingest.queue import _get_queue, enqueue

        # 获取队列当前大小
        q = _get_queue()
        initial_size = q.qsize()

        # 入队一个测试任务（实际不会被处理，因为我们会立即取出）
        job_id = "test-enqueue-job"
        enqueue(job_id)

        # 验证队列增加了一个
        assert q.qsize() == initial_size + 1

        # 清理：取出我们添加的任务
        retrieved = q.get_nowait()
        assert retrieved == job_id


class TestCancelJob:
    """cancel_job 函数测试。"""

    def test_cancel_nonexistent_returns_false(self, client):
        """测试取消不存在的任务返回 False。"""
        from app.ingest.queue import cancel_job

        result = cancel_job("non-existent-job-id")
        assert result is False

    def test_cancel_queued_job_succeeds(self, client):
        """测试取消排队中的任务成功。"""
        from app.db import SessionLocal
        from app.ingest.payload import payload_dir, save_payload
        from app.ingest.queue import cancel_job
        from app.models import Job

        with SessionLocal() as session:
            job = Job(
                document_id="",
                job_kind="ingest",
                status="queued",
                progress=0.0,
            )
            session.add(job)
            session.commit()
            job_id = job.id

        # 创建 payload（cancel_job 会清理它）
        save_payload(
            job_id,
            files=[("test.jpg", b"content")],
            source_name="test.jpg",
            subject="math",
        )

        try:
            result = cancel_job(job_id)
            assert result is True

            with SessionLocal() as session:
                job = session.get(Job, job_id)
                assert job.status == "cancelled"
        finally:
            # 清理
            import shutil
            shutil.rmtree(payload_dir(job_id), ignore_errors=True)
            with SessionLocal() as session:
                job = session.get(Job, job_id)
                if job:
                    session.delete(job)
                    session.commit()

    def test_cancel_completed_job_returns_false(self, client):
        """测试取消已完成的任务返回 False。"""
        from app.db import SessionLocal
        from app.ingest.queue import cancel_job
        from app.models import Job

        with SessionLocal() as session:
            job = Job(
                document_id="",
                job_kind="ingest",
                status="done",
                progress=1.0,
            )
            session.add(job)
            session.commit()
            job_id = job.id

        try:
            result = cancel_job(job_id)
            assert result is False
        finally:
            with SessionLocal() as session:
                job = session.get(Job, job_id)
                if job:
                    session.delete(job)
                    session.commit()


class TestIsCancelled:
    """is_cancelled 函数测试。"""

    def test_uncancelled_job_returns_false(self):
        """测试未取消的任务返回 False。"""
        from app.ingest.queue import is_cancelled

        result = is_cancelled("some-random-job-id")
        assert result is False

    def test_cancelled_job_returns_true(self):
        """测试已标记取消的任务返回 True。"""
        from app.ingest.queue import _CANCELLED, _CANCELLED_LOCK, clear_cancelled, is_cancelled

        job_id = "test-is-cancelled"

        with _CANCELLED_LOCK:
            _CANCELLED.add(job_id)

        try:
            assert is_cancelled(job_id) is True
        finally:
            clear_cancelled(job_id)


class TestClearCancelled:
    """clear_cancelled 函数测试。"""

    def test_clears_cancelled_flag(self):
        """测试清除取消标志。"""
        from app.ingest.queue import _CANCELLED, _CANCELLED_LOCK, clear_cancelled, is_cancelled

        job_id = "test-clear-cancelled"

        with _CANCELLED_LOCK:
            _CANCELLED.add(job_id)

        assert is_cancelled(job_id) is True

        clear_cancelled(job_id)

        assert is_cancelled(job_id) is False


class TestGetQueueStatus:
    """get_queue_status 函数测试。"""

    def test_returns_status_dict(self):
        """测试返回状态字典。"""
        from app.ingest.queue import get_queue_status

        status = get_queue_status()

        assert isinstance(status, dict)
        assert "queue_size" in status
        assert "worker_alive" in status
        assert "cancelled_count" in status

    def test_status_values_are_valid(self):
        """测试状态值有效。"""
        from app.ingest.queue import get_queue_status

        status = get_queue_status()

        assert isinstance(status["queue_size"], int)
        assert status["queue_size"] >= 0
        assert isinstance(status["worker_alive"], bool)
        assert isinstance(status["cancelled_count"], int)
        assert status["cancelled_count"] >= 0
