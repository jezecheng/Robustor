"""HTTP admission/control adapters. Worker transport is B2; draft/Lock guards are B1.

Every mutation uses a fresh short transaction. The B2 primitives are called only
after that transaction commits. No HTTP model call, private queue inspection,
caller-business commit, deletion, or version rebasing happens here.
"""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AiOperation, AiUsageLog, Document, Job, JobRun
from ..observability.redaction import redact, redact_text
from ..observability.session import independent_factory
from ..observability.time import db_utc, utcnow
from ..schemas import TaskRetryIn
from . import runtime
from .state import ACTIVE, TERMINAL, execution_status


def error(status: int, code: str, detail: str, **context: Any) -> HTTPException:
    return HTTPException(status, detail={"code": code, "detail": detail, **context})


def _workflow():
    try:
        from .. import workflow
        # Resolve lazy exports now, before creating any operation/files.
        workflow.ensure_draft
        workflow.ensure_problem_draft
        workflow.preflight_ai_attempt
        return workflow
    except (ImportError, AttributeError) as exc:
        raise error(503, "workflow_guard_unavailable", "草稿/版本/Lock 守卫尚未接线，未创建重试任务") from exc


def _worker():
    try:
        from ..ingest import dispatcher
        return dispatcher
    except ImportError as exc:
        raise error(503, "worker_pool_unavailable", "安全任务派发器尚未接线") from exc


def install_pool_controllers() -> None:
    """Connect the actual two pools to guarded controllers, not raw primitives."""
    from ..db import SessionLocal

    def cancel_job(job_id: str):
        with SessionLocal() as session:
            cancel(session, job_id)

    def retry_job(job_id: str, *, confirmed_uncertain=False, failed_units_only=True,
                  client_idempotency_key=None, created_by=None):
        with SessionLocal() as session:
            return retry(session, job_id, TaskRetryIn(acknowledge_possible_charge=confirmed_uncertain,
                failed_units_only=failed_units_only, client_idempotency_key=client_idempotency_key), actor_id=created_by)

    _worker().install_pool_adapters(cancel_controller=cancel_job, retry_controller=retry_job)


def _detail(job: Job) -> dict[str, Any]:
    try:
        value = json.loads(job.detail_json or "{}")
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _live_tree(session: Session, job_id: str) -> list[Job]:
    tree = select(Job.id.label("id")).where(Job.id == job_id).cte(recursive=True)
    tree = tree.union(select(Job.id).join(tree, Job.parent_job_id == tree.c.id))
    return session.query(Job).filter(Job.id.in_(select(tree.c.id))).order_by(Job.created_at, Job.id).all()


def _run(session: Session, job: Job) -> JobRun | None:
    return session.get(JobRun, job.current_run_id) if job.current_run_id else None


def _known_count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def queue_snapshot(session: Session) -> list[dict[str, Any]]:
    """Normalize only B2's public snapshots; absent FIFO/IDs stay unknown.

    Counts are physical pool facts. ID-list mismatch disables scheduling instead
    of filling fake tasks or sorting database created_at as a pretend FIFO.
    """
    try:
        raw_pools = _worker().queue_snapshot()
    except Exception:
        return []
    result = []
    for raw in raw_pools:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("kind") or raw.get("name") or "")
        capacity = _known_count(raw.get("capacity"))
        queued_count = _known_count(raw.get("queued"))
        running_count = _known_count(raw.get("running"))
        ids_known = isinstance(raw.get("queued_job_ids"), (list, tuple)) and isinstance(raw.get("running_job_ids"), (list, tuple))
        queued = list(dict.fromkeys(raw.get("queued_job_ids", []))) if ids_known else []
        running = list(dict.fromkeys(raw.get("running_job_ids", []))) if ids_known else []
        if ids_known and not all(isinstance(value, str) and value for value in (*queued, *running)):
            ids_known = False
            queued = running = []
        if ids_known:
            coordinators = {job.id for job in session.query(Job).filter(
                Job.id.in_(set(queued) | set(running)), Job.job_kind == "analyze").all()}
            original_queued, original_running = len(queued), len(running)
            queued = [identity for identity in queued if identity not in coordinators]
            running = [identity for identity in running if identity not in coordinators]
            if queued_count in (None, original_queued):
                queued_count = len(queued)
            if running_count in (None, original_running):
                running_count = len(running)
            ids_known = queued_count == len(queued) and running_count == len(running) and not set(queued) & set(running)
            if not ids_known:
                queued = running = []
        if not name or capacity is None:
            continue  # M0's non-null capacity DTO must never invent a zero.
        result.append({"name": name, "capacity": capacity, "queued_count": queued_count,
                       "running_count": running_count, "queued_job_ids": queued, "running_job_ids": running,
                       "worker_alive": raw.get("worker_alive"), "stopping": raw.get("stopping"),
                       "available": ids_known and not raw.get("stopping", False),
                       "order_known": ids_known, "counts_known": queued_count is not None and running_count is not None})
    return result


