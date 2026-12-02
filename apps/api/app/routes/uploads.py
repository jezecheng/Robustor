"""Admin batch receipt API; HTTP upload completion never waits for extraction."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from ..db import get_session
from ..ingest.uploads import (
    MAX_UPLOAD_BYTES,
    UploadError,
    complete_batch,
    create_batch,
    get_batch,
    receive_file,
    received_item,
    record_failure,
    source_name,
)
from ..models import User
from ..schemas import UploadBatchCompleteIn, UploadBatchCreateIn, UploadBatchOut, UploadItemOut
from .auth import require_admin

router = APIRouter(prefix="/uploads/batches", tags=["uploads"])


def _error(session: Session, error: UploadError) -> JSONResponse:
    session.rollback()
    return JSONResponse(status_code=error.status, content=error.error.model_dump(exclude_none=True))


@router.post("", response_model=UploadBatchOut, status_code=201)
def post_batch(request: UploadBatchCreateIn, admin: User = Depends(require_admin), session: Session = Depends(get_session)):
    try:
        return create_batch(session, admin.id, request)
    except UploadError as error:
        return _error(session, error)
    except SQLAlchemyError:
        return _error(session, UploadError(503, "upload_registration_failed", "上传批次回执暂不可用，请稍后重试"))


@router.get("/{operation_id}", response_model=UploadBatchOut)
def batch_receipt(operation_id: str, admin: User = Depends(require_admin), session: Session = Depends(get_session)):
    try:
        return get_batch(session, operation_id, admin.id)
    except UploadError as error:
        return _error(session, error)
    except SQLAlchemyError:
        return _error(session, UploadError(503, "upload_registration_failed", "上传批次回执暂不可用，请稍后查询"))


@router.post("/{operation_id}/files", response_model=UploadItemOut, status_code=202)
async def post_file(
    operation_id: str,
    file_client_id: str = Form(..., min_length=1, max_length=128),
    file: UploadFile = File(...),
    subject: str = Form(""),
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    name = "未命名 PDF"
    try:
        # Do not re-read, rewrite or re-enqueue a successfully received file.
        existing = received_item(session, operation_id, admin.id, file_client_id)
        if existing is not None:
            if file.filename and source_name(file.filename) != existing.source_name:
                raise UploadError(409, "file_identity_conflict", "文件标识与已收到的文件名不一致，请查询原回执")
            return existing
        name = source_name(file.filename)
        content = bytearray()
        while chunk := await file.read(1024 * 1024):
            content.extend(chunk)
            if len(content) > MAX_UPLOAD_BYTES:
                raise UploadError(413, "upload_too_large", "PDF 超过允许的上传大小")
        return await run_in_threadpool(
            receive_file,
            session,
            operation_id,
            admin.id,
            file_client_id=file_client_id,
            name=name,
            content=bytes(content),
            subject=subject,
        )
    except UploadError as error:
        session.rollback()
        try:
            record_failure(session, operation_id, admin.id, file_client_id, name, error.error)
        except Exception:
            session.rollback()
        return _error(session, error)
    except (SQLAlchemyError, OSError):
        return _error(session, UploadError(503, "upload_registration_failed", "上传回执暂不可用，未重复启动处理；请稍后查询批次"))
    finally:
        await file.close()


@router.post("/{operation_id}/complete", response_model=UploadBatchOut)
def post_complete(
    operation_id: str,
    request: UploadBatchCompleteIn,
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    try:
        return complete_batch(session, operation_id, admin.id, request)
    except UploadError as error:
        return _error(session, error)
    except SQLAlchemyError:
        return _error(session, UploadError(503, "upload_registration_failed", "上传批次收尾回执暂不可用，请稍后重试"))
