"""B3 restart decisions + B2 transport; no HTTP replay or private run state table."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable

from ..models import AiUsageLog, Document, Job
from ..observability.session import SessionFactory
from ..tasks import runtime
from .payload import read_meta, read_payload
from .transactions import serialize_writes

logger = logging.getLogger(__name__)


def _enroll_legacy(session, job: Job) -> None:
    """Enroll only known old rows using B3's same flush-only operation/run API."""
    meta = read_meta(job.id)
    document = session.get(Document, job.document_id) if job.document_id else None
    operation = runtime.create_operation(session, kind="upload" if job.job_kind == "ingest" else "generate",
                                         created_by=document.created_by if document else None,
                                         display_name=(document.source_name if document else meta.get("source_name")) or "恢复旧任务",
                                         idempotency_key=f"legacy-recovery-{job.id}",
                                         object_snapshot={"documents": [{"document_id": document.id, "source_name": document.source_name}] if document else []})
    runtime.enqueue(session, job, operation_id=operation.id,
                    pool="ingest" if job.job_kind == "ingest" else "analysis",
                    unit_type="page" if job.job_kind == "ingest" else "problem",
                    total_units=document.page_count or None if document and job.job_kind == "ingest" else 1 if job.job_kind == "analyze_problem" else None,
                    scene="exam_extract" if job.job_kind == "ingest" else "exam_analysis",
                    subject=document.subject if document else meta.get("subject"))
    runtime.seal_operation(session, operation.id)


def recover_jobs(kinds: Iterable[str], *, session_factory: SessionFactory) -> dict[str, int]:
    from .dispatcher import cancel_task, dispatch, queue_snapshot

    live = {job_id for pool in queue_snapshot() for job_id in pool["running_job_ids"]}
    with session_factory() as session:
        ids = [job.id for job in session.query(Job).filter(Job.job_kind.in_(set(kinds)),
                                                         Job.status.in_(("queued", "running", "cancel_requested")))
               .order_by(Job.queued_at, Job.id).all() if job.id not in live]
    counts = {"queued": 0, "interrupted": 0, "cancel_requested": 0, "reuse_pending": 0}
    for job_id in ids:
        legacy_uncertain = False
        legacy_running = False
        with session_factory() as session:
            serialize_writes(session)
            job = session.get(Job, job_id, populate_existing=True)
            if job is None:
                continue
            if not job.current_run_id:
                legacy_running = job.status != "queued"
                legacy_uncertain = session.query(AiUsageLog.id).filter(AiUsageLog.job_id == job.id).first() is not None
                _enroll_legacy(session, job)
                session.commit()
            decision = runtime.recovery_decision(session, job_id)
            status = job.status
            payload_present = bool(read_payload(job.id)[1]) if job.job_kind == "ingest" else True
        if not payload_present and not (legacy_running or legacy_uncertain or decision["possible_charge"]):
            runtime.finish(job_id, "failed", run_id=decision["run_id"],
                           error="任务原文件缺失，未调用模型；请通过上传回执恢复来源",
                           extraction_ready=False, session_factory=session_factory)
            counts["interrupted"] += 1
        elif legacy_running or legacy_uncertain or decision["possible_charge"]:
            runtime.finish(job_id, "interrupted", run_id=decision["run_id"],
                           error="服务重启，任务中断或请求结果不确定，可能已收费；原文件/响应保留，不会自动重发，须确认后重试",
                           extraction_ready=False if job.job_kind == "ingest" else None, session_factory=session_factory)
            counts["interrupted"] += 1
        elif status == "cancel_requested":
            cancel_task(job_id, session_factory=session_factory)
            counts["cancel_requested"] += 1
        elif decision["action"] == "recover_queued" or (status == "queued" and decision["action"] == "reuse_response_with_version_guard"):
            dispatch(job_id, session_factory=session_factory)
            counts["queued"] += 1
        else:
            # B3 currently has no atomic recovery claim for an existing running
            # response-only run. Do not reset its queue versions or introduce a
            # private lease/second runtime. Retain it as interrupted for guarded
            # retry, and never send the known/unknown external call again.
            runtime.finish(job_id, "interrupted", run_id=decision["run_id"],
                           error="已收到响应可按原版本守卫复用；恢复执行 claim 尚未接线，不会自动重发，请从任务中心重试",
                           extraction_ready=False if job.job_kind == "ingest" else None, session_factory=session_factory)
            counts["reuse_pending"] += int(decision["action"] == "reuse_response_with_version_guard")
            counts["interrupted"] += 1
    return counts