def cancel(session: Session, job_id: str) -> None:
    """Persist every active live target atomically, then propagate via B2."""
    worker = _worker()
    factory = independent_factory(session)
    timestamp = utcnow()
    signalled = []
    with runtime._transaction(factory) as current:
        root = current.get(Job, job_id)
        if root is None:
            raise error(404, "task_not_found", "任务不存在")
        if root.job_kind not in ("ingest", "analyze", "analyze_problem", "answer_recognize", "answer_verify") and execution_status(root.status) in ACTIVE:
            raise error(409, "unsupported_task_kind", "该类型任务的安全取消处理器尚未接线")
        for job in _live_tree(current, job_id):
            if execution_status(job.status) not in ACTIVE:
                continue
            run = _run(current, job)
            if run is not None:
                run.status = "cancel_requested"
                runtime._sync_job(job, run, timestamp)
            else:
                # Legacy intent is a fact; it is not a fabricated historical run.
                job.status = "cancel_requested"
                job.updated_at = db_utc(timestamp)
            entry = runtime._event_in_session(current, job.id, "收到取消请求，等待安全检查点", level="warning",
                                               code="cancel_requested", run_id=run.id if run else None, now=timestamp)
            entry.operation_id = job.operation_id
            signalled.append(job.id)
        current.flush()
        for identity in signalled:
            runtime._refresh_ancestors(current, current.get(Job, identity), timestamp)
    # Commit happened before B2 can see/propagate the intent. False is not success.
    # B2 analyze-parent propagation already walks its children. Avoid double signals.
    to_signal = [job_id] if job_id in signalled and root.job_kind == "analyze" else signalled
    for identity in to_signal:
        try:
            accepted = worker.cancel_task(identity)
        except (ValueError, RuntimeError):
            accepted = False
        if not accepted:
            _dispatch_event(factory, identity, "取消意图已保存，队列传播尚未确认", "cancel_dispatch_deferred")


def _dispatch_event(factory, job_id: str, message: str, code: str) -> None:
    try:
        runtime.event(job_id, message, code=code, level="warning", session_factory=factory)
    except runtime.InvalidTransition:
        # Hidden/legacy jobs may have no current run; do not create one for a log.
        pass


def _possible_charge(session: Session, job: Job) -> bool:
    run = _run(session, job)
    if execution_status(job.status) == "interrupted":
        return True
    query = session.query(AiUsageLog).filter(AiUsageLog.job_id == job.id)
    if run:
        query = query.filter(AiUsageLog.operation_id == run.operation_id)
    for request in query.all():
        if request.record_kind != "http_attempt":
            return True  # Legacy logical retries cannot prove an external finish.
        payload = (request.response_snapshot_json or {}).get("payload") or {}
        if request.request_finished_at is None or payload.get("external_outcome") == "unknown":
            return True
    return False


def _retry_paths(job: Job, snapshot: dict[str, Any]) -> list[str]:
    paths = snapshot.get("update_paths")
    if not isinstance(paths, (list, tuple)) or not paths or not all(isinstance(path, str) for path in paths):
        raise error(409, "retry_snapshot_missing", "旧任务缺少原生成范围/版本快照，请在校验台发起新的明确生成")
    detail = _detail(job)
    # When a partial candidate receipt exists, retry its unapplied paths only.
    result = detail.get("candidate_result") or detail.get("merge_result")
    if isinstance(result, dict) and result.get("applied"):
        issues = [entry.get("path") for key in ("conflicts", "skipped") for entry in result.get(key, []) if isinstance(entry, dict)]
        return [path for path in paths if path in issues]
    return list(paths)


def _reuse_ids(session: Session, job: Job) -> list[dict[str, str]]:
    from ..observability.attempts import reusable_response
    from ..observability.debug import DebugStore
    from ..exam.vlm import _parse_lenient

    rows = session.query(AiUsageLog).filter(AiUsageLog.job_id == job.id, AiUsageLog.record_kind == "http_attempt").order_by(AiUsageLog.request_started_at.desc(), AiUsageLog.id.desc()).all()
    result = []
    for row in rows:
        body = reusable_response(row.id)
        if not row.call_id or body is None:
            continue
        try:
            stored = DebugStore().read(row.id).get("response") or {}
            if not 200 <= int(stored.get("http_status", 0)) < 300:
                continue
            _parse_lenient(body["choices"][0]["message"]["content"])
        except (ValueError, TypeError, KeyError, IndexError, OSError, RuntimeError):
            continue
        result.append({"request_id": row.id, "call_id": row.call_id,
                       "audit_gap": row.request_finished_at is None or row.status in ("unknown", "interrupted", "started")})
    return result


