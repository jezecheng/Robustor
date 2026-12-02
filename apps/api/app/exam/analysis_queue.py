"""Generation worker transport and immutable, B1-admitted job snapshots.

Original complete analysis system/user Prompts and image handling are retained.
Execution uses B3's run fence and B1's fresh field/Lock/content guards. There is
no whole-question replacement, version rebasing or blind HTTP recovery replay.
"""

from __future__ import annotations

import json
import hashlib
import logging
import os
import threading
from collections.abc import Mapping
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..ingest.payload import data_path, payload_dir
from ..ingest.pool import WorkerPool
from ..ingest.transactions import serialize_writes
from ..models import Job, Problem, ProblemImage, new_id
from ..tasks import runtime
from ..observability.session import SessionFactory
from ..ingest.execution import assert_run_current, claim_execution, save_run_result
from ..ingest.control import CancelledException, InterruptedException
from ..workflow import apply_ai_candidate, preflight_ai_attempt
from ..workflow.fields import AiSnapshot
from ..workflow.errors import InvalidPatch, WorkflowError
from .vlm import ExamVLM, SOLUTION_TIMEOUT, image_bytes

logger = logging.getLogger(__name__)
MAX_WORKERS = int(os.environ.get("ANALYSIS_WORKERS", "4"))
_LOCK = threading.Lock()
_CANCELLED: set[str] = set()
_RESUME_DONE = False


def _handle(job_id: str, stop_event: threading.Event, *, run_id: str | None = None) -> None:
    from ..ingest.dispatcher import run_handler

    run_handler(job_id, run_id=run_id, stop_event=stop_event, pool="analysis")


_POOL = WorkerPool("analysis", MAX_WORKERS, _handle)


def enqueue_analysis(job_id: str, *, run_id: str | None = None, session_factory=None) -> bool:
    if run_id is None:
        factory = session_factory or SessionLocal
        with factory() as session:
            job = session.get(Job, job_id)
            if job is None or not job.current_run_id:
                return False
            run_id = job.current_run_id
    return _POOL.enqueue(job_id, run_id=run_id)


def start_analysis_workers() -> None:
    _POOL.start()


def shutdown_analysis(*, wait: bool = True, timeout: float = 10.0) -> bool:
    global _RESUME_DONE
    stopped = _POOL.shutdown(wait=wait, timeout=timeout)
    if stopped:
        _RESUME_DONE = False
    return stopped


def signal_cancel(job_id: str) -> None:
    with _LOCK:
        _CANCELLED.add(job_id)


def get_analysis_queue_status() -> dict:
    return _POOL.snapshot()


def active_analysis_problem_ids(session: Session, document_id: str | None = None) -> set[str]:
    query = session.query(Job).filter(Job.job_kind == "analyze_problem", Job.status.in_(("queued", "running", "cancel_requested")))
    if document_id:
        query = query.filter(Job.document_id == document_id)
    result = set()
    for job in query.all():
        if job.problem_id:
            result.add(job.problem_id)
            continue
        try:
            problem_id = json.loads(job.detail_json or "{}").get("problem_id")
        except (ValueError, TypeError):
            continue
        if problem_id:
            result.add(problem_id)
    return result


