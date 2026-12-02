"""Real answer receipts, guarded admission/application, and independent opinions.

Writes only flush. The HTTP caller commits before dispatching; workers use fresh
transactions. B1 alone writes canonical analysis, references, tags, and locks.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import event, or_, select
from sqlalchemy.orm import Session

from ..ai_config import effective
from ..config import DATA_DIR
from ..models import (
    AiOperation, AnswerEvidence, AnswerRecognition, AnswerVerification, AuditEvent,
    Document, Job, Problem, new_id, utcnow,
)
from ..schemas import (
    AnswerEvidenceOut, RecognitionApplyIn, RecognitionCandidateOut, RecognitionOut,
    VerificationOut, VerificationSkipIn, VerifyIn, utc_isoformat,
)
from .candidates import PartBasis, ProblemBasis, answer_paths, plan_application, snapshot_conflicts
from .dependencies import instrumented_vlm, runtime_api, workflow_api
from .errors import AnswerError
from .images import MAX_IMAGES, remove_created_original, save_original
from .inputs import RecognitionInput, validate_target
from .prompts import RECOGNITION_SCENE, RECOGNITION_VERSION, VERIFICATION_SCENE, VERIFICATION_VERSION
from .registry import RECOGNIZE_KIND, VERIFY_KIND, require_dispatcher
from .verification import verification_is_stale, versions_snapshot
from ..workflow.content import iter_parts
from ..workflow.fields import effective_part_meta

ACTIVE = ("queued", "running", "cancel_requested")


@dataclass(frozen=True)
class Admission:
    id: str
    job_id: str | None
    created: bool


@event.listens_for(Session, "after_rollback")
def _remove_rolled_back_originals(session: Session) -> None:
    for root, recognition_id, evidence_id, suffix in session.info.pop("answer_created_originals", []):
        try:
            remove_created_original(root, recognition_id, evidence_id, suffix)
        except (OSError, AnswerError):
            # A storage failure must not discard another transaction's data.
            pass


@event.listens_for(Session, "after_commit")
def _retain_committed_originals(session: Session) -> None:
    session.info.pop("answer_created_originals", None)


def _audit(session: Session, action: str, *, actor_id: str | None, document_id: str,
           problem_id: str | None = None, operation_id: str | None = None,
           job_id: str | None = None, detail: dict | None = None) -> None:
    session.add(AuditEvent(action=action, actor_id=actor_id, document_id=document_id,
                           problem_id=problem_id, operation_id=operation_id, job_id=job_id,
                           detail_json=detail or {}))


def _content(wf, problem: Problem) -> dict[str, Any]:
    def missing_id():
        raise AnswerError(409, "answer_content_migration_required", "旧小问缺少稳定 ID，须先完成内容迁移")

    try:
        return wf.normalize_content(problem.content_json or {}, stem_latex=problem.stem_latex or "", id_factory=missing_id)
    except AnswerError:
        raise
    except ValueError as exc:
        raise AnswerError(409, "invalid_answer_content", "题目内容或稳定小问 ID 无效，请先核对内容") from exc


def problem_basis(wf, problem: Problem, *, paths: Sequence[str] | None = None) -> ProblemBasis:
    content = _content(wf, problem)
    basis = ProblemBasis(problem.id, int(problem.revision), int(problem.content_revision),
                         number=problem.number or "", section=problem.section or "",
                          parts=tuple(PartBasis(part["part_id"], str(part.get("number") or "")) for part in iter_parts(content, leaves_only=True)))
    requested = answer_paths(basis) if paths is None else tuple(paths)
    return ProblemBasis(basis.problem_id, basis.revision, basis.content_revision, basis.number,
                         basis.section, basis.parts,
                          {path: wf.field_version(effective_part_meta(problem.field_meta_json, content), path) for path in requested})


def basis_from_entry(entry: Mapping[str, Any]) -> ProblemBasis:
    try:
        return ProblemBasis(entry["problem_id"], entry["revision"], entry["content_revision"],
                            entry.get("number", ""), entry.get("section", ""),
                            tuple(PartBasis(part["part_id"], part.get("number", "")) for part in entry.get("parts", [])),
                            dict(entry["answer_field_versions"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise AnswerError(409, "invalid_answer_snapshot", "答案任务缺少可靠内容和字段版本快照") from exc


def capture_entries(session: Session, wf, problems: Sequence[Problem], *, part_id: str | None = None) -> list[dict[str, Any]]:
    entries = []
    for problem in problems:
        basis = problem_basis(wf, problem)
        paths = answer_paths(basis, part_id) if part_id else answer_paths(basis)
        guard = wf.build_ai_snapshot(session, problem.id, paths).as_dict()
        # This is the B1 version/Lock receipt, not an old subject-prompt request.
        # Actual answer prompt/provider/evidence basis lives in our own snapshot.
        guard.pop("input_basis", None)
        entries.append({**asdict(problem_basis(wf, problem, paths=paths)), "content": _content(wf, problem),
                        "ai_snapshot": guard})
    return entries


def guard_target(session: Session, target: VerifyIn, *, wf=None) -> tuple[Document, list[Problem]]:
    validate_target(target)
    wf = wf or workflow_api()
    if target.problem_id:
        problem = wf.ensure_problem_draft(session, target.problem_id, expected_revision=target.expected_revision)
        if target.document_id and target.document_id != problem.document_id:
            raise AnswerError(422, "answer_target_document_mismatch", "目标题目不属于指定试卷")
        document = session.get(Document, problem.document_id)
        problems = [problem]
    else:
        document = wf.ensure_draft(session, target.document_id, expected_revision=target.expected_revision)
        problems = list(session.scalars(select(Problem).where(Problem.document_id == document.id, wf.retained_problem_filter())
                                        .order_by(Problem.order_index, Problem.id).execution_options(populate_existing=True)))
    if not problems:
        raise AnswerError(409, "answer_target_empty", "目标试卷没有可识别或校验的保留题目")
    if target.part_id:
        answer_paths(problem_basis(wf, problems[0]), target.part_id)
    return document, problems


def _check_active(session: Session, document_id: str, problem_id: str | None, kind: str) -> None:
    jobs = session.scalars(select(Job).where(Job.document_id == document_id, Job.job_kind == kind, Job.status.in_(ACTIVE)))
    conflicting = [job.id for job in jobs if not problem_id or not job.problem_id or job.problem_id == problem_id]
    if conflicting:
        raise AnswerError(409, "answer_task_active", "同一目标已有排队、运行或取消中的答案任务", job_ids=conflicting)


def _recognition_fingerprint(request: RecognitionInput) -> str:
    value = {"target": request.target.model_dump(), "images": [{"sha256": image.sha256, "mime_type": image.mime_type} for image in request.images]}
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def provider_basis(config: Mapping[str, Any]) -> dict[str, Any]:
    from ..pipeline.providers.chat import chat_endpoint

    return {**{key: config.get(key) for key in ("provider_id", "provider_name", "model")},
            "endpoint_hash": hashlib.sha256(chat_endpoint(config["base_url"]).encode()).hexdigest()}


def create_recognition(session: Session, request: RecognitionInput, *, actor_id: str,
                       data_dir: Path = DATA_DIR) -> Admission:
    wf = workflow_api()
    fingerprint = _recognition_fingerprint(request)
    if request.client_idempotency_key:
        old = session.scalar(select(AiOperation).where(AiOperation.created_by == actor_id,
            AiOperation.client_idempotency_key == request.client_idempotency_key))
        if old:
            record = session.scalar(select(AnswerRecognition).where(AnswerRecognition.operation_id == old.id))
            if old.kind != "recognize" or record is None or record.input_snapshot_json.get("request_fingerprint") != fingerprint:
                raise AnswerError(409, "answer_idempotency_conflict", "幂等键已用于不同的请求，请查询原回执")
            authorize_recognition(session, record.id, wf=wf)
            return Admission(record.id, record.job_id, False)
    binding = require_dispatcher()
    runtime = runtime_api()
    instrumented_vlm()  # Old logical-only logging must not start a paid request.
    document, problems = guard_target(session, request.target, wf=wf)
    _check_active(session, document.id, request.target.problem_id, RECOGNIZE_KIND)
    entries = capture_entries(session, wf, problems, part_id=request.target.part_id)
    config = effective(session)
    operation = runtime.create_operation(session, kind="recognize", created_by=actor_id,
        display_name=f"图片答案识别 · {document.source_name}", idempotency_key=request.client_idempotency_key,
        object_snapshot={"document_id": document.id, "problem_id": request.target.problem_id, "part_id": request.target.part_id})
    record = AnswerRecognition(id=new_id(), operation_id=operation.id, document_id=document.id,
        problem_id=request.target.problem_id, part_id=request.target.part_id, status="queued", source="ocr",
        expected_revision=request.target.expected_revision,
        content_revision=entries[0]["content_revision"] if request.target.problem_id else None, created_by=actor_id)
    evidence_ids, manifest = [], []
    for order, image in enumerate(request.images):
        evidence_id = new_id()
        try:
            relative = save_original(data_dir, record.id, evidence_id, image)
        except OSError as exc:
            raise AnswerError(409, "answer_storage_unavailable", "答案原图存储不可用，未创建可执行任务") from exc
        session.info.setdefault("answer_created_originals", []).append((data_dir, record.id, evidence_id, image.suffix))
        session.add(AnswerEvidence(id=evidence_id, recognition_id=record.id, operation_id=operation.id,
            document_id=document.id, problem_id=request.target.problem_id, part_id=request.target.part_id,
            image_path=relative, source_name=image.source_name, mime_type=image.mime_type,
            sha256=image.sha256, width=image.width, height=image.height, sort_order=order, created_by=actor_id))
        evidence_ids.append(evidence_id)
        manifest.append({"id": evidence_id, "source_name": image.source_name, "sha256": image.sha256,
                         "mime_type": image.mime_type, "width": image.width, "height": image.height})
    record.input_snapshot_json = {"problems": entries, "evidence_ids": evidence_ids, "evidence": manifest,
        "target_problem_id": request.target.problem_id, "target_part_id": request.target.part_id,
        "document_id": document.id, "document_revision": document.revision,
        "request_fingerprint": fingerprint, "prompt_version": RECOGNITION_VERSION, "scene": RECOGNITION_SCENE,
        "provider": provider_basis(config)}
    job = Job(id=new_id(), document_id=document.id, problem_id=record.problem_id, job_kind=RECOGNIZE_KIND,
              stage="ocr", detail_json=json.dumps({"recognition_id": record.id}), status="queued")
    record.job_id = job.id
    session.add(record)
    runtime.enqueue(session, job, operation_id=operation.id, pool=binding.pool_name, unit_type="image",
        total_units=len(request.images), scene=RECOGNITION_SCENE, subject=document.subject,
        provider_id=config.get("provider_id"), provider_name=config.get("provider_name"), model=config.get("model"))
    _audit(session, "answer.recognition.request", actor_id=actor_id, document_id=document.id,
           problem_id=record.problem_id, operation_id=operation.id, job_id=job.id, detail={"image_count": len(evidence_ids)})
    session.flush()
    return Admission(record.id, job.id, True)


def authorize_recognition(session: Session, recognition_id: str, *, wf=None) -> AnswerRecognition:
    wf = wf or workflow_api()
    row = session.get(AnswerRecognition, recognition_id, populate_existing=True)
    if row is None or not row.document_id:
        raise AnswerError(404, "answer_recognition_not_found", "答案识别记录不存在")
    wf.get_visible_document(session, row.document_id, admin=True)
    if row.problem_id:
        problem = session.get(Problem, row.problem_id, populate_existing=True)
        if problem is None or problem.document_id != row.document_id:
            raise AnswerError(404, "answer_recognition_not_found", "答案识别记录归属无效")
    return row


def recognition_evidence(session: Session, row: AnswerRecognition) -> list[AnswerEvidence]:
    ids = row.input_snapshot_json.get("evidence_ids", [])
    if not isinstance(ids, list) or any(not isinstance(identity, str) for identity in ids):
        raise AnswerError(409, "invalid_answer_snapshot", "答案识别证据快照无效")
    evidence = {item.id: item for item in session.scalars(select(AnswerEvidence).where(AnswerEvidence.id.in_(ids)))}
    if any(identity not in evidence or evidence[identity].document_id != row.document_id for identity in ids):
        raise AnswerError(409, "answer_evidence_unavailable", "答案识别证据缺失或归属变化")
    return [evidence[identity] for identity in ids]


def evidence_out(row: AnswerEvidence) -> AnswerEvidenceOut:
    return AnswerEvidenceOut(id=row.id, recognition_id=row.recognition_id, document_id=row.document_id,
        problem_id=row.problem_id, part_id=row.part_id, asset_id=f"answer:{row.id}",
        image_url=f"/api/assets/answer:{row.id}/content", source_name=row.source_name, mime_type=row.mime_type,
        width=row.width, height=row.height, sort_order=row.sort_order, created_at=row.created_at)


def recognition_out(session: Session, recognition_id: str) -> RecognitionOut:
    wf = workflow_api()
    row = authorize_recognition(session, recognition_id, wf=wf)
    result = RecognitionOut.model_validate(row)
    result.evidence = [evidence_out(item) for item in recognition_evidence(session, row)]
    saved = {entry["problem_id"]: basis_from_entry(entry) for entry in row.input_snapshot_json.get("problems", [])}
    candidates = deepcopy(row.candidates_json or [])
    for candidate in candidates:
        identity = candidate.get("problem_id")
        if candidate.get("match_status") not in {"matched", "applied"} or identity not in saved:
            continue
        problem = session.get(Problem, identity, populate_existing=True)
        stale = problem is None or problem.deleted_at or problem.merged_into_id or problem.document_id != row.document_id
        if not stale:
            current = problem_basis(wf, problem, paths=tuple(saved[identity].answer_field_versions))
            before = saved[identity]
            if candidate.get("match_status") == "applied":
                before = ProblemBasis(before.problem_id, candidate.get("applied_revision", before.revision),
                    candidate.get("applied_content_revision", before.content_revision), before.number, before.section, before.parts,
                    candidate.get("applied_answer_field_versions", {}))
            fields = [key for key in ("answer", "steps") if key == "answer" and (candidate.get("answer_latex") or candidate.get("answer_text")) or key == "steps" and candidate.get("steps")]
            paths = [f"parts/{candidate['part_id']}/{key}" if candidate.get("part_id") else key for key in fields]
            stale = bool(snapshot_conflicts(before, current, paths))
        if stale:
            candidate["previous_match_status"] = candidate["match_status"]
            candidate["match_status"] = "stale"
    result.candidates = [RecognitionCandidateOut.model_validate(item) for item in candidates]
    return result


def apply_recognition(session: Session, recognition_id: str, request: RecognitionApplyIn, *, actor_id: str) -> None:
    wf = workflow_api()
    row = authorize_recognition(session, recognition_id, wf=wf)
    wf.ensure_draft(session, row.document_id)
    # Refresh receipt after serializing with every canonical write/publish.
    row = session.get(AnswerRecognition, recognition_id, populate_existing=True)
    if row.status not in {"succeeded", "partial_failed"}:
        raise AnswerError(409, "answer_recognition_not_ready", "识别尚未完成，不能应用候选")
    saved = [basis_from_entry(entry) for entry in row.input_snapshot_json.get("problems", [])]
    saved_map = {item.problem_id: item for item in saved}
    entries = {entry["problem_id"]: entry for entry in row.input_snapshot_json.get("problems", [])}
    current = []
    for identity in sorted({item.problem_id for item in request.items}):
        problem = wf.ensure_problem_draft(session, identity)
        if problem.document_id != row.document_id or identity not in saved_map:
            raise AnswerError(422, "answer_binding_out_of_scope", "候选不能绑定其他试卷或快照外题目")
        current.append(problem_basis(wf, problem, paths=tuple(saved_map[identity].answer_field_versions)))
    plans = plan_application(row.candidates_json, request, saved_problems=saved, current_problems=current,
        target_problem_id=row.problem_id, target_part_id=row.part_id)
    candidates = deepcopy(row.candidates_json)
    candidate_map = {item["candidate_id"]: item for item in candidates}
    applied_at = utcnow()
    results = []
    for plan in plans:
        if request.confirmed_locked_paths:
            # Explicit manual override uses B1's exact confirmed paths. Its manual
            # PATCH has no source parameter: keep manual + independent OCR proof.
            problem = wf.patch_problem_analysis(session, plan.problem_id, plan.payload,
                expected_revision=plan.expected_revision, actor_id=actor_id,
                confirmed_locked_paths=request.confirmed_locked_paths)
            result = {"manual_confirmed": True, "update_paths": list(plan.update_paths)}
        else:
            guard = entries[plan.problem_id].get("ai_snapshot") or {
                "problem_id": plan.problem_id, "document_id": row.document_id,
                "content_revision": saved_map[plan.problem_id].content_revision,
                "update_paths": list(saved_map[plan.problem_id].answer_field_versions),
                "field_versions": dict(saved_map[plan.problem_id].answer_field_versions),
            }
            calls = row.input_snapshot_json.get("response_call_ids", [])
            merge = wf.apply_ai_candidate(session, plan.problem_id, plan.payload, guard, plan.update_paths,
                source="ocr", actor_id=actor_id, operation_id=row.operation_id,
                call_id=calls[0] if len(calls) == 1 else None, job_id=row.job_id)
            result = merge.as_dict()
            locked = [item["path"] for item in result["skipped"] if item["code"] == "field_locked"]
            if locked:
                # B1 may have merged other paths, but our caller rolls back the
                # whole transaction: no silently partial application of a block.
                raise AnswerError(409, "locked_field_confirmation_required", "请明确确认手工编辑锁定字段；未应用本次候选",
                                  current_revision=plan.expected_revision, conflicting_paths=locked)
            if result["conflicts"] or result["unmatched_parts"]:
                raise AnswerError(409, "answer_candidate_conflict", "候选存在版本或小问匹配冲突，未应用本次候选",
                    current_revision=plan.expected_revision,
                    conflicting_paths=[item["path"] for item in result["conflicts"]])
            unexpected = [item for item in result["skipped"] if item["code"] != "unchanged"]
            if unexpected:
                raise AnswerError(409, "answer_candidate_incomplete_apply", "候选存在未接受字段，请先人工核对，未部分覆盖答案",
                                  current_revision=plan.expected_revision)
            problem = session.get(Problem, plan.problem_id)
        results.append({"problem_id": plan.problem_id, **result})
        latest = problem_basis(wf, problem, paths=plan.update_paths)
        for candidate_id, part_id in plan.bindings:
            candidate_map[candidate_id].update(match_status="applied", problem_id=problem.id, part_id=part_id,
                applied_revision=problem.revision, applied_content_revision=problem.content_revision,
                applied_answer_field_versions=dict(latest.answer_field_versions), approved_by=actor_id,
                approved_at=utc_isoformat(applied_at), apply_result=result)
    row.candidates_json = candidates
    row.applied_at = applied_at
    _audit(session, "answer.recognition.apply", actor_id=actor_id, document_id=row.document_id,
        operation_id=row.operation_id, job_id=row.job_id, detail={"candidate_ids": [item.candidate_id for item in request.items],
            "confirmed_locked_paths": list(request.confirmed_locked_paths), "results": results})
    session.flush()


def _verification_targets(wf, session: Session, problems: Sequence[Problem], part_id: str | None) -> list[dict[str, Any]]:
    targets = []
    for problem in problems:
        content = _content(wf, problem)
        analysis = wf.read_analysis(session, problem)
        parts = [part for part in iter_parts(content, leaves_only=True) if not part_id or part["part_id"] == part_id]
        if parts:
            analysis_parts = {part.get("part_id"): part for part in analysis.get("parts", []) if isinstance(part, Mapping) and part.get("part_id")}
            for part in parts:
                standard = analysis_parts.get(part["part_id"], {})
                targets.append({"problem_id": problem.id, "part_id": part["part_id"], "number": problem.number,
                    "content": content, "part": part,
                    "standard_answer": {key: deepcopy(standard[key]) for key in ("answer", "steps") if key in standard}})
        else:
            targets.append({"problem_id": problem.id, "part_id": None, "number": problem.number, "content": content,
                "standard_answer": {key: deepcopy(analysis[key]) for key in ("answer", "steps") if key in analysis}})
    if not any(target["standard_answer"].get("answer") or target["standard_answer"].get("steps") for target in targets):
        raise AnswerError(409, "answer_not_saved", "请先保存答案再请求校验，校验不会代为生成答案")
    return targets


def related_evidence(session: Session, document_id: str, targets: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    allowed = {(target["problem_id"], target["part_id"]) for target in targets}
    bound: dict[str, set[tuple[str, str | None]]] = {}
    for recognition in session.scalars(select(AnswerRecognition).where(AnswerRecognition.document_id == document_id)):
        for candidate in recognition.candidates_json or []:
            identity = (candidate.get("problem_id"), candidate.get("part_id"))
            if candidate.get("match_status") == "applied" and identity in allowed:
                for evidence_id in candidate.get("evidence_ids", []):
                    bound.setdefault(evidence_id, set()).add(identity)
    manifest = []
    for row in session.scalars(select(AnswerEvidence).where(AnswerEvidence.document_id == document_id)
                              .order_by(AnswerEvidence.created_at, AnswerEvidence.id)):
        matches = set(bound.get(row.id, set()))
        matches.update(identity for identity in allowed if row.problem_id == identity[0] and (row.part_id is None or row.part_id == identity[1]))
        if matches:
            manifest.append({"id": row.id, "problem_id": row.problem_id, "part_id": row.part_id,
                "sha256": row.sha256, "mime_type": row.mime_type, "width": row.width, "height": row.height,
                "bindings": [{"problem_id": identity[0], "part_id": identity[1]} for identity in sorted(matches, key=lambda item: (item[0], item[1] or ""))]})
    for target in targets:
        identity = (target["problem_id"], target["part_id"])
        target["evidence_ids"] = [item["id"] for item in manifest if any((binding["problem_id"], binding["part_id"]) == identity for binding in item["bindings"])]
        if len(target["evidence_ids"]) > MAX_IMAGES:
            raise AnswerError(409, "too_many_verification_evidence", "相关答案证据超过模型单次输入上限，请先人工复核或明确跳过校验")
    return manifest


def _verification_snapshot(session: Session, wf, document: Document, problems: Sequence[Problem], target: VerifyIn) -> dict[str, Any]:
    entries = capture_entries(session, wf, problems, part_id=target.part_id)
    targets = _verification_targets(wf, session, problems, target.part_id)
    evidence = related_evidence(session, document.id, targets)
    return {"problems": entries, "version_basis": versions_snapshot(entries), "targets": targets, "evidence": evidence,
            "document_id": document.id, "document_revision": document.revision,
            "target_problem_id": target.problem_id, "target_part_id": target.part_id,
            "scene": VERIFICATION_SCENE, "prompt_version": VERIFICATION_VERSION, "completed_targets": [], "failed_targets": []}


def _verification_row(document: Document, problems: Sequence[Problem], target: VerifyIn, snapshot: dict, *, actor_id: str) -> AnswerVerification:
    single = bool(target.problem_id)
    versions = snapshot["version_basis"]
    outward = dict(versions[problems[0].id]["answer_field_versions"]) if single else {
        f"problems/{identity}/{path}": version for identity, entry in versions.items() for path, version in entry["answer_field_versions"].items()}
    return AnswerVerification(id=new_id(), document_id=document.id, problem_id=target.problem_id, part_id=target.part_id,
        content_revision=problems[0].content_revision if single else None,
        answer_revision=problems[0].revision if single else None, answer_field_versions_json=outward,
        input_snapshot_json=snapshot, status="running", created_by=actor_id, is_stale=False)


def create_verification(session: Session, target: VerifyIn, *, actor_id: str) -> Admission:
    wf = workflow_api()
    binding = require_dispatcher()
    runtime = runtime_api()
    instrumented_vlm()
    document, problems = guard_target(session, target, wf=wf)
    _check_active(session, document.id, target.problem_id, VERIFY_KIND)
    snapshot = _verification_snapshot(session, wf, document, problems, target)
    config = effective(session)
    snapshot["provider"] = provider_basis(config)
    operation = runtime.create_operation(session, kind="verify", created_by=actor_id,
        display_name=f"AI 答案校验 · {document.source_name}", object_snapshot={"document_id": document.id,
            "problem_id": target.problem_id, "part_id": target.part_id})
    row = _verification_row(document, problems, target, snapshot, actor_id=actor_id)
    row.operation_id = operation.id
    job = Job(id=new_id(), document_id=document.id, problem_id=target.problem_id, job_kind=VERIFY_KIND,
              stage="verify", detail_json=json.dumps({"verification_id": row.id}), status="queued")
    row.job_id = job.id
    session.add(row)
    runtime.enqueue(session, job, operation_id=operation.id, pool=binding.pool_name, unit_type="answer",
        total_units=len(snapshot["targets"]), scene=VERIFICATION_SCENE, subject=document.subject,
        provider_id=config.get("provider_id"), provider_name=config.get("provider_name"), model=config.get("model"))
    _audit(session, "answer.verification.request", actor_id=actor_id, document_id=document.id,
        problem_id=target.problem_id, operation_id=operation.id, job_id=job.id, detail={"target_count": len(snapshot["targets"])})
    session.flush()
    return Admission(row.id, job.id, True)


def skip_verification(session: Session, target: VerificationSkipIn, *, actor_id: str) -> str:
    wf = workflow_api()
    document, problems = guard_target(session, target, wf=wf)
    _check_active(session, document.id, target.problem_id, VERIFY_KIND)
    # A skip is explicit even if there is no saved answer yet; it is not AI proof.
    entries = capture_entries(session, wf, problems, part_id=target.part_id)
    snapshot = {"problems": entries, "version_basis": versions_snapshot(entries), "document_id": document.id,
        "target_problem_id": target.problem_id, "target_part_id": target.part_id}
    row = _verification_row(document, problems, target, snapshot, actor_id=actor_id)
    row.status = "skipped"
    row.skip_reason = target.reason
    row.finished_at = utcnow()
    session.add(row)
    _audit(session, "answer.verification.skip", actor_id=actor_id, document_id=document.id,
        problem_id=target.problem_id, detail={"verification_id": row.id, "reason": target.reason})
    session.flush()
    return row.id


def current_verification_basis(session: Session, row: AnswerVerification, *, wf=None) -> dict[str, Any]:
    wf = wf or workflow_api()
    saved = row.input_snapshot_json.get("version_basis", {})
    if not isinstance(saved, dict):
        return {}
    current = {}
    for identity, entry in saved.items():
        problem = session.get(Problem, identity, populate_existing=True)
        if problem is None or problem.document_id != row.document_id or problem.deleted_at or problem.merged_into_id:
            continue
        current[identity] = {"content_revision": problem.content_revision,
            "answer_field_versions": dict(problem_basis(wf, problem, paths=list(entry.get("answer_field_versions", {}))).answer_field_versions)}
    if row.problem_id is None:
        ids = set(session.scalars(select(Problem.id).where(Problem.document_id == row.document_id, wf.retained_problem_filter())))
        if ids != set(saved):
            return {}
    return current


def verification_out(session: Session, verification_id: str) -> VerificationOut:
    wf = workflow_api()
    row = session.get(AnswerVerification, verification_id, populate_existing=True)
    if row is None or not row.document_id:
        raise AnswerError(404, "answer_verification_not_found", "答案校验记录不存在")
    wf.get_visible_document(session, row.document_id, admin=True)
    result = VerificationOut.model_validate(row)
    result.is_stale = bool(row.is_stale or verification_is_stale(row.input_snapshot_json.get("version_basis", {}),
                                                              current_verification_basis(session, row, wf=wf)))
    return result


def latest_verification_for_problem(
    session: Session, problem_id: str, *, part_id: str | None = None,
) -> VerificationOut | None:
    """Admin workbench adapter for real direct OR whole-document receipts.

    Keep the original ID/scope/namespaced versions; never fake a single-Problem
    record from a document verdict. The caller must label a returned part_id
    explicitly and not promote a partial check to whole-question passed.
    """
    wf = workflow_api()
    problem = wf.get_visible_problem(session, problem_id, admin=True)
    if part_id:
        answer_paths(problem_basis(wf, problem), part_id)
    rows = session.scalars(select(AnswerVerification).where(or_(
        AnswerVerification.problem_id == problem_id,
        (AnswerVerification.document_id == problem.document_id) & AnswerVerification.problem_id.is_(None),
    )).order_by(AnswerVerification.created_at.desc(), AnswerVerification.id.desc()))
    for row in rows:
        if row.problem_id is None and problem_id not in row.input_snapshot_json.get("version_basis", {}):
            continue  # A later-added question was never in that whole-document check.
        if part_id and row.part_id is not None and row.part_id != part_id:
            continue
        if part_id and row.part_id is None:
            entry = next((entry for entry in row.input_snapshot_json.get("problems", []) if entry.get("problem_id") == problem_id), {})
            if part_id not in {part.get("part_id") for part in entry.get("parts", [])}:
                continue
        return verification_out(session, row.id)
    return None
