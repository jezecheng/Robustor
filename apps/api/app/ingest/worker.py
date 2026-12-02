"""Ingest worker: B3 claim/hooks, durable sources, draft-only guarded creation."""

from __future__ import annotations

import json
import logging
import threading

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import Job, Page
from ..observability.session import SessionFactory, independent_factory
from ..tasks import runtime
from ..workflow import ensure_draft
from .checkpoints import read_checkpoint, write_checkpoint
from .control import CancelledException, InterruptedException
from .execution import WorkerExecution, assert_run_current, claim_execution, save_run_result
from .payload import read_payload, update_meta
from .queue import clear_cancelled
from .stages import run_stages

logger = logging.getLogger(__name__)


class _Reporter:
    """Legacy import adapter; never commits a caller's business Session."""
    def __init__(self, session: Session, job: Job) -> None:
        self.job_id, self.run_id = job.id, job.current_run_id
        self.factory = independent_factory(session)

    def __call__(self, message: str, level: str = "info") -> None:
        runtime.event(self.job_id, message, level="warning" if level == "warn" else level,
                      run_id=self.run_id, session_factory=self.factory)


def _persist_extract_result(session: Session, job_id: str, meta: dict) -> None:
    document_id = meta.get("document_id")
    pages = session.query(Page).filter(Page.document_id == document_id).order_by(Page.idx).all() if document_id else []
    records = {entry["source_key"]: entry for entry in meta.get("problem_records") or []}
    seen = set()
    problems = []
    errors = []
    for page in meta.get("extracted_pages") or []:
        if page.get("error"):
            errors.append(f"第{page.get('page_index')}页：{page['error']}")
        for problem in page.get("problems") or []:
            source_key = problem.get("source_key")
            if not source_key or source_key in seen:
                continue
            seen.add(source_key)
            record = records.get(source_key, {})
            problems.append({
                "page": int(page.get("global_index") or page.get("page_index") or 1),
                "problem_id": problem.get("problem_id"), "source_key": source_key,
                "expected_revision": record.get("expected_revision"),
                "number": str(problem.get("number") or ""), "section": str(problem.get("section") or ""),
                "stem": str(problem.get("stem") or ""), "title": problem.get("title"), "letter": problem.get("letter"),
                "sub_questions": problem.get("sub_questions") or [], "has_figure": bool(problem.get("has_figure")),
                "figure_desc": problem.get("figure_desc"),
            })
    result = {"document_id": document_id, "problems": problems,
              "page_images": [f"/api/assets/page:{page.id}:original/content" for page in pages],
              "errors": errors}
    meta["extract_result"] = result
    update_meta(job_id, {"extract_result": result})


def _settle_page_calls(execution: WorkerExecution, meta: dict, *, status: str,
                       application_status: str) -> None:
    units = [f"extract-{index}" for index in range(1, len(meta.get("page_images") or []) + 1)]
    units.extend(f"detect-{index}" for index in range(1, 4))
    for unit in units:
        checkpoint = read_checkpoint(execution.job_id, unit)
        if checkpoint.get("status") != "succeeded" or checkpoint.get("business_recorded"):
            continue
        if execution.mark_business(checkpoint.get("call_ids") or [], status, application_status=application_status):
            write_checkpoint(execution.job_id, unit, {**checkpoint, "business_recorded": True,
                             "application_status": application_status})
    execution.settle_failed_attempts()


