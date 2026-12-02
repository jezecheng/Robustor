"""Admission/snapshot contract for B2; no second queue or background executor."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from .errors import InvalidPatch, WorkflowError
from .content import flatten_content, iter_parts
from .fields import AiSnapshot, PathIssue, candidate_update_paths, canonical_path, default_update_paths, make_snapshot, validate_ai_paths
from .guards import active_problem_ids, active_write_jobs, ensure_draft, lock_problem
from .lifecycle import retained_problems
from .service import _content, _meta
from .snapshot import input_basis_for_problem


@dataclass(frozen=True)
class GenerationPlan:
    document_id: str
    source_name: str
    snapshots: dict[str, AiSnapshot]
    update_paths: dict[str, tuple[str, ...]]
    skipped: tuple[dict[str, Any], ...] = ()
    requested_problem_ids: tuple[str, ...] = ()
    requested_update_paths: tuple[str, ...] = ()

    @property
    def problem_ids(self) -> list[str]:
        return list(self.snapshots)

    def as_dict(self) -> dict[str, Any]:
        return {"document_id": self.document_id, "problem_ids": self.problem_ids,
                "snapshots": {key: value.as_dict() for key, value in self.snapshots.items()},
                "update_paths": {key: list(value) for key, value in self.update_paths.items()},
                "skipped": list(self.skipped), "requested_problem_ids": list(self.requested_problem_ids),
                "requested_update_paths": list(self.requested_update_paths)}


def prepare_generation(
    session: Session, document_id: str, problem_ids: Iterable[str] | None = None, *,
    update_paths: Iterable[str] | None = None, expected_revision: int | None = None,
    input_basis: Mapping[str, Any] | None = None,
) -> GenerationPlan:
    """B2 creates Jobs in THIS transaction, then commits before actual enqueue.

    Whole-document admission requires all retained content confirmed. Selected
    admission requires every selected question confirmed. All-locked questions
    are skipped before any paid request; manual source is not an implicit lock.
    Re-run this gate on worker start to catch new locks before HTTP as well.
    """
    document = ensure_draft(session, document_id, expected_revision=expected_revision)
    all_problems = retained_problems(session, document.id)
    if problem_ids is None:
        problems = all_problems
    else:
        selected = set(problem_ids)
        if selected - {problem.id for problem in all_problems}:
            raise WorkflowError(422, "problem_document_mismatch", "生成题目必须属于该草稿试卷且未被删除")
        problems = [problem for problem in all_problems if problem.id in selected]
    if not problems:
        raise WorkflowError(422, "empty_selection", "没有可生成的题目")
    unconfirmed = [problem.id for problem in problems if problem.confirmed_content_revision != problem.content_revision]
    if unconfirmed:
        raise WorkflowError(409, "content_not_confirmed", "生成前须确认所有所选题目的当前内容版本",
                            problem_ids=unconfirmed)
    active = active_problem_ids(session, document.id)
    # An active document-level extractor can change the entire question set.
    document_jobs = [job for job in active_write_jobs(session, document.id)
                     if (getattr(job, "kind", None) or job.job_kind) in {"extract", "import", "ingest"}]
    if document_jobs:
        raise WorkflowError(409, "active_write_tasks", "试卷提取任务尚未结束", job_ids=[job.id for job in document_jobs])
    snapshots: dict[str, AiSnapshot] = {}
    paths_by_id: dict[str, tuple[str, ...]] = {}
    skipped: list[dict[str, Any]] = []
    requested = tuple(update_paths) if update_paths is not None else None
    for problem in problems:
        _meta(problem)
        if problem.id in active:
            skipped.append({"problem_id": problem.id, "code": "active_write_task"})
            continue
        content = _content(problem)
        try:
            expanded = list(default_update_paths(content) if requested is None else requested)
            if requested is not None:
                for path in requested:
                    if not path.startswith("parts/"):
                        expanded.extend(f"parts/{part['part_id']}/{path}" for part in iter_parts(content))
            paths = validate_ai_paths(expanded, content)
        except InvalidPatch as exc:
            raise WorkflowError(422, exc.code, str(exc)) from exc
        available, _, _ = candidate_update_paths(content, problem.field_meta_json, paths)
        if not available:
            skipped.append({"problem_id": problem.id, "code": "no_updateable_paths", "detail": "无可更新部分，未调用模型"})
            continue
        paths_by_id[problem.id] = available
        snapshots[problem.id] = make_snapshot(
            problem_id=problem.id, document_id=document.id,
            content_revision=int(problem.content_revision or 0), field_meta=problem.field_meta_json,
            update_paths=available, document_revision=int(document.revision or 0),
            input_basis=input_basis_for_problem(session, problem, content, input_basis))
    return GenerationPlan(document.id, document.source_name, snapshots, paths_by_id, tuple(skipped),
                          tuple(problem.id for problem in problems),
                          tuple(canonical_path(path) for path in requested) if requested is not None else default_update_paths({"parts": []}))


@dataclass(frozen=True)
class AiAttemptPlan:
    snapshot: AiSnapshot
    update_paths: tuple[str, ...]
    skipped: tuple[PathIssue, ...] = ()
    conflicts: tuple[PathIssue, ...] = ()

    @property
    def should_call(self) -> bool:
        return bool(self.update_paths)

    def as_dict(self) -> dict[str, Any]:
        return {"should_call": self.should_call, "update_paths": list(self.update_paths),
                "skipped": [issue.as_dict() for issue in self.skipped],
                "conflicts": [issue.as_dict() for issue in self.conflicts],
                "snapshot": self.snapshot.as_dict()}


def preflight_ai_attempt(
    session: Session, problem_id: str, snapshot: AiSnapshot | Mapping[str, Any],
    update_paths: Iterable[str], *, require_confirmed_content: bool = True,
) -> AiAttemptPlan:
    """B2 calls this immediately before HTTP, retaining ORIGINAL queue versions.

    Commit/rollback the short read-lock transaction before HTTP. A false
    should_call means no paid request. apply_ai_candidate still rechecks all
    guards after the response; this preflight is not an override authorization.
    """
    problem, document = lock_problem(session, problem_id, include_deleted=True)
    _meta(problem)
    try:
        snap = AiSnapshot.from_value(snapshot)
        requested = tuple(canonical_path(path) for path in update_paths)
        code = (
            "problem_deleted" if problem.deleted_at or problem.merged_into_id else
            "document_published" if document.publication_status != "draft" else
            "snapshot_identity_mismatch" if (snap.problem_id, snap.document_id) != (problem.id, document.id) else
            "content_revision_conflict" if snap.content_revision != problem.content_revision else
            "content_not_confirmed" if require_confirmed_content and problem.confirmed_content_revision != problem.content_revision else None
        )
        if code:
            return AiAttemptPlan(snap, (), conflicts=tuple(PathIssue(path, code) for path in requested))
        content = _content(problem)
        if snap.input_basis and (
            snap.input_basis.get("subject", problem.subject) != problem.subject
            or snap.input_basis.get("stem_latex", flatten_content(content)) != flatten_content(content)
        ):
            return AiAttemptPlan(snap, (), conflicts=tuple(PathIssue(path, "input_basis_conflict") for path in requested))
        paths = validate_ai_paths(requested, content)
        available, skipped, conflicts = candidate_update_paths(content, problem.field_meta_json, paths, snap)
        return AiAttemptPlan(snap, available, skipped, conflicts)
    except InvalidPatch as exc:
        raise WorkflowError(422, exc.code, str(exc)) from exc


def dispatch_generation(
    session: Session, plan: GenerationPlan, *, actor_id: str | None,
    client_idempotency_key: str | None = None,
):
    """Actual B2 contract: guarded Operation + create/flush, commit, then dispatch."""
    from ..exam import analysis_queue
    from ..models import AiOperation, Job, Problem
    from ..schemas import GenerateOut
    dispatch_factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False, autoflush=False)
    try:
        from ..ingest.dispatcher import dispatch
    except ImportError as exc:
        raise WorkflowError(503, "generation_worker_unavailable", "安全生成队列尚未接入；未调用模型") from exc
    create_jobs = getattr(analysis_queue, "create_generation_jobs", None)
    if create_jobs is None:
        raise WorkflowError(503, "generation_worker_unavailable", "安全生成队列尚未接入；未调用模型")
    # A plan cannot be admitted after its original document lock was released.
    # Revalidate if a caller accidentally committed between prepare and dispatch.
    document = ensure_draft(session, plan.document_id)
    scope = {"document_id": plan.document_id,
             "problem_ids": sorted(plan.requested_problem_ids or plan.problem_ids),
             "update_paths": sorted(set(plan.requested_update_paths))}
    operation = session.scalar(select(AiOperation).where(
        AiOperation.created_by == actor_id, AiOperation.client_idempotency_key == client_idempotency_key).with_for_update()) if client_idempotency_key else None

    def replay(operation):
        if operation.kind != "generate" or operation.object_snapshot_json.get("scope") != scope:
            raise WorkflowError(409, "idempotency_conflict", "该幂等键已用于不同操作或生成范围")
        parent = session.scalar(select(Job).where(Job.operation_id == operation.id, Job.job_kind == "analyze", Job.parent_job_id.is_(None)))
        if parent is None:
            raise WorkflowError(409, "operation_receipt_incomplete", "已有操作回执不完整，未创建重复任务")
        session.commit()
        # Dispatcher does not reset/resend running/interrupted children; queued
        # transport deduplication is owned by B2. This is not a model retry.
        dispatch(parent.id, session_factory=dispatch_factory)
        return GenerateOut(operation_id=operation.id, job_id=parent.id,
                           skipped_problem_ids=[item["problem_id"] for item in operation.detail_json.get("skipped", [])])

    if operation is not None:
        return replay(operation)
    if not plan.problem_ids:
        code = "active_write_tasks" if plan.skipped and all(item["code"] == "active_write_task" for item in plan.skipped) else "no_updateable_paths"
        raise WorkflowError(409, code, "无可更新部分或已有活动任务，未调用模型", skipped=list(plan.skipped))
    for problem_id in plan.problem_ids:
        attempt = preflight_ai_attempt(session, problem_id, plan.snapshots[problem_id], plan.update_paths[problem_id])
        if not attempt.should_call:
            raise WorkflowError(409, "generation_admission_changed", "生成范围已因锁或版本变化失效，未入队", result=attempt.as_dict())
    requested = list(session.scalars(select(Problem).where(Problem.id.in_(scope["problem_ids"]))))
    from ..tasks import runtime
    object_snapshot = {"scope": scope,
                                 "documents": [{"document_id": document.id, "source_name": document.source_name, "subject": document.subject}],
                                 "problems": [{"problem_id": p.id, "document_id": p.document_id, "number": p.number, "section": p.section} for p in requested],
                                 "update_paths": list(plan.requested_update_paths)}
    try:
        with session.begin_nested():
            operation = runtime.create_operation(session, kind="generate", created_by=actor_id,
                display_name=plan.source_name, idempotency_key=client_idempotency_key,
                object_snapshot=object_snapshot)
            operation.detail_json = {"skipped": list(plan.skipped), "admitted_problem_ids": plan.problem_ids}
    except IntegrityError:
        if not client_idempotency_key:
            raise
        existing = session.scalar(select(AiOperation).where(AiOperation.created_by == actor_id,
                                  AiOperation.client_idempotency_key == client_idempotency_key).with_for_update())
        if existing is None:
            raise WorkflowError(409, "idempotency_conflict", "幂等操作创建冲突，未入队")
        return replay(existing)
    parent_id = create_jobs(session, plan.document_id, plan.problem_ids, plan.source_name,
                            operation_id=operation.id,
                            snapshots={problem_id: snapshot.as_dict() for problem_id, snapshot in plan.snapshots.items()})
    session.commit()
    dispatch(parent_id)
    return GenerateOut(operation_id=operation.id, job_id=parent_id,
                       skipped_problem_ids=[item["problem_id"] for item in plan.skipped])
