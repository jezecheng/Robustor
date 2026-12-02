"""Legacy document APIs with authoritative publication and teacher guards."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_session
from ..jobs import create_job, job_to_out, latest_job, run_job
from ..models import Document, Page, Problem, ProblemTag, Region, Tag, User
from ..schemas import (
    AnalyzeDocumentOut, DocumentCreated, DocumentListItem, DocumentOut, DocumentRename, JobOut, PageOut, RegionOut,
)
from ..storage import Storage
from ..workflow.assets import MAX_IMAGE_BYTES, validated_image_bytes
from ..workflow.errors import WorkflowError
from ..workflow.generation import dispatch_generation, prepare_generation
from ..workflow.guards import (
    ensure_draft, ensure_no_active_writes, get_visible_document, published_document_filter, retained_problem_filter,
)
from ..workflow.lifecycle import patch_document
from .auth import get_current_user, require_admin

router = APIRouter(tags=["documents"])


def _page_out(page: Page, region_count: int) -> PageOut:
    return PageOut(id=page.id, document_id=page.document_id, idx=page.idx, image_path=page.image_path,
                   cleaned_image_path=page.cleaned_image_path, width=page.width, height=page.height,
                   rotation=page.rotation, status=page.status, region_count=region_count)


@router.post("/documents", response_model=DocumentCreated, status_code=201)
async def create_document(
    background_tasks: BackgroundTasks, files: list[UploadFile] | None = File(None), subject: str = Form("math"),
    admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> DocumentCreated:
    """Keep the legacy image pipeline; it can create drafts only, never publish."""
    uploads = files or []
    if not uploads:
        raise WorkflowError(422, "empty_upload", "至少上传一张图片（字段名 files）")
    document = Document(subject=subject, source_name=uploads[0].filename or "", page_count=len(uploads),
                        publication_status="draft", created_by=admin.id)
    session.add(document)
    session.flush()
    storage = Storage()
    for idx, upload in enumerate(uploads, start=1):
        data = await upload.read(MAX_IMAGE_BYTES + 1)
        if not data:
            raise WorkflowError(422, "empty_upload_file", "上传图片不能为空")
        data = validated_image_bytes(data)
        rel, width, height = storage.save_page(document.id, idx, data)
        session.add(Page(document_id=document.id, idx=idx, image_path=rel, width=width, height=height, status="pending"))
    session.commit()
    job = create_job(session, document.id)
    background_tasks.add_task(run_job, job.id)
    return DocumentCreated(document_id=document.id, job_id=job.id)


def _document_stage(session: Session, document_id: str) -> str:
    grades = list(session.scalars(select(Tag.grade).join(ProblemTag, ProblemTag.tag_id == Tag.id)
                                  .join(Problem, Problem.id == ProblemTag.problem_id)
                                  .where(Problem.document_id == document_id, retained_problem_filter(), Tag.grade.is_not(None))))
    if not grades:
        return "unknown"
    grades.sort()
    median = grades[len(grades) // 2]
    return "primary" if median <= 6 else "junior" if median <= 9 else "senior"


def _list_item(session: Session, document: Document) -> DocumentListItem:
    return DocumentListItem(id=document.id, subject=document.subject, source_name=document.source_name,
                            page_count=document.page_count, created_at=document.created_at,
                            problem_count=session.query(Problem).filter(Problem.document_id == document.id, retained_problem_filter()).count(),
                            stage=_document_stage(session, document.id))


@router.get("/documents", response_model=list[DocumentListItem])
def list_documents(user: User = Depends(get_current_user), session: Session = Depends(get_session)) -> list[DocumentListItem]:
    # No Problem.status fallback, not even for a stale confirmed/approved row.
    documents = session.scalars(select(Document).where(published_document_filter())
                                .order_by(Document.created_at.desc(), Document.id.desc()))
    return [_list_item(session, document) for document in documents]


@router.get("/documents/{document_id}", response_model=DocumentOut)
def get_document(
    document_id: str, user: User = Depends(get_current_user), session: Session = Depends(get_session),
) -> DocumentOut:
    document = get_visible_document(session, document_id, admin=user.role == "admin")
    counts = dict(session.execute(select(Region.page_id, func.count(Region.id)).where(Region.document_id == document_id)
                                  .group_by(Region.page_id)).all())
    pages = session.scalars(select(Page).where(Page.document_id == document_id).order_by(Page.idx, Page.id))
    # Job details are teacher-only, even when the document itself is published.
    job = latest_job(session, document_id) if user.role == "admin" else None
    return DocumentOut(id=document.id, subject=document.subject, source_name=document.source_name,
                       page_count=document.page_count, created_at=document.created_at,
                       pages=[_page_out(page, counts.get(page.id, 0)) for page in pages],
                       job=job_to_out(job) if job else None)


@router.patch("/documents/{document_id}", response_model=DocumentListItem)
def rename_document(
    document_id: str, payload: DocumentRename, expected_revision: int | None = Query(None, ge=1),
    admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> DocumentListItem:
    document = patch_document(session, document_id, {"source_name": payload.source_name},
                              expected_revision=expected_revision, actor_id=admin.id)
    session.commit()
    return _list_item(session, document)


@router.post("/documents/{document_id}/analyze", response_model=AnalyzeDocumentOut)
def analyze_document(
    document_id: str, admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> AnalyzeDocumentOut:
    plan = prepare_generation(session, document_id)
    result = dispatch_generation(session, plan, actor_id=admin.id)
    return AnalyzeDocumentOut(queued=len(plan.problem_ids), skipped_manual=0,
                              skipped_active=sum(item["code"] == "active_write_task" for item in plan.skipped), job_id=result.job_id)


@router.delete("/documents/{document_id}", status_code=204)
def delete_document(
    document_id: str, delete_problems: bool = Query(True), expected_revision: int | None = Query(None, ge=1),
    admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> None:
    document = ensure_draft(session, document_id, expected_revision=expected_revision)
    ensure_no_active_writes(session, document.id)
    # M0 has no document tombstone. Hard deletion would orphan stable Problem,
    # user items and source/usage facts. Do not pretend a partial cascade is safe.
    raise WorkflowError(409, "document_archive_contract_required", "整卷删除暂不可用：须先接入保留用户关联与用量的软归档契约")


@router.get("/documents/{document_id}/job", response_model=JobOut)
def get_latest_job(
    document_id: str, admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> JobOut:
    get_visible_document(session, document_id, admin=True)
    job = latest_job(session, document_id)
    if job is None:
        raise WorkflowError(404, "job_not_found", "该文档还没有任务")
    return job_to_out(job)


@router.get("/documents/{document_id}/regions", response_model=list[RegionOut])
def list_regions(
    document_id: str, admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> list[RegionOut]:
    get_visible_document(session, document_id, admin=True)
    rows = session.scalars(select(Region).join(Page, Page.id == Region.page_id).where(Region.document_id == document_id)
                           .order_by(Page.idx, Region.order_idx, Region.id))
    return [RegionOut.model_validate(row) for row in rows]
