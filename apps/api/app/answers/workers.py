"""B2-installed, synchronous answer handlers using B3's real JobRun/audit hooks.

There is no separate executor or pool. B2 supplies the shared run claim and
long-call heartbeat adapter; ExamVLM alone owns audited HTTP retries.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import DATA_DIR
from ..models import AiOperation, AiUsageLog, AnswerEvidence, AnswerRecognition, AnswerVerification, Job, new_id, utcnow
from ..ingest.execution import assert_run_current, claim_execution
from ..ingest.control import CancelledException, InterruptedException
from .candidates import normalize_candidates
from .dependencies import instrumented_vlm, runtime_api, workflow_api
from .errors import AnswerError
from .images import read_original, validate_image, validate_image_batch
from .prompts import (
    RECOGNITION_SCENE, RECOGNITION_SYSTEM, RECOGNITION_VERSION,
    VERIFICATION_SCENE, VERIFICATION_SYSTEM, VERIFICATION_VERSION,
    recognition_user, verification_user,
)
from .registry import RECOGNIZE_KIND, VERIFY_KIND
from .service import basis_from_entry, current_verification_basis, provider_basis
from .verification import normalize_opinions, verification_is_stale


class WorkerStopped(Exception):
    def __init__(self, status: str, detail: str):
        super().__init__(detail)
        self.status = status


@dataclass
class Context:
    job_id: str
    run_id: str
    operation_id: str
    record_id: str
    kind: str
    session_factory: Callable[[], Session]
    runtime: Any
    wf: Any
    stop_event: Any
    data_dir: Path
    vlm_factory: Any
    debug_store: Any
    execution: Any
    reused_call_ids: set[str] = field(default_factory=set)
    last_target_key: str | None = None


def _factory(factory=None):
    if factory is not None:
        return factory
    from ..db import SessionLocal

    return SessionLocal


def _safe_error(error: Exception) -> str:
    from ..observability.redaction import redact_text

    value = error.detail if isinstance(error, AnswerError) else getattr(error, "detail", str(error))
    if isinstance(value, Mapping):
        value = value.get("detail", "答案任务失败")
    return redact_text(str(value))[:500]


def _check(ctx: Context) -> None:
    # Candidate/opinion receipts are not canonical answers. A returned response
    # may be safely retained with an audit-gap warning, but the next paid capture
    # still uses the shared adapter's strict pre-send check.
    try:
        ctx.execution.check_control(allow_audit_gap=True)
    except CancelledException as exc:
        raise WorkerStopped("cancelled", str(exc)) from exc
    except InterruptedException as exc:
        raise WorkerStopped("interrupted", str(exc)) from exc
    with ctx.session_factory() as session:
        job = session.get(Job, ctx.job_id)
        if job is None or job.current_run_id != ctx.run_id:
            raise WorkerStopped("interrupted", "任务执行轮次已变化，旧结果未写入")
        if job.status in {"cancel_requested", "cancelled"}:
            raise WorkerStopped("cancelled", "老师取消了答案任务，未继续调用模型")
        if job.status != "running":
            raise WorkerStopped("interrupted", "任务已不在执行状态，未继续调用模型")
    if ctx.stop_event is not None and ctx.stop_event.is_set():
        raise WorkerStopped("interrupted", "统一任务池正在停止，未继续调用模型")


def _refresh_job_record(session: Session, ctx: Context):
    job = session.get(Job, ctx.job_id, populate_existing=True)
    if job is None or job.current_run_id != ctx.run_id or job.status not in {"running", "cancel_requested"}:
        raise WorkerStopped("interrupted", "执行轮次已变化，未保存旧结果")
    # Lock the same Document BEFORE refreshing the receipt. Otherwise a concurrent
    # B1 invalidation could be overwritten by an identity-map is_stale=False.
    ctx.wf.ensure_draft(session, job.document_id)
    job = assert_run_current(session, ctx.job_id, ctx.run_id)
    model = AnswerRecognition if ctx.kind == RECOGNIZE_KIND else AnswerVerification
    record = session.get(model, ctx.record_id, populate_existing=True)
    if record is None or record.job_id != job.id or record.operation_id != ctx.operation_id:
        raise AnswerError(409, "answer_job_receipt_mismatch", "答案任务与业务回执不一致")
    return job, record


def _adopt_record(session: Session, job: Job, kind: str, wf) -> str:
    detail = json.loads(job.detail_json or "{}")
    key = "recognition_id" if kind == RECOGNIZE_KIND else "verification_id"
    model = AnswerRecognition if kind == RECOGNIZE_KIND else AnswerVerification
    old = session.get(model, detail.get(key))
    if old is None or old.job_id != job.id or old.document_id != job.document_id:
        raise AnswerError(409, "answer_job_receipt_mismatch", "答案任务缺少有效业务回执")
    wf.ensure_draft(session, old.document_id)
    old = session.get(model, old.id, populate_existing=True)
    if old.operation_id == job.operation_id:
        old.started_at = old.started_at or utcnow()
        old.error = None
        if kind == RECOGNIZE_KIND:
            old.status = "succeeded" if old.input_snapshot_json.get("response_saved") else "running"
        else:
            old.status = "running"
        session.flush()
        return old.id
    # A B3-admitted manual retry is a new opinion/candidate history record. Reuse
    # completed units; never erase the old Operation or overwrite its receipt.
    operation = session.get(AiOperation, job.operation_id)
    actor_id = operation.created_by if operation and operation.created_by else old.created_by
    if kind == RECOGNIZE_KIND:
        snapshot = deepcopy(old.input_snapshot_json)
        snapshot["retry_of_recognition_id"] = old.id
        row = AnswerRecognition(id=new_id(), operation_id=job.operation_id, job_id=job.id,
            document_id=old.document_id, problem_id=old.problem_id, part_id=old.part_id,
            source=old.source, content_revision=old.content_revision, expected_revision=old.expected_revision,
            input_snapshot_json=snapshot, candidates_json=deepcopy(old.candidates_json),
            notes=old.notes, status="succeeded" if old.input_snapshot_json.get("response_saved") else "running",
            created_by=actor_id, started_at=utcnow())
    else:
        snapshot = deepcopy(old.input_snapshot_json)
        snapshot["previous_failed_targets"] = snapshot.get("failed_targets", [])
        snapshot["failed_targets"] = []
        snapshot["retry_of_verification_id"] = old.id
        row = AnswerVerification(id=new_id(), operation_id=job.operation_id, job_id=job.id,
            document_id=old.document_id, problem_id=old.problem_id, part_id=old.part_id,
            content_revision=old.content_revision, answer_revision=old.answer_revision,
            answer_field_versions_json=deepcopy(old.answer_field_versions_json),
            input_snapshot_json=snapshot, opinions_json=deepcopy(old.opinions_json),
            summary=old.summary, status="running", is_stale=old.is_stale,
            created_by=actor_id, started_at=utcnow())
    session.add(row)
    detail.setdefault("answer_receipt_history", []).append(old.id)
    detail[key] = row.id
    job.detail_json = json.dumps(detail)
    session.flush()
    return row.id


def _claim(job_id: str, kind: str, *, run_id=None, session_factory=None, stop_event=None,
           data_dir=DATA_DIR, vlm_factory=None, debug_store=None) -> Context | None:
    factory = _factory(session_factory)
    runtime, wf = runtime_api(), workflow_api()
    with factory() as session:
        job = session.get(Job, job_id)
        if job is None or job.job_kind != kind or not job.current_run_id:
            return None
        if run_id is not None and job.current_run_id != run_id:
            return None  # A stale transport token cannot adopt a newer execution.
        run_id = job.current_run_id
        if job.status not in {"queued", "cancel_requested"}:
            return None  # Duplicate dispatch never claims or retries a running call.
    execution = claim_execution(job_id, run_id=run_id, session_factory=factory, stop_event=stop_event)
    if execution is None:
        with factory() as session:
            job = session.get(Job, job_id)
            if job and job.current_run_id == run_id and job.status in {"cancelled", "interrupted", "failed"}:
                model = AnswerRecognition if kind == RECOGNIZE_KIND else AnswerVerification
                key = "recognition_id" if kind == RECOGNIZE_KIND else "verification_id"
                row = session.get(model, json.loads(job.detail_json or "{}").get(key))
                if row:
                    row.status = job.status if kind == RECOGNIZE_KIND else "not_requested" if job.status == "cancelled" else "failed"
                    row.error, row.finished_at = job.error, job.finished_at
                    session.commit()
        return None
    claimed = execution.snapshot
    from ..observability.debug import DebugStore

    ctx = Context(job_id, run_id, claimed["operation_id"], "", kind, factory, runtime, wf,
                  stop_event, Path(data_dir), vlm_factory, debug_store or DebugStore(), execution)
    try:
        with factory() as session:
            job = session.get(Job, job_id, populate_existing=True)
            key = "recognition_id" if kind == RECOGNIZE_KIND else "verification_id"
            ctx.record_id = json.loads(job.detail_json or "{}").get(key, "")
            ctx.record_id = _adopt_record(session, job, kind, wf)
            session.commit()
        _check(ctx)
    except Exception as error:
        _fail(ctx, error)
        return None
    return ctx


def _make_vlm(ctx: Context, snapshot: dict[str, Any], version: str):
    if snapshot.get("prompt_version") != version:
        raise AnswerError(409, "answer_prompt_version_changed", "答案任务 Prompt 版本已变化，请创建新的明确请求")
    from ..ai_config import effective
    from ..observability.attempts import SessionAttemptStore

    cls = ctx.vlm_factory or instrumented_vlm()
    with ctx.session_factory() as session:
        config = effective(session)
        queued = snapshot.get("provider", {})
        current = provider_basis(config)
        if any(current.get(key) != queued.get(key) for key in ("provider_id", "model", "endpoint_hash")):
            raise AnswerError(409, "answer_model_changed", "排队后模型或接口配置已变化，未调用不同模型/地址")
        job = session.get(Job, ctx.job_id)
        vlm = cls(session, job_id=ctx.job_id, document_id=job.document_id, operation_id=ctx.operation_id,
            problem_id=job.problem_id, run_id=ctx.run_id, prompt_version=version,
            audit_store=SessionAttemptStore(ctx.session_factory), debug_store=ctx.debug_store)
        # The real wrapper reads config itself. Check again after construction so
        # a concurrent provider switch cannot silently alter this queued request.
        if ctx.vlm_factory is None or all(hasattr(vlm, key) for key in ("provider_id", "model", "base_url")):
            observed = provider_basis({"provider_id": vlm.provider_id, "model": vlm.model, "base_url": vlm.base_url})
            if any(observed.get(key) != queued.get(key) for key in ("provider_id", "model", "endpoint_hash")):
                raise AnswerError(409, "answer_model_changed", "创建模型调用时配置已变化，未发送请求")
        return vlm


def _images(ctx: Context, manifest: Sequence[dict[str, Any]]) -> list[tuple[str, bytes]]:
    safe = []
    with ctx.session_factory() as session:
        job = session.get(Job, ctx.job_id)
        for item in manifest:
            row = session.get(AnswerEvidence, item["id"])
            if row is None or row.document_id != job.document_id or not row.recognition_id or not item.get("sha256"):
                raise AnswerError(409, "answer_evidence_unavailable", "答案任务的原图证据缺失或归属变化")
            suffix = Path(row.image_path).suffix.lower()
            expected = f"private/answers/{row.recognition_id}/{row.id}{suffix}"
            if row.image_path != expected or row.sha256 != item["sha256"] or row.mime_type != item["mime_type"]:
                raise AnswerError(409, "answer_evidence_changed", "答案原图证据元信息已变化")
            data = read_original(ctx.data_dir, row.recognition_id, row.id, suffix, sha256=item["sha256"])
            image = validate_image(data, row.mime_type, source_name=row.source_name)
            if (image.width, image.height) != (item["width"], item["height"]):
                raise AnswerError(409, "answer_evidence_changed", "答案原图尺寸已变化")
            safe.append(image)
    if safe:
        validate_image_batch(safe)
    return [(image.mime_type, image.data) for image in safe]


def _mark(ctx: Context, attempts: Sequence[Any], status: str, application: str, *, error: str | None = None) -> None:
    from ..observability.attempts import mark_call_business

    call_ids = {attempt.call_id for attempt in attempts} | ctx.reused_call_ids
    ctx.reused_call_ids.clear()
    for call_id in call_ids:
        try:
            mark_call_business(call_id, status, application_status=application, error=error, session_factory=ctx.session_factory)
        except Exception:
            ctx.runtime.event(ctx.job_id, "业务结果已保存，但请求审计闭合存在缺口；不会重发模型请求", level="warning",
                code="answer_audit_gap", run_id=ctx.run_id, session_factory=ctx.session_factory)
    for attempt in attempts:
        if attempt.fields.get("status") == "failed":
            attempt.mark_business("failed", application_status="http_or_parse_failed")
    if any(attempt.audit_incomplete for attempt in attempts):
        ctx.runtime.event(ctx.job_id, "模型返回已保存，部分 HTTP 尝试记录不完整，用量保持未知", level="warning",
            code="answer_audit_gap", run_id=ctx.run_id, session_factory=ctx.session_factory)


def _fail(ctx: Context, error: Exception, attempts: Sequence[Any] = ()) -> None:
    status = error.status if isinstance(error, WorkerStopped) else "cancelled" if isinstance(error, CancelledException) else "interrupted" if isinstance(error, InterruptedException) else "failed"
    message = _safe_error(error)
    saved_application = None
    with ctx.session_factory() as session:
        job = session.get(Job, ctx.job_id)
        if job is None or job.current_run_id != ctx.run_id:
            return  # An old worker must not terminate the new run or its receipt.
        model = AnswerRecognition if ctx.kind == RECOGNIZE_KIND else AnswerVerification
        row = session.get(model, ctx.record_id) if ctx.record_id else None
        if row:
            if ctx.kind == RECOGNIZE_KIND and row.input_snapshot_json.get("response_saved"):
                saved_application = "candidate_saved"
            elif ctx.kind == VERIFY_KIND and ctx.last_target_key in row.input_snapshot_json.get("completed_targets", []):
                saved_application = "opinions_saved"
            row.error, row.finished_at = message, utcnow()
            row.status = status if ctx.kind == RECOGNIZE_KIND else "not_requested" if status == "cancelled" else "failed"
        session.commit()
    # Task-finalization failure/cancellation cannot retroactively say a committed
    # candidate/opinion was never saved. HTTP/parse/application/Job are separate.
    _mark(ctx, attempts, "succeeded" if saved_application else "failed" if status == "failed" else "skipped",
          saved_application or status, error=message)
    ctx.runtime.finish(ctx.job_id, status, run_id=ctx.run_id, error=message, session_factory=ctx.session_factory)


def _preflight_recognition(ctx: Context) -> dict[str, Any]:
    with ctx.session_factory() as session:
        _, record = _refresh_job_record(session, ctx)
        ctx.wf.ensure_draft(session, record.document_id)
        snapshot = deepcopy(record.input_snapshot_json)
        for entry in snapshot.get("problems", []):
            problem = ctx.wf.ensure_problem_draft(session, entry["problem_id"])
            if problem.content_revision != entry["content_revision"]:
                raise AnswerError(409, "answer_input_stale", "排队后题目内容已变化，未调用 OCR；请重新确认目标")
        session.commit()
    return snapshot


def _prior_response(ctx: Context, *, snapshot: dict[str, Any], target: dict[str, Any] | None = None) -> dict | None:
    """Reuse a durable response, never blindly replay an existing HTTP attempt."""
    from ..exam.vlm import _parse_lenient
    from ..observability.attempts import reusable_response

    with ctx.session_factory() as session:
        rows = list(session.scalars(select(AiUsageLog).where(AiUsageLog.job_id == ctx.job_id,
            AiUsageLog.operation_id == ctx.operation_id, AiUsageLog.run_id == ctx.run_id,
            AiUsageLog.record_kind == "http_attempt").order_by(AiUsageLog.request_started_at, AiUsageLog.id)))
    if any(row.request_finished_at is None for row in rows):
        raise WorkerStopped("interrupted", "存在未闭合 HTTP 尝试，可能已收费；不会自动重复调用")
    relevant = []
    for row in rows:
        expected_scene = RECOGNITION_SCENE if target is None else VERIFICATION_SCENE
        expected_version = RECOGNITION_VERSION if target is None else VERIFICATION_VERSION
        if row.scene != expected_scene or row.prompt_version != expected_version:
            raise WorkerStopped("interrupted", "旧 HTTP 尝试场景或 Prompt 版本不一致，不能安全重放")
        if target is not None:
            try:
                request = ctx.debug_store.read(row.id).get("request", {})
                content = request["payload"]["messages"][1]["content"][0]["text"]
                saved = json.loads(content.split("\n", 1)[1])["targets"]
                if len(saved) != 1 or (saved[0].get("problem_id"), saved[0].get("part_id")) != (target["problem_id"], target["part_id"]):
                    continue
                manifest = [item for item in snapshot.get("evidence", []) if item["id"] in target.get("evidence_ids", [])]
                if content != verification_user([target], manifest) or row.request_snapshot_json.get("image_count") != len(manifest):
                    raise WorkerStopped("interrupted", "旧校验请求输入不完整或与版本快照不同，不能安全重放")
            except (OSError, ValueError, KeyError, TypeError, IndexError):
                # If a prior unit's receipt is committed, it can safely be skipped.
                if row.application_status == "opinions_saved":
                    continue
                raise WorkerStopped("interrupted", "旧请求的完整目标快照不可用，不能安全重放校验")
        else:
            try:
                request = ctx.debug_store.read(row.id).get("request", {})
                content = request["payload"]["messages"][1]["content"][0]["text"]
                manifest = snapshot.get("evidence", [])
                if content != recognition_user(manifest) or row.request_snapshot_json.get("image_count") != len(manifest):
                    raise WorkerStopped("interrupted", "旧 OCR 请求原图或输入快照不同，不能安全重放")
            except (OSError, ValueError, KeyError, TypeError, IndexError):
                raise WorkerStopped("interrupted", "旧 OCR 请求输入快照不可用，不能安全重放")
        relevant.append(row)
    if not relevant:
        return None
    for row in reversed(relevant):
        if row.status == "succeeded" and row.parse_status == "succeeded":
            body = reusable_response(row.id, debug_store=ctx.debug_store)
            if body is not None:
                try:
                    payload = _parse_lenient(body["choices"][0]["message"]["content"])
                    if row.call_id:
                        ctx.reused_call_ids.add(row.call_id)
                    return payload
                except (KeyError, IndexError, TypeError, ValueError):
                    pass
    raise WorkerStopped("interrupted", "旧 HTTP 尝试没有可安全复用的完整响应，需明确重试确认")


def run_recognition(job_id: str, stop_event=None, *, run_id=None, session_factory=None, vlm_factory=None,
                    data_dir: Path = DATA_DIR, debug_store=None) -> None:
    ctx = _claim(job_id, RECOGNIZE_KIND, run_id=run_id, session_factory=session_factory, stop_event=stop_event,
                 data_dir=data_dir, vlm_factory=vlm_factory, debug_store=debug_store)
    if ctx is None:
        return
    attempts = []
    ctx.execution.__enter__()
    try:
        snapshot = _preflight_recognition(ctx)
        total = len(snapshot.get("evidence_ids", []))
        ctx.runtime.stage(job_id, "ocr", run_id=ctx.run_id, total_units=total, unit_type="image", session_factory=ctx.session_factory)
        with ctx.session_factory() as session:
            row = session.get(AnswerRecognition, ctx.record_id)
            already_saved = bool(row.input_snapshot_json.get("response_saved"))
        if not already_saved:
            manifest = snapshot.get("evidence", [])
            if len(manifest) != total or not total:
                raise AnswerError(409, "invalid_answer_snapshot", "OCR 任务缺少完整原图证据快照")
            images = _images(ctx, manifest)
            _check(ctx)
            payload = _prior_response(ctx, snapshot=snapshot)
            if payload is not None:
                ctx.runtime.event(job_id, "已复用受控保存的 OCR 响应，未重复调用模型", code="answer_response_reused",
                                  run_id=ctx.run_id, session_factory=ctx.session_factory)
            if payload is None:
                vlm = _make_vlm(ctx, snapshot, RECOGNITION_VERSION)
                from ..observability.context import capture_calls

                ctx.runtime.heartbeat(job_id, run_id=ctx.run_id, session_factory=ctx.session_factory)
                with ctx.execution.capture_request() as attempts:
                    payload = vlm.complete_json(RECOGNITION_SYSTEM, recognition_user(manifest), scene=RECOGNITION_SCENE, images=images)
            candidates, notes = normalize_candidates(payload, evidence_ids=snapshot["evidence_ids"],
                problems=[basis_from_entry(entry) for entry in snapshot["problems"]],
                target_problem_id=snapshot.get("target_problem_id"), target_part_id=snapshot.get("target_part_id"))
            _check(ctx)
            with ctx.session_factory() as session:
                _, row = _refresh_job_record(session, ctx)
                ctx.wf.ensure_draft(session, row.document_id)
                row.candidates_json, row.notes = candidates, notes
                row.input_snapshot_json = {**row.input_snapshot_json, "response_saved": True,
                    "response_call_ids": sorted({attempt.call_id for attempt in attempts} | ctx.reused_call_ids)}
                row.status, row.error, row.finished_at = "succeeded", None, utcnow()
                session.commit()
            _mark(ctx, attempts, "succeeded", "candidate_saved")
        else:
            ctx.runtime.event(job_id, "已复用已保存的 OCR 候选，未重复调用模型", code="answer_receipt_reused",
                              run_id=ctx.run_id, session_factory=ctx.session_factory)
        ctx.runtime.progress(job_id, run_id=ctx.run_id, succeeded_units=total, unit_type="image", session_factory=ctx.session_factory)
        ctx.runtime.finish(job_id, "succeeded", run_id=ctx.run_id, session_factory=ctx.session_factory)
    except Exception as error:
        _fail(ctx, error, attempts)
    finally:
        ctx.execution.stop_heartbeat()


def _unit_key(target: dict[str, Any]) -> str:
    return f"{target['problem_id']}:{target.get('part_id') or ''}"


def _preflight_verification(ctx: Context) -> dict[str, Any]:
    with ctx.session_factory() as session:
        _, row = _refresh_job_record(session, ctx)
        ctx.wf.ensure_draft(session, row.document_id)
        snapshot = deepcopy(row.input_snapshot_json)
        if row.is_stale or verification_is_stale(snapshot.get("version_basis", {}), current_verification_basis(session, row, wf=ctx.wf)):
            row.is_stale = True
            session.commit()
            raise AnswerError(409, "answer_verification_stale", "题干或答案版本已变化，未调用旧输入的校验")
        session.commit()
    return snapshot


def _save_verification_failure(ctx: Context, key: str, error: Exception) -> None:
    with ctx.session_factory() as session:
        _, row = _refresh_job_record(session, ctx)
        data = deepcopy(row.input_snapshot_json)
        data["failed_targets"] = [item for item in data.get("failed_targets", []) if item.get("target") != key]
        data["failed_targets"].append({"target": key, "error": _safe_error(error)})
        row.input_snapshot_json = data
        session.commit()


def run_verification(job_id: str, stop_event=None, *, run_id=None, session_factory=None, vlm_factory=None,
                     data_dir: Path = DATA_DIR, debug_store=None) -> None:
    ctx = _claim(job_id, VERIFY_KIND, run_id=run_id, session_factory=session_factory, stop_event=stop_event,
                 data_dir=data_dir, vlm_factory=vlm_factory, debug_store=debug_store)
    if ctx is None:
        return
    attempts = []
    ctx.execution.__enter__()
    try:
        snapshot = _preflight_verification(ctx)
        targets = snapshot.get("targets", [])
        if not targets:
            raise AnswerError(409, "invalid_answer_snapshot", "校验任务缺少稳定目标快照")
        total = len(targets)
        completed = set(snapshot.get("completed_targets", []))
        failures = {}
        ctx.runtime.stage(job_id, "verify", run_id=ctx.run_id, total_units=total, unit_type="answer", session_factory=ctx.session_factory)
        for target in targets:
            key = _unit_key(target)
            if key in completed:
                ctx.runtime.event(job_id, "已保留成功校验目标，重试不重复收费请求", code="answer_unit_reused",
                    data={"problem_id": target["problem_id"], "part_id": target.get("part_id")},
                    run_id=ctx.run_id, session_factory=ctx.session_factory)
                continue
            attempts = []
            ctx.last_target_key = key
            try:
                _check(ctx)
                _preflight_verification(ctx)
                manifest = [item for item in snapshot.get("evidence", []) if item["id"] in target.get("evidence_ids", [])]
                images = _images(ctx, manifest)
                payload = _prior_response(ctx, snapshot=snapshot, target=target)
                if payload is not None:
                    ctx.runtime.event(job_id, "已复用受控保存的校验响应，未重复调用模型", code="answer_response_reused",
                                      run_id=ctx.run_id, session_factory=ctx.session_factory)
                if payload is None:
                    vlm = _make_vlm(ctx, snapshot, VERIFICATION_VERSION)
                    from ..observability.context import bind_context, capture_calls

                    ctx.runtime.heartbeat(job_id, run_id=ctx.run_id, session_factory=ctx.session_factory)
                    with ctx.execution.capture_request() as attempts:
                        with bind_context(problem_id=target["problem_id"]):
                            payload = vlm.complete_json(VERIFICATION_SYSTEM, verification_user([target], manifest),
                                                       scene=VERIFICATION_SCENE, images=images)
                opinions, summary, _ = normalize_opinions(payload, targets=[(target["problem_id"], target.get("part_id"))])
                _check(ctx)
                with ctx.session_factory() as session:
                    _, row = _refresh_job_record(session, ctx)
                    ctx.wf.ensure_draft(session, row.document_id)
                    data = deepcopy(row.input_snapshot_json)
                    data["completed_targets"] = list(dict.fromkeys([*data.get("completed_targets", []), key]))
                    data.setdefault("unit_summaries", {})[key] = summary
                    row.input_snapshot_json = data
                    # Stable identity, not append/replace by target array index.
                    row.opinions_json = [item for item in row.opinions_json if (item.get("problem_id"), item.get("part_id")) != (target["problem_id"], target.get("part_id"))] + opinions
                    row.is_stale = bool(row.is_stale or verification_is_stale(data.get("version_basis", {}), current_verification_basis(session, row, wf=ctx.wf)))
                    session.commit()
                _mark(ctx, attempts, "succeeded", "opinions_saved")
                completed.add(key)
            except WorkerStopped:
                raise
            except Exception as error:
                _save_verification_failure(ctx, key, error)
                _mark(ctx, attempts, "failed", "opinion_failed", error=_safe_error(error))
                failures[key] = _safe_error(error)
                # Version changes cannot justify paying for the remaining old input.
                if isinstance(error, AnswerError) and error.code == "answer_verification_stale":
                    raise
            ctx.runtime.progress(job_id, run_id=ctx.run_id, succeeded_units=len(completed), failed_units=len(failures),
                                 unit_type="answer", session_factory=ctx.session_factory)
        _check(ctx)
        with ctx.session_factory() as session:
            _, row = _refresh_job_record(session, ctx)
            ctx.wf.ensure_draft(session, row.document_id)
            data = deepcopy(row.input_snapshot_json)
            data["failed_targets"] = [{"target": key, "error": error} for key, error in failures.items()]
            row.input_snapshot_json = data
            outcomes = {item.get("outcome") for item in row.opinions_json}
            row.status = "failed" if failures or "fail" in outcomes else "warning" if outcomes.intersection({"warning", "unknown"}) else "passed"
            row.summary = "\n".join(data.get("unit_summaries", {}).values())[:32 * 1024]
            row.error = "部分目标未获得有效 AI 校验意见" if failures else None
            row.finished_at = utcnow()
            row.is_stale = bool(row.is_stale or verification_is_stale(data.get("version_basis", {}), current_verification_basis(session, row, wf=ctx.wf)))
            session.commit()
        ctx.runtime.progress(job_id, run_id=ctx.run_id, succeeded_units=len(completed), failed_units=len(failures),
                             unit_type="answer", session_factory=ctx.session_factory)
        status = "partial_failed" if failures and completed else "failed" if failures else "succeeded"
        ctx.runtime.finish(job_id, status, run_id=ctx.run_id, error="部分答案校验请求失败" if failures else None,
                           session_factory=ctx.session_factory)
    except Exception as error:
        _fail(ctx, error, attempts)
    finally:
        ctx.execution.stop_heartbeat()
