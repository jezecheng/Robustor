"""One publication authority and transaction guards for both old and new APIs."""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, exists, or_, select, update
from sqlalchemy.orm import Session

from ..models import Document, Job, Problem
from .errors import WorkflowError

ACTIVE_JOB_STATUSES = ("queued", "running", "cancel_requested")


def _contract(model, *fields: str) -> None:
    missing = [name for name in fields if not hasattr(model, name)]
    if missing:
        raise WorkflowError(503, "workflow_contract_unavailable", "工作流数据契约尚未同步",
                            model=model.__name__, missing_fields=missing)


def check_revision(entity: Any, expected_revision: int | None) -> None:
    if expected_revision is None:
        return  # Compatibility APIs without a form revision are still serialized.
    current = int(entity.revision or 0)
    if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 1:
        raise WorkflowError(422, "invalid_expected_revision", "expected_revision 必须是正整数")
    if current != expected_revision:
        raise WorkflowError(409, "revision_conflict", "数据已被修改，请保留本地编辑并刷新后重试",
                            current_revision=current)


def is_retained(problem: Problem) -> bool:
    return not getattr(problem, "deleted_at", None) and not getattr(problem, "merged_into_id", None)


def is_published(document: Document | None) -> bool:
    # In particular, old Problem.status=confirmed is NOT a visibility fallback.
    return bool(document and getattr(document, "publication_status", "draft") == "published"
                and not getattr(document, "deleted_at", None)
                and not getattr(document, "archived_at", None))


def retained_problem_filter():
    _contract(Problem, "deleted_at", "merged_into_id")
    return and_(Problem.deleted_at.is_(None), Problem.merged_into_id.is_(None))


def published_document_filter():
    _contract(Document, "publication_status")
    criteria = [Document.publication_status == "published"]
    if hasattr(Document, "deleted_at"):
        criteria.append(Document.deleted_at.is_(None))
    if hasattr(Document, "archived_at"):
        criteria.append(Document.archived_at.is_(None))
    return and_(*criteria)


def visible_problem_filter():
    return and_(retained_problem_filter(), exists(select(Document.id).where(
        Document.id == Problem.document_id, published_document_filter())))


def get_visible_document(session: Session, document_id: str, *, admin: bool = False) -> Document:
    document = session.scalar(select(Document).where(Document.id == document_id)
                              .execution_options(populate_existing=True))
    if document is None or getattr(document, "deleted_at", None) or not admin and not is_published(document):
        raise WorkflowError(404, "document_not_found", "文档不存在或暂时下架")
    return document


def get_visible_problem(session: Session, problem_id: str, *, admin: bool = False) -> Problem:
    problem = session.scalar(select(Problem).where(Problem.id == problem_id)
                             .execution_options(populate_existing=True))
    if problem is None or not is_retained(problem):
        raise WorkflowError(404, "problem_not_found", "题目不存在或暂时下架")
    get_visible_document(session, problem.document_id, admin=admin)
    return problem


def _reject_pending_edits(session: Session, model, entity_id: str) -> None:
    for instance in session.dirty:
        if isinstance(instance, model) and instance.id == entity_id and session.is_modified(instance):
            raise WorkflowError(409, "pending_workflow_changes", "请先完成当前事务；不能用旧会话覆盖工作流数据")


def lock_document(session: Session, document_id: str) -> Document:
    """Serialize publish, task admission and all writes on the same document row.

    A no-op UPDATE is deliberate: SQLite ignores SELECT FOR UPDATE, whereas this
    acquires its write transaction before refreshing any optimistic state. Other
    engines take the row write lock. No business revision is raised by the lock.
    Callers commit/rollback their own short transaction; never hold it over HTTP.
    """
    _contract(Document, "revision", "publication_status")
    _reject_pending_edits(session, Document, document_id)
    with session.no_autoflush:
        values = {"revision": Document.revision}
        if hasattr(Document, "updated_at"):
            values["updated_at"] = Document.updated_at
        result = session.execute(update(Document).where(Document.id == document_id)
                                 .values(**values)
                                 .execution_options(synchronize_session=False))
        if result.rowcount == 0:
            raise WorkflowError(404, "document_not_found", "文档不存在")
        document = session.scalar(select(Document).where(Document.id == document_id).with_for_update()
                                  .execution_options(populate_existing=True))
    if document is None or getattr(document, "deleted_at", None):
        raise WorkflowError(404, "document_not_found", "文档不存在")
    return document


