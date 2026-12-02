"""Explicit draft save, content confirmation, whole-document publish/withdraw."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Document, Job, Problem, new_id, utcnow
from .analysis import missing_answer_paths
from .audit import record_audit
from .content import content_has_stem, flatten_content, normalize_content
from .errors import InvalidPatch, WorkflowError
from .guards import (
    active_write_jobs, check_revision, ensure_draft, ensure_no_active_writes,
    ensure_problem_draft, lock_document, retained_problem_filter,
)
from .service import _content, _invalidate_verifications, _meta, _touch, read_analysis


@dataclass(frozen=True)
class PublishReadiness:
    problem_count: int
    confirmed_count: int
    answer_complete_count: int
    blockers: tuple[dict[str, Any], ...]
    warnings: tuple[dict[str, Any], ...] = ()

    @property
    def can_publish(self) -> bool:
        return self.problem_count > 0 and not self.blockers

    def as_dict(self) -> dict[str, Any]:
        return {"problem_count": self.problem_count, "confirmed_count": self.confirmed_count,
                "answer_complete_count": self.answer_complete_count,
                "can_publish": self.can_publish, "publish_blockers": list(self.blockers),
                "warnings": list(self.warnings)}


def retained_problems(session: Session, document_id: str) -> list[Problem]:
    return list(session.scalars(select(Problem).where(
        Problem.document_id == document_id, retained_problem_filter())
        .order_by(Problem.order_index, Problem.created_at, Problem.id)
        .execution_options(populate_existing=True)))


def publish_readiness(session: Session, document: Document) -> PublishReadiness:
    problems = retained_problems(session, document.id)
    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    confirmed = complete = 0
    if not problems:
        blockers.append({"code": "empty_document", "detail": "试卷没有保留题目"})
    jobs = active_write_jobs(session, document.id)
    if jobs:
        blockers.append({"code": "active_write_tasks", "detail": "仍有排队、运行或取消中的任务",
                         "job_ids": [job.id for job in jobs]})
    seen_numbers: set[tuple[str, str]] = set()
    for problem in problems:
        try:
            _meta(problem)
            content = _content(problem)
            analysis = read_analysis(session, problem)
        except WorkflowError as exc:
            blockers.append({"code": exc.code, "detail": exc.detail["detail"], "problem_id": problem.id})
            continue
        if not content_has_stem(content):
            blockers.append({"code": "empty_problem_content", "detail": "题干为空", "problem_id": problem.id})
        if problem.confirmed_content_revision != problem.content_revision:
            blockers.append({"code": "content_not_confirmed", "detail": "当前内容版本尚未确认", "problem_id": problem.id})
        else:
            confirmed += 1
        missing = missing_answer_paths(analysis, content)
        if missing:
            blockers.append({"code": "answers_incomplete", "detail": "题目或保留小问答案不完整",
                             "problem_id": problem.id, "paths": missing})
        else:
            complete += 1
        hard_errors = content.get("hard_errors") or []
        if hard_errors:
            blockers.append({"code": "unresolved_content_errors", "detail": "内容仍有未处理硬错误",
                             "problem_id": problem.id, "errors": hard_errors})
        key = (problem.section or "", problem.number or "")
        if key[1] and key in seen_numbers:
            warnings.append({"code": "duplicate_printed_number", "detail": "同大题有重复印刷题号，不会自动改号",
                             "problem_id": problem.id})
        seen_numbers.add(key)
        if not analysis.get("knowledge") and not analysis.get("methods"):
            warnings.append({"code": "tags_missing", "detail": "未填写知识点或方法标签", "problem_id": problem.id})
        confidence = analysis.get("confidence")
        if isinstance(confidence, (int, float)) and confidence < 0.7:
            warnings.append({"code": "low_ai_confidence", "detail": "AI 信心较低，请人工复核", "problem_id": problem.id})
        if content.get("merged_source_ids"):
            warnings.append({"code": "merged_answers_require_review", "detail": "已合并题干；源题答案仍保留，请核对目标题最终答案",
                             "problem_id": problem.id})
    # Source extraction errors must be explicitly resolved in the source receipt,
    # not hidden just because the surviving questions have complete answers.
    if source_id := getattr(document, "source_ingest_job_id", None):
        source_job = session.get(Job, source_id)
        if source_job:
            try:
                detail = json.loads(source_job.detail_json or "{}")
            except (TypeError, ValueError):
                detail = {}
            hard_errors = detail.get("hard_errors") if isinstance(detail, Mapping) else None
            if hard_errors:
                blockers.append({"code": "unresolved_extraction_errors", "detail": "原提取任务仍有未处理硬错误",
                                 "job_id": source_id, "errors": hard_errors})
    return PublishReadiness(len(problems), confirmed, complete, tuple(blockers), tuple(warnings))


def patch_document(
    session: Session, document_id: str, patch: Mapping[str, Any], *,
    expected_revision: int | None, actor_id: str | None,
) -> Document:
    document = ensure_draft(session, document_id, expected_revision=expected_revision)
    unsupported = set(patch) - {"source_name", "subject"}
    if unsupported:
        raise WorkflowError(422, "unsupported_document_patch", "一般 PATCH 不能改变发布状态或文档身份",
                            fields=sorted(unsupported))
    changed = False
    if "source_name" in patch:
        name = str(patch["source_name"] or "").strip()
        if not name or len(name) > 255:
            raise WorkflowError(422, "invalid_document_name", "试卷名称须为 1–255 个字符")
        if name != document.source_name:
            document.source_name = name
            changed = True
    if "subject" in patch:
        subject = str(patch["subject"] or "").strip()
        if not subject or len(subject) > 32:
            raise WorkflowError(422, "invalid_subject", "学科无效")
        if subject != document.subject:
            document.subject = subject
            for problem in retained_problems(session, document.id):
                problem.subject = subject
                _touch(problem, document, ("content.subject",), source="manual", actor_id=actor_id, content_changed=True)
                _invalidate_verifications(session, problem)
            changed = True
    if changed:
        document.revision = int(document.revision or 0) + 1
        record_audit(session, "document.metadata.patch", actor_id=actor_id, document_id=document.id,
                     revision_after=document.revision, detail={"fields": list(patch)})
        session.flush()
    return document


def confirm_problem_content(
    session: Session, problem_id: str, *, expected_revision: int | None, actor_id: str | None,
) -> Problem:
    problem = ensure_problem_draft(session, problem_id, expected_revision=expected_revision)
    if not content_has_stem(_content(problem)):
        raise WorkflowError(422, "empty_problem_content", "题干为空，不能确认内容")
    if problem.confirmed_content_revision != problem.content_revision:
        problem.confirmed_content_revision = problem.content_revision
        problem.revision = int(problem.revision or 0) + 1
        document = session.get(Document, problem.document_id)
        document.revision = int(document.revision or 0) + 1
        record_audit(session, "problem.content.confirm", actor_id=actor_id, document_id=document.id,
                     problem_id=problem.id, revision_before=problem.revision - 1, revision_after=problem.revision,
                     detail={"content_revision": problem.content_revision})
        session.flush()
    return problem


def confirm_document_content(
    session: Session, document_id: str, problem_ids: Iterable[str] | None = None, *,
    expected_revision: int | None, actor_id: str | None,
    problem_revisions: Mapping[str, int] | None = None,
) -> Document:
    document = ensure_draft(session, document_id, expected_revision=expected_revision)
    problems = retained_problems(session, document.id)
    if problem_ids is not None:
        ids = set(problem_ids)
        if ids - {problem.id for problem in problems}:
            raise WorkflowError(422, "problem_document_mismatch", "确认题目必须属于该试卷且未被删除")
        problems = [problem for problem in problems if problem.id in ids]
    if not problems:
        raise WorkflowError(422, "empty_selection", "没有可确认的题目")
    for problem in problems:
        if problem_revisions is not None:
            check_revision(problem, problem_revisions.get(problem.id))
    if any(not content_has_stem(_content(problem)) for problem in problems):
        raise WorkflowError(422, "empty_problem_content", "所选题目中有空题干，未确认任何题目")
    changed = False
    for problem in problems:
        if problem.confirmed_content_revision != problem.content_revision:
            problem.confirmed_content_revision = problem.content_revision
            problem.revision = int(problem.revision or 0) + 1
            changed = True
    if changed:
        document.revision = int(document.revision or 0) + 1
        record_audit(session, "document.content.confirm", actor_id=actor_id, document_id=document.id,
                     revision_after=document.revision, detail={"problem_ids": [p.id for p in problems]})
        session.flush()
    return document


def publish_document(
    session: Session, document_id: str, *, expected_revision: int | None,
    actor_id: str | None, answers_confirmed: bool,
) -> Document:
    document = ensure_draft(session, document_id, expected_revision=expected_revision)
    if not answers_confirmed:
        raise WorkflowError(422, "final_answers_confirmation_required", "发布前须由老师明确确认最终答案")
    readiness = publish_readiness(session, document)
    if not readiness.can_publish:
        raise WorkflowError(409, "publish_blocked", "试卷暂不能发布", current_revision=int(document.revision or 0),
                            publish_blockers=list(readiness.blockers))
    document.publication_status = "published"
    document.published_at = utcnow()
    document.revision = int(document.revision or 0) + 1
    for problem in retained_problems(session, document.id):
        problem.status = "confirmed"  # A mirror, never used to determine visibility.
        problem.revision = int(problem.revision or 0) + 1
    record_audit(session, "document.publish", actor_id=actor_id, document_id=document.id,
                 revision_before=document.revision - 1, revision_after=document.revision,
                 detail={"confirm_final_answers": True, "problem_count": readiness.problem_count})
    session.flush()
    return document


def withdraw_document(
    session: Session, document_id: str, *, expected_revision: int | None, actor_id: str | None,
    reason: str | None = None,
) -> Document:
    document = lock_document(session, document_id)
    check_revision(document, expected_revision)
    if document.publication_status != "published":
        raise WorkflowError(409, "document_not_published", "试卷已经是草稿，无需退回",
                            current_revision=int(document.revision or 0))
    ensure_no_active_writes(session, document.id)
    document.publication_status = "draft"
    document.withdrawn_at = utcnow()
    document.revision = int(document.revision or 0) + 1
    for problem in retained_problems(session, document.id):
        problem.status = "draft"
        problem.revision = int(problem.revision or 0) + 1
    record_audit(session, "document.withdraw", actor_id=actor_id, document_id=document.id,
                 revision_before=document.revision - 1, revision_after=document.revision,
                 detail={"reason": reason, "student_policy": "hidden_preserve_user_items"})
    session.flush()
    return document


def archive_document(
    session: Session, document_id: str, *, expected_revision: int | None, actor_id: str | None,
    reason: str | None = None,
) -> Document:
    """Soft-archive a whole document: set archived_at, never physically delete.

    Published documents must be withdrawn first (409), so an archive never silently
    removes a live exam from students. Stable Problem IDs, user references, answers,
    jobs and usage facts are all preserved; the document only disappears from the
    default list and student reads until explicitly unarchived or queried with
    include_archived=true.
    """
    if not hasattr(Document, "archived_at"):
        raise WorkflowError(503, "workflow_contract_unavailable", "软归档字段尚未同步")
    document = lock_document(session, document_id)
    check_revision(document, expected_revision)
    if document.publication_status != "draft":
        raise WorkflowError(409, "document_published", "已发布试卷不能直接归档，请先整卷退回校验台",
                            current_revision=int(document.revision or 0))
    if document.archived_at is not None:
        raise WorkflowError(409, "document_already_archived", "试卷已归档",
                            current_revision=int(document.revision or 0))
    ensure_no_active_writes(session, document.id)
    document.archived_at = utcnow()
    document.archived_by = actor_id
    document.revision = int(document.revision or 0) + 1
    record_audit(session, "document.archive", actor_id=actor_id, document_id=document.id,
                 revision_before=document.revision - 1, revision_after=document.revision,
                 detail={"reason": reason, "soft_archive": True, "physical_delete": False,
                         "user_references_preserved": True})
    session.flush()
    return document


def create_manual_problem(
    session: Session, document_id: str, content: Mapping[str, Any], *,
    expected_revision: int | None, actor_id: str | None, section: str = "", number: str = "",
    order_index: int | None = None,
) -> Problem:
    document = ensure_draft(session, document_id, expected_revision=expected_revision)
    try:
        canonical = normalize_content(content)
    except InvalidPatch as exc:
        raise WorkflowError(422, exc.code, str(exc)) from exc
    if not content_has_stem(canonical):
        raise WorkflowError(422, "empty_problem_content", "补录题干不能为空")
    existing = retained_problems(session, document.id)
    next_index = max((problem.order_index for problem in existing), default=-1) + 1
    if order_index is not None and (isinstance(order_index, bool) or not isinstance(order_index, int) or order_index < 0):
        raise WorkflowError(422, "invalid_order_index", "排序必须是非负整数")
    problem_id = new_id()
    problem = Problem(id=problem_id, document_id=document.id, subject=document.subject,
                      source_key=f"manual:{problem_id}", section=section, number=number,
                      order_index=next_index if order_index is None else order_index,
                      content_json=canonical, stem_latex=flatten_content(canonical),
                      stem_text=flatten_content(canonical), status="draft", content_revision=1,
                      confirmed_content_revision=None, revision=0, field_meta_json={})
    session.add(problem)
    _touch(problem, document, ("content.stem",), source="manual", actor_id=actor_id)
    record_audit(session, "problem.manual.create", actor_id=actor_id, document_id=document.id,
                 problem_id=problem.id, revision_after=problem.revision,
                 detail={"source_key": problem.source_key})
    session.flush()
    return problem