def create_generation_jobs(
    session: Session,
    document_id: str,
    problem_ids: list[str],
    source_name: str,
    *,
    operation_id: str,
    snapshots: Mapping[str, dict[str, Any]],
) -> str:
    """Create/flush jobs inside B1's draft/admission transaction; never commit.

    B1 supplies opaque snapshots containing content_revision, field versions,
    requested update_paths and frozen input/model/Prompt information.  B2 does
    not recreate Lock logic.  Caller commits, then calls dispatcher.dispatch on
    the returned parent.  Repeated admission for the same operation is reused;
    concurrent different operations for a problem conflict atomically.
    """
    ids = list(dict.fromkeys(problem_ids))
    if not ids or any(problem_id not in snapshots for problem_id in ids):
        raise ValueError("B1-admitted snapshots are required for every problem")
    serialize_writes(session)
    parent = session.query(Job).filter(Job.operation_id == operation_id, Job.job_kind == "analyze", Job.parent_job_id.is_(None)).populate_existing().with_for_update().first()
    if parent:
        existing_ids = {job.problem_id for job in session.query(Job).filter(Job.parent_job_id == parent.id, Job.operation_id == operation_id).all()}
        if existing_ids != set(ids):
            raise HTTPException(409, detail={"code": "idempotency_conflict", "detail": "该生成操作已用于不同的题目范围"})
        return parent.id
    if active_analysis_problem_ids(session, document_id) & set(ids):
        raise HTTPException(409, detail={"code": "active_task", "detail": "所选题目已有排队、运行或取消中的任务"})
    parent = Job(id=new_id(), document_id=document_id, operation_id=operation_id,
                 job_kind="analyze", stage="queued", status="queued", work_unit_type="problem", work_units_total=len(ids),
                 detail_json=json.dumps({"type": "analyze", "source_name": source_name, "total_count": len(ids)}, ensure_ascii=False))
    session.add(parent)
    session.flush()
    runtime.enqueue(session, parent, operation_id=operation_id, pool="analysis", unit_type="problem",
                    total_units=len(ids), scene="exam_analysis",
                    subject=(snapshots[ids[0]].get("input_basis") or {}).get("subject"))
    for problem_id in ids:
        child_id = new_id()
        child = Job(
            id=child_id, document_id=document_id, operation_id=operation_id,
            parent_job_id=parent.id, problem_id=problem_id, job_kind="analyze_problem",
            stage="queued", status="queued", work_unit_type="problem", work_units_total=1,
            payload_path=str(payload_dir(child_id)),
            detail_json=json.dumps({"type": "analyze_problem", "problem_id": problem_id, "snapshot": snapshots[problem_id]}, ensure_ascii=False),
        )
        session.add(child)
        basis = snapshots[problem_id].get("input_basis") or {}
        runtime.enqueue(session, child, operation_id=operation_id, pool="analysis", unit_type="problem",
                        total_units=1, scene="exam_analysis", subject=basis.get("subject"),
                        provider_id=basis.get("provider_id"), provider_name=basis.get("provider_name"),
                        model=basis.get("model"))
    session.flush()  # Same-transaction duplicate admission must see these jobs.
    return parent.id


def create_analysis_jobs(session: Session, document_id: str, problem_ids: list[str], source_name: str) -> str:
    """Legacy unversioned admission cannot bypass the workflow/Lock service."""
    raise HTTPException(409, detail={"code": "workflow_generation_required", "detail": "请先在校验台确认内容，再通过统一生成接口创建任务"})


def _load_problem_images(session: Session, problem: Problem) -> list[tuple[str, bytes]]:
    rows = session.query(ProblemImage).filter(ProblemImage.problem_id == problem.id).order_by(ProblemImage.sort_order, ProblemImage.id).all()
    images = []
    for row in rows:
        try:
            images.append(image_bytes(data_path(row.image_path)))
        except (OSError, ValueError) as error:
            raise RuntimeError("本题配图无法读取，未调用模型；请先检查图片") from error
    return images


def _build_analysis_prompt(profile: dict[str, Any], problem: Problem, image_count: int) -> str:
    """Keep the original complete analysis Prompt, including original image note."""
    prompt = profile["analysis_user"].substitute(stem=problem.stem_latex)
    if image_count > 0:
        prompt += (
            f"\n\n随附图片共 {image_count} 张，均为本题的配图（图形、图像、表格等）。"
            "请先结合图片理解题意，再求解并分析。"
        )
    return prompt