def _clone_ingest_payload(source: Job, target: Job, document: Document) -> None:
    """Reference the same original and copy only reusable unit checkpoints."""
    from ..ingest.checkpoints import read_checkpoint, write_checkpoint
    from ..ingest.payload import payload_dir, read_meta, save_payload_reference, update_meta

    if not document.original_file_path:
        raise error(409, "retry_source_missing", "旧任务缺少持久原文件关系，请先通过受控恢复/上传流程处理")
    original = read_meta(source.id)
    try:
        save_payload_reference(target.id, original_file_path=document.original_file_path,
                               source_name=original.get("source_name") or document.source_name,
                               subject=original.get("subject") or document.subject, mode=original.get("mode") or document.import_mode,
                               extra={"document_id": document.id, "operation_id": target.operation_id,
                                      "source_job_id": document.source_ingest_job_id or source.id,
                                      "retry_of_job_id": source.id, "failed_units_only": True})
        checkpoints = payload_dir(source.id) / "checkpoints"
        reused = []
        if checkpoints.is_dir() and not checkpoints.is_symlink():
            for path in sorted(checkpoints.glob("*.json")):
                if path.is_symlink() or path.stat().st_size > 2 * 1024 * 1024:
                    continue
                unit = path.stem
                if not unit.startswith(("extract-", "render-", "clean-")):
                    continue
                value = read_checkpoint(source.id, unit)
                reusable = value.get("status") == "succeeded" if unit.startswith("extract-") else bool(value)
                if reusable:
                    write_checkpoint(target.id, unit, value)
                    reused.append(unit)
        update_meta(target.id, {"reused_checkpoint_units": reused})
    except (OSError, ValueError) as exc:
        raise error(503, "retry_source_unavailable", "重试原文件/成功单元暂不可用，未派发任务") from exc


