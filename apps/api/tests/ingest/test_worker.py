"""Ingest Worker 单元测试。

测试任务执行、取消、恢复等核心功能。
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest


class TestRunJob:
    """_run_job 单元测试。"""

    def test_job_not_found_logs_warning(self, client):
        """测试任务不存在时记录警告日志。"""
        from app.ingest.worker import _run_job

        with patch("app.ingest.worker.logger") as mock_logger:
            _run_job("non-existent-job-id")
            mock_logger.warning.assert_called_once()
            assert "not found" in str(mock_logger.warning.call_args)

    def test_cancelled_job_skipped(self, client):
        """测试已取消的任务被跳过。"""
        from app.db import SessionLocal
        from app.ingest.queue import _CANCELLED, _CANCELLED_LOCK
        from app.ingest.worker import _run_job
        from app.models import Job

        # 创建测试任务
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

        # 标记为取消
        with _CANCELLED_LOCK:
            _CANCELLED.add(job_id)

        try:
            _run_job(job_id)

            # 验证状态
            with SessionLocal() as session:
                job = session.get(Job, job_id)
                assert job.status == "cancelled"
        finally:
            # 清理
            with _CANCELLED_LOCK:
                _CANCELLED.discard(job_id)
            with SessionLocal() as session:
                job = session.get(Job, job_id)
                if job:
                    session.delete(job)
                    session.commit()

    def test_completed_job_skipped(self, client):
        """测试已完成的任务被跳过。"""
        from app.db import SessionLocal
        from app.ingest.worker import _run_job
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
            # 执行不应抛出异常
            _run_job(job_id)

            # 状态应保持不变
            with SessionLocal() as session:
                job = session.get(Job, job_id)
                assert job.status == "done"
        finally:
            with SessionLocal() as session:
                job = session.get(Job, job_id)
                if job:
                    session.delete(job)
                    session.commit()


class TestResumePending:
    """resume_pending 单元测试。"""

    def test_running_job_marked_failed_on_restart(self, client):
        """测试重启时运行中的任务被标记为失败。"""
        from app.db import SessionLocal
        from app.ingest.payload import payload_dir, save_payload
        from app.ingest.worker import resume_pending
        from app.models import Job

        with SessionLocal() as session:
            job = Job(
                document_id="",
                job_kind="ingest",
                status="running",
                progress=0.5,
            )
            session.add(job)
            session.commit()
            job_id = job.id

        # 创建 payload 目录和 meta.json
        save_payload(
            job_id,
            files=[("test.jpg", b"fake content")],
            source_name="test.jpg",
            subject="math",
        )

        try:
            resume_pending()

            with SessionLocal() as session:
                job = session.get(Job, job_id)
                assert job.status == "failed"
                assert "重启" in (job.error or "")
        finally:
            # 清理
            import shutil
            shutil.rmtree(payload_dir(job_id), ignore_errors=True)
            with SessionLocal() as session:
                job = session.get(Job, job_id)
                if job:
                    session.delete(job)
                    session.commit()

    def test_running_job_without_payload_is_not_left_stuck(self, client):
        from app.db import SessionLocal
        from app.ingest.worker import resume_pending
        from app.models import Job

        with SessionLocal() as session:
            job = Job(document_id="", job_kind="ingest", status="running", progress=0.7)
            session.add(job)
            session.commit()
            job_id = job.id

        try:
            resume_pending()
            with SessionLocal() as session:
                job = session.get(Job, job_id)
                assert job.status == "failed"
                assert job.error
        finally:
            with SessionLocal() as session:
                job = session.get(Job, job_id)
                if job:
                    session.delete(job)
                    session.commit()


class TestCancelledExceptionHandling:
    """取消异常处理测试。"""

    def test_cancellation_clears_flag(self, client):
        """测试取消后清除标志。"""
        from app.ingest.queue import _CANCELLED, _CANCELLED_LOCK, clear_cancelled

        job_id = "test-cancel-flag"

        with _CANCELLED_LOCK:
            _CANCELLED.add(job_id)

        clear_cancelled(job_id)

        with _CANCELLED_LOCK:
            assert job_id not in _CANCELLED


class TestReporter:
    """_Reporter 测试。"""

    def test_reporter_creates_log_entries(self, client):
        """测试 Reporter 创建日志条目。"""
        from app.db import SessionLocal
        from app.ingest.worker import _Reporter
        from app.models import Job, JobLog

        with SessionLocal() as session:
            job = Job(
                document_id="",
                job_kind="ingest",
                status="running",
                progress=0.0,
            )
            session.add(job)
            session.commit()

            reporter = _Reporter(session, job)
            reporter("测试消息 1", "info")
            reporter("测试消息 2", "warn")

            logs = session.query(JobLog).filter(JobLog.job_id == job.id).all()
            assert len(logs) == 2
            assert logs[0].message == "测试消息 1"
            assert logs[0].level == "info"
            assert logs[1].message == "测试消息 2"
            assert logs[1].level == "warn"

            # 清理
            session.query(JobLog).filter(JobLog.job_id == job.id).delete()
            session.delete(job)
            session.commit()
