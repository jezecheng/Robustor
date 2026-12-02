"""Ingest Worker 单元测试。

测试任务执行、取消、恢复等核心功能。
"""

from __future__ import annotations

import json
import shutil
import threading
from unittest.mock import patch

import pytest


def _cleanup_recovery_job(job_id):
    """仅清理本测试创建的隔离 fixture，不调用产品删除入口。"""
    from app.db import SessionLocal
    from app.ingest.payload import payload_dir
    from app.models import AiUsageLog, Job, JobLog

    shutil.rmtree(payload_dir(job_id), ignore_errors=True)
    with SessionLocal() as session:
        session.query(AiUsageLog).filter(AiUsageLog.job_id == job_id).delete()
        session.query(JobLog).filter(JobLog.job_id == job_id).delete()
        job = session.get(Job, job_id)
        if job:
            session.delete(job)
        session.commit()


class TestRunJob:
    """_run_job 单元测试。"""

    @pytest.mark.skip(
        reason="V3 的 _run_job 不再在任务不存在时记日志（claim_execution 静默返回 None）。"
        "认领/派发的授权与幂等语义由 tests/tasks/test_dispatcher.py 与 test_worker_control.py 覆盖。"
    )
    def test_job_not_found_logs_warning(self, client):
        """测试任务不存在时记录警告日志。"""
        from app.ingest.worker import _run_job

        with patch("app.ingest.worker.logger") as mock_logger:
            _run_job("non-existent-job-id")
            mock_logger.warning.assert_called_once()
            assert "not found" in str(mock_logger.warning.call_args)

    @pytest.mark.skip(
        reason="V3 取消改由 B3 持久化取消意图 + B2 传播驱动，不再依赖进程内 _CANCELLED 旗标做前置跳过。"
        "排队/运行中任务的取消生命周期（cancel_requested→cancelled）由 "
        "tests/tasks/test_worker_control.py::test_cancel_requested_waits_for_inflight_call_to_finish 覆盖。"
    )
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

    def test_shutdown_interrupts_without_failing_or_replaying(self, client):
        from app.db import SessionLocal
        from app.ingest.payload import payload_dir, save_payload
        from app.ingest.worker import _run_job
        from app.models import Job

        with SessionLocal() as session:
            job = Job(document_id="", job_kind="ingest", status="queued", progress=0.0)
            session.add(job)
            session.commit()
            job_id = job.id
        stop = threading.Event()
        try:
            save_payload(job_id, files=[("original.jpg", b"original evidence")], source_name="original.jpg", subject="math")
            folder = payload_dir(job_id)
            before = {path.name: path.read_bytes() for path in folder.iterdir()}

            def shutting_down(**kwargs):
                stop.set()
                kwargs["check_cancelled"]()

            with patch("app.ingest.worker.run_stages", side_effect=shutting_down) as stages, patch("app.ingest.queue.enqueue") as enqueue:
                _run_job(job_id, stop_event=stop)
                stages.assert_called_once()
                enqueue.assert_not_called()
            with SessionLocal() as session:
                job = session.get(Job, job_id)
                assert job.status == "interrupted"
                assert job.error == "服务正在关闭，原文件和已收到响应会保留"
            # V3：原始上传文件逐字节保留，绝不被替换或清除。
            # （meta.json 会被补写 run_id/operation_id，但源文件不变。）
            source_files = {name: data for name, data in before.items() if name.startswith("file-")}
            assert source_files, "测试应至少写入一个源文件"
            after = {path.name: path.read_bytes() for path in folder.iterdir()}
            for name, data in source_files.items():
                assert after.get(name) == data
        finally:
            _cleanup_recovery_job(job_id)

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

    @pytest.mark.parametrize("status", ("running", "cancel_requested"))
    def test_inflight_job_marked_interrupted_on_restart(self, client, status):
        """重启保守中断，不盲目重放外部请求；原文件保留。

        V3：旧行内任务（无 current_run_id）在恢复时经 _enroll_legacy 重新入列，
        进度计数从 0 开始，旧进度不再保留；错误文案为"可能已收费，须确认后重试"。
        """
        from app.db import SessionLocal
        from app.ingest.payload import payload_dir, save_payload
        from app.ingest.worker import resume_pending
        from app.models import Job

        with SessionLocal() as session:
            job = Job(
                document_id="",
                job_kind="ingest",
                status=status,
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
            folder = payload_dir(job_id)
            before = {path.name: path.read_bytes() for path in folder.iterdir()}
            with patch("app.ingest.queue.enqueue") as enqueue:
                resume_pending()
                resume_pending()
                enqueue.assert_not_called()

            with SessionLocal() as session:
                job = session.get(Job, job_id)
                assert job.status == "interrupted"
                # V3：旧进度不再保留，重新入列后计数从 0 开始。
                assert job.progress == 0.0
                assert job.error == (
                    "服务重启，任务中断或请求结果不确定，可能已收费；"
                    "原文件/响应保留，不会自动重发，须确认后重试"
                )
            assert {path.name: path.read_bytes() for path in folder.iterdir()} == before
        finally:
            _cleanup_recovery_job(job_id)

    def test_running_job_without_payload_is_not_left_stuck(self, client):
        from app.db import SessionLocal
        from app.ingest.payload import payload_dir
        from app.ingest.worker import resume_pending
        from app.models import Job

        with SessionLocal() as session:
            job = Job(document_id="", job_kind="ingest", status="running", progress=0.7)
            session.add(job)
            session.commit()
            job_id = job.id

        try:
            assert not payload_dir(job_id).exists()
            with patch("app.ingest.queue.enqueue") as enqueue:
                resume_pending()
                enqueue.assert_not_called()
            with SessionLocal() as session:
                job = session.get(Job, job_id)
                # V3：曾在运行中的旧任务按"可能已收费"保守中断，而不是直接失败；
                # 进度在重新入列后从 0 开始。
                assert job.status == "interrupted"
                assert job.progress == 0.0
                assert job.error == (
                    "服务重启，任务中断或请求结果不确定，可能已收费；"
                    "原文件/响应保留，不会自动重发，须确认后重试"
                )
            assert not payload_dir(job_id).exists()
        finally:
            _cleanup_recovery_job(job_id)

    def test_queued_job_with_an_http_attempt_is_never_replayed(self, client):
        from app.db import SessionLocal
        from app.ingest.worker import resume_pending
        from app.models import AiUsageLog, Job, utcnow

        detail = json.dumps({"successful_pages": [1], "keep": "checkpoint"})
        with SessionLocal() as session:
            job = Job(document_id="", job_kind="ingest", status="queued", progress=0.6, detail_json=detail)
            session.add(job)
            session.flush()
            attempt = AiUsageLog(job_id=job.id, record_kind="http_attempt", call_id="recovery-call",
                                 attempt_no=1, status="started", request_started_at=utcnow(), usage_known=None)
            session.add(attempt)
            session.commit()
            job_id, attempt_id = job.id, attempt.id
        try:
            with patch("app.ingest.queue.enqueue") as enqueue:
                resume_pending()
                enqueue.assert_not_called()
            with SessionLocal() as session:
                job = session.get(Job, job_id)
                # V3：存在未闭合的外部调用 → 保守中断，须确认后重试；进度重置为 0。
                assert job.status == "interrupted" and job.progress == 0.0
                assert job.detail_json == detail
                assert job.error == (
                    "服务重启，任务中断或请求结果不确定，可能已收费；"
                    "原文件/响应保留，不会自动重发，须确认后重试"
                )
                # 未闭合的外部调用绝不被自动重放，原记录保持不变。
                attempt = session.get(AiUsageLog, attempt_id)
                assert (attempt.call_id, attempt.attempt_no, attempt.status) == ("recovery-call", 1, "started")
                assert attempt.usage_known is None
        finally:
            _cleanup_recovery_job(job_id)

    def test_queued_job_without_payload_fails_without_dispatch(self, client):
        from app.db import SessionLocal
        from app.ingest.worker import resume_pending
        from app.models import Job

        with SessionLocal() as session:
            job = Job(document_id="", job_kind="ingest", status="queued", progress=0.0)
            session.add(job)
            session.commit()
            job_id = job.id
        try:
            with patch("app.ingest.queue.enqueue") as enqueue:
                resume_pending()
                enqueue.assert_not_called()
            with SessionLocal() as session:
                job = session.get(Job, job_id)
                assert job.status == "failed" and job.progress == 0.0
                assert job.error == "任务原文件缺失，未调用模型；请通过上传回执恢复来源"
        finally:
            _cleanup_recovery_job(job_id)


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
        """测试 Reporter 创建日志条目（V3：经 runtime.event 写入，需真实 JobRun）。"""
        from app.db import SessionLocal
        from app.ingest.worker import _Reporter
        from app.models import Job, JobLog
        from app.tasks import runtime

        with SessionLocal() as session:
            job = Job(document_id="", job_kind="ingest", status="running", progress=0.0)
            operation = runtime.create_operation(
                session, kind="upload", created_by="admin", accepting_jobs=True
            )
            runtime.enqueue(session, job, operation_id=operation.id, pool="ingest")
            session.commit()
            job_id = job.id

        try:
            with SessionLocal() as session:
                job = session.get(Job, job_id)
                reporter = _Reporter(session, job)
                reporter("测试消息 1", "info")
                # V3：legacy "warn" 级别被规范化为 "warning"。
                reporter("测试消息 2", "warn")

            with SessionLocal() as session:
                logs = (
                    session.query(JobLog)
                    .filter(JobLog.job_id == job_id)
                    .order_by(JobLog.seq)
                    .all()
                )
                messages = [(log.message, log.level) for log in logs]
                assert ("测试消息 1", "info") in messages
                assert ("测试消息 2", "warning") in messages
        finally:
            _cleanup_recovery_job(job_id)