def retry(session: Session, job_id: str, body: TaskRetryIn, *, actor_id: str) -> str:
    """Original snapshots survive retry. New versions never erase manual edits."""
    if not body.failed_units_only:
        raise error(422, "failed_units_only", "首版仅重试失败/未完成单元，不重复成功单元")
    guards, worker = _workflow(), _worker()
    factory = independent_factory(session)
    target_id = None
    with runtime._transaction(factory) as current:
        root = current.get(Job, job_id)
        if root is None:
            raise error(404, "task_not_found", "任务不存在")
        if not root.document_id:
            raise error(409, "retry_document_missing", "任务缺少稳定试卷关系，不能绕过草稿守卫重试")
        document = guards.ensure_draft(current, root.document_id)
        options = {"failed_units_only": True, "acknowledge_possible_charge": body.acknowledge_possible_charge}
        receipt = current.query(AiOperation).filter(AiOperation.created_by == actor_id,
                    AiOperation.client_idempotency_key == body.client_idempotency_key).first() if body.client_idempotency_key else None
        if receipt:
            if receipt.kind != "retry" or receipt.retry_of_job_id != root.id or receipt.detail_json.get("retry_options") != options:
                raise error(409, "idempotency_conflict", "该幂等键已用于不同重试范围")
            target_id = receipt.detail_json.get("root_job_id")
            if not target_id or current.get(Job, target_id) is None:
                raise error(409, "retry_receipt_incomplete", "重试回执不完整，未创建重复任务")
        else:
            tree = _live_tree(current, root.id)
            if any(((_run(current, job).work_units or {}).get("execution_mode") in ("fixture_replay", "qa_replay", "context_fixture")
                    or (_run(current, job).work_units or {}).get("fixture_replay")) for job in tree if _run(current, job)):
                raise error(409, "fixture_not_retryable", "私有 fixture 回放不是收费任务，不能作为真实 Provider 重试")
            if any(execution_status(job.status) in ACTIVE for job in tree):
                raise error(409, "task_not_retryable", "任务或子任务仍在活动中，不能重试")
            if execution_status(root.status) == "succeeded":
                raise error(409, "task_not_retryable", "已成功任务不能重复重试")
            parents = {job.parent_job_id for job in tree if job.parent_job_id}
            failed = [job for job in tree if job.id not in parents and execution_status(job.status) != "succeeded"]
            if not failed:
                raise error(409, "no_failed_units", "没有失败/未完成单元需要重试")
            if any(_possible_charge(current, job) for job in failed) and not body.acknowledge_possible_charge:
                raise error(409, "possible_charge_requires_acknowledgement", "上次请求结果不确定，可能已收费；请明确确认后重试")
            source_operation = current.get(AiOperation, root.operation_id) if root.operation_id else None
            if source_operation is None:
                raise error(409, "retry_operation_missing", "旧任务缺少操作依据，请通过校验台发起明确的新操作")
            root_operation_id = source_operation.root_operation_id or source_operation.id
            snapshots, update_paths, skipped = {}, {}, []
            if root.job_kind in ("analyze", "analyze_problem"):
                for source in failed:
                    if not source.problem_id or source.document_id != document.id:
                        raise error(409, "retry_snapshot_missing", "生成任务缺少稳定题目关系")
                    snapshot = deepcopy(_detail(source).get("snapshot"))
                    if not isinstance(snapshot, dict):
                        raise error(409, "retry_snapshot_missing", "旧任务缺少原输入/版本快照，请在校验台发起新生成")
                    paths = _retry_paths(source, snapshot)
                    if not paths:
                        skipped.append({"problem_id": source.problem_id, "code": "no_failed_paths"})
                        continue
                    guards.ensure_problem_draft(current, source.problem_id)
                    attempt = guards.preflight_ai_attempt(current, source.problem_id, snapshot, paths)
                    if not attempt.should_call:
                        skipped.append({"problem_id": source.problem_id, "code": "retry_basis_conflict",
                                        "result": attempt.as_dict()})
                        continue
                    # Serialize B1's ORIGINAL queue basis, never build a new snapshot.
                    snapshots[source.problem_id] = attempt.snapshot.as_dict()
                    update_paths[source.problem_id] = list(attempt.update_paths)
                if not snapshots:
                    raise error(409, "retry_basis_conflict", "原输入已因内容、锁或手工编辑变化失效；未派发，需在校验台明确新生成", skipped=redact(skipped))
            elif root.job_kind == "ingest":
                from ..workflow.guards import ensure_no_active_writes

                ensure_no_active_writes(current, document.id)
            else:
                raise error(409, "unsupported_task_kind", "该任务类型的安全重试接线尚未提供")
            operation = runtime.create_operation(current, kind="retry", created_by=actor_id,
                display_name=document.source_name, idempotency_key=body.client_idempotency_key,
                root_operation_id=root_operation_id, retry_of_operation_id=source_operation.id, retry_of_job_id=root.id,
                object_snapshot={"documents": [{"document_id": document.id, "source_name": document.source_name, "subject": document.subject}],
                                 "update_paths": sorted({path for paths in update_paths.values() for path in paths})})
            if root.job_kind in ("analyze", "analyze_problem"):
                from ..exam.analysis_queue import create_generation_jobs

                target_id = create_generation_jobs(current, document.id, list(snapshots), document.source_name,
                                                   operation_id=operation.id, snapshots=snapshots)
                target = current.get(Job, target_id)
                target.retry_of_job_id = root.id
                runtime.enqueue(current, target, operation_id=operation.id, pool="analysis", unit_type="problem", total_units=len(snapshots), subject=document.subject)
                source_by_problem = {job.problem_id: job for job in failed}
                for child in current.query(Job).filter(Job.parent_job_id == target_id).all():
                    source = source_by_problem[child.problem_id]
                    basis = snapshots[child.problem_id].get("input_basis") or {}
                    child.retry_of_job_id = source.id
                    detail = _detail(child)
                    detail.update(update_paths=update_paths[child.problem_id], reused_responses=_reuse_ids(current, source),
                                  retry_source_run_id=source.current_run_id)
                    child.detail_json = json.dumps(detail, ensure_ascii=False)
                    runtime.enqueue(current, child, operation_id=operation.id, pool="analysis", unit_type="problem", total_units=1,
                        scene="exam_analysis", provider_id=basis.get("provider_id"), provider_name=basis.get("provider_name"),
                        model=basis.get("model"), subject=basis.get("subject") or document.subject)
                    child_run = _run(current, child)
                    if detail["reused_responses"]:
                        child_run.work_units = {**child_run.work_units, "execution_mode": "reuse_only", "history_eligible": False}
            else:
                target = Job(document_id=document.id, job_kind="ingest", stage="queued", retry_of_job_id=root.id,
                             detail_json=json.dumps({"type": "ingest", "source_name": document.source_name,
                                                     "retry_source_run_id": root.current_run_id, "failed_units_only": True}, ensure_ascii=False))
                run = runtime.enqueue(current, target, operation_id=operation.id, pool="ingest", unit_type="page",
                                      total_units=root.work_units_total, scene="exam_extract", subject=document.subject)
                target_id = target.id
                from ..ingest.payload import payload_dir

                target.payload_path = str(payload_dir(target.id))
                _clone_ingest_payload(root, target, document)
            operation.detail_json = {"root_job_id": target_id, "retry_options": options, "skipped": skipped,
                                     "retry_source_run_id": root.current_run_id}
    # No guard is held over B2 transport; this never calls a model itself.
    try:
        dispatched = worker.retry_task(target_id)
    except (ValueError, RuntimeError):
        dispatched = False
    if not dispatched:
        _dispatch_event(factory, target_id, "重试任务已持久排队，实际派发尚未确认", "retry_dispatch_deferred")
    return target_id