def ensure_draft(
    session: Session, document_id: str | Document, *, expected_revision: int | None = None,
) -> Document:
    document = lock_document(session, document_id.id if isinstance(document_id, Document) else document_id)
    if document.publication_status != "draft":
        raise WorkflowError(409, "document_published", "已发布试卷只读，请先整卷退回校验台",
                            current_revision=int(document.revision or 0))
    check_revision(document, expected_revision)
    return document


def lock_problem(session: Session, problem_id: str, *, include_deleted: bool = False) -> tuple[Problem, Document]:
    _contract(Problem, "revision", "content_revision", "confirmed_content_revision", "content_json",
              "field_meta_json", "deleted_at", "merged_into_id")
    _reject_pending_edits(session, Problem, problem_id)
    with session.no_autoflush:
        document_id = session.scalar(select(Problem.document_id).where(Problem.id == problem_id))
    if document_id is None:
        raise WorkflowError(404, "problem_not_found", "题目不存在")
    document = lock_document(session, document_id)
    with session.no_autoflush:
        problem = session.scalar(select(Problem).where(Problem.id == problem_id).with_for_update()
                                 .execution_options(populate_existing=True))
    if problem is None or not include_deleted and not is_retained(problem):
        raise WorkflowError(404, "problem_not_found", "题目不存在或已删除")
    return problem, document


def ensure_problem_draft(
    session: Session, problem_id: str, *, expected_revision: int | None = None,
) -> Problem:
    problem, document = lock_problem(session, problem_id)
    if document.publication_status != "draft":
        raise WorkflowError(409, "document_published", "已发布试题只读，请先整卷退回校验台",
                            current_revision=int(problem.revision or 0))
    check_revision(problem, expected_revision)
    return problem


def published_problem_for_association(session: Session, problem_id: str) -> Problem:
    """Serialize student selection with withdrawal, without treating it as editing."""
    problem, document = lock_problem(session, problem_id)
    if not is_published(document):
        raise WorkflowError(404, "problem_not_found", "题目不存在或暂时下架")
    return problem


def active_write_jobs(session: Session, document_id: str) -> list[Job]:
    source_id = session.scalar(select(Document.source_ingest_job_id).where(Document.id == document_id))
    ownership = [Job.document_id == document_id]
    if source_id:
        ownership.append(Job.id == source_id)
    ownership.append(Job.problem_id.in_(select(Problem.id).where(Problem.document_id == document_id)))
    return list(session.scalars(select(Job).where(
        or_(*ownership), Job.status.in_(ACTIVE_JOB_STATUSES))
        .order_by(Job.created_at, Job.id).execution_options(populate_existing=True)))


def ensure_no_active_writes(session: Session, document_id: str) -> None:
    jobs = active_write_jobs(session, document_id)
    if jobs:
        raise WorkflowError(409, "active_write_tasks", "仍有排队、运行或取消中的任务，请等待或取消完成后重试",
                            job_ids=[job.id for job in jobs])


def active_problem_ids(session: Session, document_id: str) -> set[str]:
    import json

    ids: set[str] = set()
    for job in active_write_jobs(session, document_id):
        if problem_id := getattr(job, "problem_id", None):
            ids.add(problem_id)
            continue
        try:
            detail = json.loads(job.detail_json or "{}")
        except (TypeError, ValueError):
            detail = {}
        if isinstance(detail, dict) and detail.get("problem_id"):
            ids.add(str(detail["problem_id"]))
    return ids