def _profile_for_basis(basis: dict[str, Any]) -> dict[str, Any]:
    from .prompts import PROMPT_VERSION, get_profile

    profile = get_profile(basis["subject"])
    templates = {"version": PROMPT_VERSION, "subject": basis["subject"],
                 "system": profile["analysis_system"], "user_template": profile["analysis_user"].template}
    template_hash = hashlib.sha256(json.dumps(templates, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    if basis.get("prompt_version") != PROMPT_VERSION or basis.get("prompt_template_hash") != template_hash:
        raise WorkflowError(409, "prompt_basis_conflict", "原生成输入依据已变化，未调用模型；请重新发起生成")
    return profile


def _candidate_outcome(result) -> tuple[str, str, str | None]:
    # Filtering the original full response to selected modules is expected, not
    # a failed application. Conflicts/missing requested fields are never success.
    expected_skips = {"outside_update_paths", "unchanged", "derived_multipart_summary", "unsupported_candidate_field"}
    rejected = result.conflicts or result.unmatched_parts or any(issue.code not in expected_skips for issue in result.skipped)
    if rejected:
        return ("partial_failed" if result.applied else "failed", "partial_applied" if result.applied else "candidate_saved",
                "部分结果因锁、版本或小问匹配未应用，原响应已保留；请在校验台复核")
    return "succeeded", "applied" if result.applied else "unchanged", None


def _run_analyze_problem(job_id: str, *, run_id: str | None = None,
                         stop_event: threading.Event | None = None,
                         session_factory: SessionFactory | None = None, vlm_factory=None) -> None:
    """Claim → short preflight → unchanged Prompt/HTTP → fresh guarded commit."""
    factory = session_factory or SessionLocal
    execution = claim_execution(job_id, run_id=run_id, session_factory=factory, stop_event=stop_event)
    if execution is None:
        return
    committed = False
    try:
        with execution:
            execution.stage("analyze", total_units=1, unit_type="problem")
            with factory() as session:
                job = session.get(Job, job_id)
                detail = json.loads(job.detail_json or "{}")
                snapshot = AiSnapshot.from_value(detail["snapshot"])
                paths = detail.get("update_paths") or snapshot.update_paths
                attempt = preflight_ai_attempt(session, job.problem_id, snapshot, paths)
                # This does not substitute newer field versions into the snapshot.
                assert_run_current(session, job_id, execution.run_id)
                detail["preflight_result"] = attempt.as_dict()
                if not attempt.should_call:
                    detail["candidate_result"] = {"applied": [], "skipped": [i.as_dict() for i in attempt.skipped],
                                                  "conflicts": [i.as_dict() for i in attempt.conflicts], "unmatched_parts": []}
                    job.detail_json = json.dumps(detail, ensure_ascii=False)
                    session.commit()
                    skip = True
                else:
                    skip = False
                    basis = attempt.snapshot.input_basis
                    profile = _profile_for_basis(basis)
                    from ..ai_config import generation_config

                    cfg = generation_config(session, basis)
                    problem = session.get(Problem, job.problem_id)
                    image_ids = [row.id for row in session.query(ProblemImage).filter(
                        ProblemImage.problem_id == problem.id).order_by(ProblemImage.sort_order, ProblemImage.id)]
                    if image_ids != basis.get("image_ids"):
                        raise WorkflowError(409, "image_basis_conflict", "原题配图已变化，未调用模型")
                    images = _load_problem_images(session, problem)
                    # Use the original canonical frozen stem, not stale extraction meta.
                    from types import SimpleNamespace

                    user = _build_analysis_prompt(profile, SimpleNamespace(stem_latex=basis["stem_latex"]), len(images))
                    vlm = (vlm_factory or ExamVLM)(session, usage_session=session,
                        job_id=job_id, problem_id=job.problem_id, document_id=job.document_id,
                        operation_id=execution.operation_id, run_id=execution.run_id,
                        prompt_version=basis["prompt_version"], config=cfg)
                    job.detail_json = json.dumps(detail, ensure_ascii=False)
                    problem_id = job.problem_id
                    session.commit()
            # No business Session or write transaction spans paid HTTP/audit writes.
            if skip:
                execution.progress(skipped_units=1)
                execution.event("生成范围已锁定或过期，未调用模型", code="generation_preflight_skipped", level="warning")
                execution.finish("partial_failed", error="生成范围已锁定或过期，未调用模型")
                return
            if execution.reuse_only or detail.get("reused_responses"):
                # Never turn a response-only recovery into a new paid HTTP call.
                raise InterruptedException("该任务有已保存响应，未自动重发；请在校验台复核候选")
            with execution.capture_request(subject=basis["subject"]):
                payload = vlm.complete_json(profile["analysis_system"], user, scene="exam_analysis",
                                            images=images, timeout=SOLUTION_TIMEOUT)
            save_run_result(job_id, execution.run_id, {"payload": payload, "snapshot": snapshot.as_dict(),
                "request_ids": sorted(execution.request_ids), "call_ids": sorted(execution.call_ids), "application_status": "pending"})
            execution.check_control()
            execution.stage("apply")
            with factory() as session:
                result = apply_ai_candidate(session, problem_id, payload, attempt.snapshot, attempt.update_paths,
                    operation_id=execution.operation_id, job_id=job_id,
                    call_id=next(iter(execution.call_ids), None))
                job = assert_run_current(session, job_id, execution.run_id)
                status, application_status, error = _candidate_outcome(result)
                detail = json.loads(job.detail_json or "{}")
                detail.update(candidate_result=result.as_dict(), application_status=application_status,
                              request_ids=sorted(execution.request_ids), call_ids=sorted(execution.call_ids))
                job.detail_json = json.dumps(detail, ensure_ascii=False)
                session.commit()
                committed = True
            save_run_result(job_id, execution.run_id, {"payload": payload, "snapshot": snapshot.as_dict(),
                "result": result.as_dict(), "status": status, "application_status": application_status,
                "request_ids": sorted(execution.request_ids), "call_ids": sorted(execution.call_ids)})
            # Only a completed business commit may be reported as applied.
            execution.mark_business(sorted(execution.call_ids), "succeeded" if status == "succeeded" else "failed",
                                    application_status=application_status, error=error)
            execution.settle_failed_attempts()
            execution.progress(succeeded_units=1 if status == "succeeded" else 0,
                               failed_units=0 if status == "succeeded" else 1)
            execution.finish(status, error=error)
    except runtime.StaleRun:
        logger.info("stale generation run ignored job=%s run=%s", job_id, execution.run_id)
    except (CancelledException, InterruptedException) as exc:
        status = "cancelled" if isinstance(exc, CancelledException) else "interrupted"
        _finish_generation_error(execution, status, "处理已安全停止，原响应保留；已提交的字段不会回滚" if committed else str(exc), committed)
    except InvalidPatch as exc:
        # The admission snapshot is not a reliable B1 version snapshot: no model
        # was called and no field changed. Keep the durable job queued for a real
        # guarded retry instead of burning it as a terminal failure.
        logger.warning("generation admission snapshot incomplete job=%s run=%s: %s", job_id, execution.run_id, exc)
        if not committed:
            try:
                runtime.release_to_queued(job_id, run_id=execution.run_id,
                                          error=f"{exc}；未调用模型，请在校验台重新发起生成",
                                          session_factory=factory)
            except runtime.InvalidTransition:
                pass
        else:
            _finish_generation_error(execution, "interrupted", str(exc), committed)
    except Exception as exc:
        logger.exception("generation failed job=%s run=%s", job_id, execution.run_id)
        message = exc.detail["detail"] if isinstance(exc, WorkflowError) else "生成处理失败；已收到响应保留，请查看受控请求详情后重试"
        _finish_generation_error(execution, "interrupted" if committed else "failed", message, committed)
    finally:
        execution.stop_heartbeat()
        with _LOCK:
            _CANCELLED.discard(job_id)


def _finish_generation_error(execution, status: str, error: str, committed: bool) -> None:
    try:
        if not committed:
            execution.mark_business(sorted(execution.call_ids), "skipped" if status == "cancelled" else "failed",
                                    application_status="candidate_saved", error=error)
        execution.settle_failed_attempts()
        execution.finish(status, error=error)
    except runtime.InvalidTransition:
        pass  # Never overwrite a newer run or an already committed terminal fact.


def _save_analysis(session: Session, problem: Problem, payload: dict) -> None:
    raise RuntimeError("AI 结果只能通过 B1 apply_ai_candidate 的版本/Lock 守卫应用")


def resume_pending_analysis() -> None:
    """Do not reset running analysis to queued or automatically resend HTTP."""
    global _RESUME_DONE
    with _LOCK:
        if _RESUME_DONE:
            return
        _RESUME_DONE = True
    from ..ingest.recovery import recover_jobs

    recover_jobs({"analyze_problem"}, session_factory=SessionLocal)