def _run_job(job_id: str, *, run_id: str | None = None, stop_event: threading.Event | None = None,
             session_factory: SessionFactory | None = None) -> None:
    factory = session_factory or SessionLocal
    execution = claim_execution(job_id, run_id=run_id, session_factory=factory, stop_event=stop_event)
    if execution is None:
        return
    meta: dict = {}
    extracted_count = None
    try:
        with execution:
            with factory() as session:
                job = session.get(Job, job_id)
                if job.document_id:
                    ensure_draft(session, job.document_id)
                    session.commit()  # Short guard only; no write lock over HTTP.
                meta, files = read_payload(job_id)
                if not files:
                    raise RuntimeError("任务原文件缺失，未调用模型")
                meta.update(run_id=execution.run_id, operation_id=execution.operation_id)
                meta.setdefault("source_job_id", job_id)
                update_meta(job_id, {"run_id": execution.run_id, "operation_id": execution.operation_id})
                execution.event("开始提取试卷，原文件将永久保留", code="ingest_started")
                result = run_stages(session=session, job=job, meta=meta, files=files,
                                    reporter=execution, check_cancelled=execution.check_control)
                execution.check_control()
                _persist_extract_result(session, job_id, meta)
                stages = result.get("stages") or {}
                extracted = (stages.get("extract") or {}).get("stats") or {}
                drafted = (stages.get("draft") or {}).get("stats") or {}
                extracted_count = int(extracted.get("problems_found") or 0)
                ready = bool(extracted_count and (stages.get("draft") or {}).get("ok", False))
                outcome = "failed" if not ready else "partial_failed" if extracted.get("pages_failed") else "succeeded"
                error = "AI 未识别出任何题目；原文件和页面已保留，可重试或人工核对" if not ready else (
                    "部分页面提取失败；成功部分已保存草稿，可单独重试失败页" if outcome == "partial_failed" else None)
                job = assert_run_current(session, job_id, execution.run_id)
                detail = json.loads(job.detail_json or "{}")
                job.detail_json = json.dumps({**detail, "result": result, "extracted_problem_count": extracted_count,
                                             "extraction_ready": ready}, ensure_ascii=False)
                session.commit()
            # Draft application + task business detail committed before auditing
            # any call as applied, and before recording the terminal run fact.
            save_run_result(job_id, execution.run_id, {"result": result, "extracted_problem_count": extracted_count,
                                                      "extraction_ready": ready, "status": outcome})
            _settle_page_calls(execution, meta, status="succeeded" if ready else "failed",
                               application_status="applied" if ready else "empty_result")
            execution.check_control()
            total = int(extracted.get("pages_total") or len(meta.get("page_images") or []))
            reused = int(extracted.get("pages_reused") or 0)
            processed = int(extracted.get("pages_processed") or 0)
            execution.progress(total_units=total, succeeded_units=processed - reused,
                               failed_units=int(extracted.get("pages_failed") or 0), skipped_units=reused, unit_type="page")
            if drafted.get("candidate_count"):
                execution.event("重提取结果与已保存内容不同，保留当前题目并保存候选", level="warning",
                                code="source_candidates_saved", data={"count": drafted["candidate_count"]})
            execution.finish(outcome, error=error, extracted_problem_count=extracted_count, extraction_ready=ready)
    except runtime.StaleRun:
        logger.info("stale ingest run ignored job=%s run=%s", job_id, execution.run_id)
    except CancelledException:
        _finish_aborted(execution, meta, "cancelled", "取消已到达安全检查点；原文件和已收到响应保留", extracted_count)
    except InterruptedException as error:
        _finish_aborted(execution, meta, "interrupted", str(error), extracted_count)
    except Exception:
        logger.exception("ingest job failed job=%s run=%s", job_id, execution.run_id)
        _finish_aborted(execution, meta, "failed", "提取处理失败；原文件与成功响应已保留，请查看受控请求详情后重试", extracted_count)
    finally:
        execution.stop_heartbeat()
        clear_cancelled(job_id)


def _finish_aborted(execution: WorkerExecution, meta: dict, status: str, error: str,
                    extracted_count: int | None) -> None:
    try:
        _settle_page_calls(execution, meta, status="skipped" if status == "cancelled" else "failed",
                           application_status="candidate_saved")
        execution.finish(status, error=error, extracted_problem_count=extracted_count, extraction_ready=False)
    except runtime.InvalidTransition:
        pass  # Never overwrite a newer or already terminal run.
    except Exception:
        logger.warning("ingest terminal audit deferred job=%s run=%s", execution.job_id, execution.run_id)


def resume_pending() -> None:
    from .recovery import recover_jobs

    recover_jobs({"ingest"}, session_factory=SessionLocal)
