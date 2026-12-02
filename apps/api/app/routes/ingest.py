"""Admin-only single-file ingest compatibility; publication is never implicit.

New clients use /uploads/batches and the B1 workflow workbench.  Old confirmation
payloads identify questions by editable labels and are deliberately rejected
until adapted to B1's stable-ID/version confirmation contract.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse
from PIL import Image
from sqlalchemy.orm import Session

from ..db import get_session
from ..ingest import cancel_job as ingest_cancel
from ..ingest.payload import atomic_bytes, data_path, read_meta
from ..ingest.uploads import (
    MAX_UPLOAD_BYTES, UploadError, complete_batch, create_batch, receive_file,
    record_failure, source_name, supported_subject,
)
from ..models import Document, Job, JobLog, Problem, ProblemImage, User, new_id
from ..schemas import (
    IngestConfirmRequest, IngestConfirmResponse, IngestJobBrief, IngestJobDetail,
    IngestPreviewProblem, IngestPreviewResponse, IngestResponse,
    UploadBatchCompleteIn, UploadBatchCreateIn, UploadFileIn, utc_isoformat,
)
from ..tasks.state import execution_status
from .auth import require_admin

router = APIRouter(prefix="/exam/ingest", tags=["ingest"], dependencies=[Depends(require_admin)])


def _reject(status: int, code: str, detail: str) -> None:
    raise HTTPException(status_code=status, detail={"code": code, "detail": detail})


def _ensure_supported_subject(subject: str) -> str:
    try:
        return supported_subject(subject)
    except UploadError as error:
        raise HTTPException(error.status, detail=error.error.model_dump(exclude_none=True)) from error


def _job(session: Session, job_id: str) -> Job:
    job = session.get(Job, job_id)
    if job is None:
        _reject(404, "task_not_found", "任务不存在")
    return job


def _job_to_brief(job: Job, meta: dict) -> IngestJobBrief:
    return IngestJobBrief(
        id=job.id, kind=job.job_kind or "ingest", status=job.status,
        stage=job.stage, progress=job.progress,
        source_name=str(meta.get("source_name") or "未命名试卷"),
        created_at=job.created_at, updated_at=job.updated_at, error=job.error,
    )


def _job_to_detail(job: Job, meta: dict, session: Session) -> IngestJobDetail:
    document = session.get(Document, job.document_id) if job.document_id else None
    children = session.query(Job).filter(Job.parent_job_id == job.id).all()
    summary = None
    if children:
        summary = {
            "total": len(children),
            "done": sum(execution_status(child.status) == "succeeded" for child in children),
            "failed": sum(child.status in ("failed", "partial_failed", "interrupted") for child in children),
            "running": sum(child.status in ("queued", "running", "cancel_requested") for child in children),
        }
    return IngestJobDetail(
        **_job_to_brief(job, meta).model_dump(), document_id=job.document_id or None,
        page_count=document.page_count if document else 0,
        problem_count=session.query(Problem).filter(Problem.document_id == job.document_id, Problem.deleted_at.is_(None)).count() if document else 0,
        token_input=job.token_input, token_output=job.token_output, children_summary=summary,
    )


@router.post("", response_model=IngestResponse)
async def create_ingest(
    file: UploadFile = File(...), mode: Literal["full", "wrong"] = Form("full"),
    subject: str = Form(""), admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    """Legacy one-file entry using the same durable draft/receipt path."""
    operation_id = None
    file_id, name = new_id(), "未命名文件"
    try:
        name = source_name(file.filename)
        subject = supported_subject(subject)
        content = bytearray()
        while chunk := await file.read(1024 * 1024):
            content.extend(chunk)
            if len(content) > MAX_UPLOAD_BYTES:
                raise UploadError(413, "upload_too_large", "文件超过允许的上传大小")
        batch = create_batch(session, admin.id, UploadBatchCreateIn(
            client_idempotency_key=f"legacy-ingest-{new_id()}",
            files=[UploadFileIn(file_client_id=file_id, source_name=name, size_bytes=len(content))],
        ))
        operation_id = batch.operation_id
        item = receive_file(session, operation_id, admin.id, file_client_id=file_id,
                            name=name, content=bytes(content), subject=subject, mode=mode, pdf_only=False)
        complete_batch(session, operation_id, admin.id, UploadBatchCompleteIn())
        return IngestResponse(job_id=item.job_id, source_name=name, status="queued")
    except UploadError as error:
        session.rollback()
        if operation_id:
            try:
                record_failure(session, operation_id, admin.id, file_id, name, error.error)
                complete_batch(session, operation_id, admin.id, UploadBatchCompleteIn(failed_file_client_ids=[file_id]))
            except Exception:
                session.rollback()
        return JSONResponse(status_code=error.status, content=error.error.model_dump(exclude_none=True))
    finally:
        await file.close()


@router.get("/jobs", response_model=list[IngestJobBrief])
def list_ingest_jobs(limit: int = Query(20, ge=1, le=100), session: Session = Depends(get_session)):
    """Legacy capped list; new paginated listings are provided by B3 /tasks."""
    jobs = session.query(Job).filter(Job.job_kind == "ingest", Job.parent_job_id.is_(None)).order_by(Job.created_at.desc(), Job.id.desc()).limit(limit).all()
    return [_job_to_brief(job, read_meta(job.id)) for job in jobs]


@router.get("/jobs/{job_id}", response_model=IngestJobDetail)
def get_ingest_job(job_id: str, session: Session = Depends(get_session)):
    return _job_to_detail(_job(session, job_id), read_meta(job_id), session)


@router.get("/jobs/{job_id}/logs")
def get_ingest_logs(job_id: str, after: int = Query(0, ge=0), limit: int = Query(500, ge=1, le=2000), session: Session = Depends(get_session)):
    _job(session, job_id)
    rows = session.query(JobLog).filter(JobLog.job_id == job_id, JobLog.seq > after).order_by(JobLog.seq, JobLog.id).limit(limit).all()
    return {"logs": [{"seq": row.seq, "level": row.level, "message": row.message, "created_at": utc_isoformat(row.created_at)} for row in rows]}


@router.get("/jobs/{job_id}/preview", response_model=IngestPreviewResponse)
def get_ingest_preview(job_id: str, session: Session = Depends(get_session)):
    job = _job(session, job_id)
    if execution_status(job.status) not in ("succeeded", "partial_failed"):
        _reject(409, "extraction_not_ready", "题目尚未完成提取，请在任务中心查看进度")
    meta = read_meta(job_id)
    result = meta.get("extract_result") or {}
    problems = []
    for item in result.get("problems") or []:
        problem = session.get(Problem, item.get("problem_id")) if item.get("problem_id") else None
        content = problem.content_json if problem and problem.content_json else item
        # M0 legacy DTO needs the optional identity fields added by the shared
        # owner.  Supplying them here also keeps this adapter ready for that sync.
        problems.append(IngestPreviewProblem(
            page=int(item.get("page") or 1),
            problem_id=problem.id if problem else item.get("problem_id"),
            source_key=problem.source_key if problem else item.get("source_key"),
            expected_revision=problem.revision if problem else item.get("expected_revision"),
            number=problem.number if problem else str(item.get("number") or ""),
            section=problem.section if problem else str(item.get("section") or ""),
            stem=str(content.get("stem") or ""), letter=content.get("letter"), title=content.get("title"),
            sub_questions=content.get("parts") or content.get("sub_questions") or [],
            has_figure=bool(item.get("has_figure")), figure_desc=content.get("figure_desc"),
        ))
    return IngestPreviewResponse(
        job_id=job_id, source_name=str(meta.get("source_name") or "未命名试卷"),
        subject=str(meta.get("subject") or "math"), page_count=len(result.get("page_images") or []),
        page_images=result.get("page_images") or [], problems=problems, errors=result.get("errors") or [],
    )


def do_confirm(
    job_id: str, document_id: str, source_name: str, problems: list[dict],
    figures: dict[str, list[str]], absorbed_numbers: list[str], selected_as_wrong: list[str],
    session: Session,
) -> dict:
    """Never match/delete/publish by printed number or stem.

    B1's actual stable-ID/content-version save/confirm service is the only
    supported target for the follow-up adapter.  Until that interface is
    supplied, fail closed rather than silently accepting stale legacy edits.
    """
    _reject(409, "workflow_confirmation_required", "请进入试卷校验台，按稳定题目 ID 保存并确认内容；确认内容不会发布试卷")


@router.post("/jobs/{job_id}/confirm", response_model=IngestConfirmResponse)
def confirm_ingest(job_id: str, request: IngestConfirmRequest, session: Session = Depends(get_session)):
    job = _job(session, job_id)
    if not job.document_id:
        _reject(409, "document_not_ready", "关联试卷尚未就绪")
    return do_confirm(job_id, job.document_id, str(read_meta(job_id).get("source_name") or ""),
                      [problem.model_dump() for problem in request.problems], request.figures,
                      request.absorbed_numbers, request.selected_as_wrong, session)


def _attach_figures(session: Session, problem: Problem, figure_list: list[str] | None) -> None:
    """Legacy helper: validated images only; never remove existing images."""
    document = session.get(Document, problem.document_id, populate_existing=True)
    if document is None or document.publication_status != "draft":
        _reject(409, "published_read_only", "已发布试卷必须先退回校验台")
    existing = {image.image_path for image in session.query(ProblemImage).filter(ProblemImage.problem_id == problem.id).all()}
    for index, value in enumerate(figure_list or []):
        if not value or value in existing:
            continue
        if not value.startswith("data:image/"):
            _reject(422, "invalid_image_source", "配图必须使用本题已验证的图片或新上传图片")
        try:
            header, encoded = value.split(",", 1)
            if ";base64" not in header or len(encoded) > 12 * 1024 * 1024:
                raise ValueError("invalid image")
            content = base64.b64decode(encoded, validate=True)
            with Image.open(io.BytesIO(content)) as image:
                kind = image.format
                image.verify()
            if kind not in ("PNG", "JPEG", "WEBP"):
                raise ValueError("unsupported image")
        except Exception as error:
            raise HTTPException(422, detail={"code": "invalid_image", "detail": "配图内容无效或超过大小上限"}) from error
        extension = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}[kind]
        digest = hashlib.sha256(content).hexdigest()[:16]
        relative = f"media/figures/{problem.id}_{index}_{digest}.{extension}"
        if relative in existing:
            continue
        atomic_bytes(data_path(relative), content)
        session.add(ProblemImage(problem_id=problem.id, image_path=relative, caption=f"配图{index + 1}", sort_order=index))
        existing.add(relative)


@router.post("/jobs/{job_id}/cancel")
def cancel_ingest(job_id: str, session: Session = Depends(get_session)):
    job = _job(session, job_id)
    if not ingest_cancel(job_id):
        _reject(409, "task_not_active", "任务已结束，无法请求取消")
    session.refresh(job)
    return {"success": True, "job": _job_to_brief(job, read_meta(job_id)).model_dump(),
            "message": "取消请求已发送，尚未保证中止" if job.status == "cancel_requested" else "任务已取消"}


@router.delete("/jobs/{job_id}")
def delete_ingest(job_id: str, cascade: bool = Query(False), session: Session = Depends(get_session)):
    _job(session, job_id)
    _reject(409, "task_history_preserved", "任务、原文件与请求历史需保留；请通过校验台管理草稿，不支持旧级联删除入口")


@router.get("/jobs/{job_id}/children")
def get_ingest_children(job_id: str, session: Session = Depends(get_session)):
    _job(session, job_id)
    children = session.query(Job).filter(Job.parent_job_id == job_id).order_by(Job.created_at, Job.id).all()
    result = []
    for job in children:
        try:
            detail = json.loads(job.detail_json or "{}")
        except (ValueError, TypeError):
            detail = {}
        problem_id = job.problem_id or detail.get("problem_id")
        problem = session.get(Problem, problem_id) if problem_id else None
        result.append({"id": job.id, "status": job.status, "progress": job.progress, "error": job.error,
                       "token_input": job.token_input, "token_output": job.token_output,
                       "problem_id": problem_id, "problem_stem": problem.stem_latex[:50] if problem else "",
                       "created_at": utc_isoformat(job.created_at), "updated_at": utc_isoformat(job.updated_at)})
    return result
