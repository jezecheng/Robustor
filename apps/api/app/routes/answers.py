"""Teacher-only real image-answer and independent saved-answer opinion APIs."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..answers.errors import AnswerError
from ..answers.inputs import parse_recognition_form
from ..answers.registry import enqueue_recognition, enqueue_verification
from ..answers.service import (
    apply_recognition, create_recognition, create_verification, recognition_out,
    skip_verification, verification_out,
)
from ..db import get_session
from ..models import User
from ..schemas import RecognitionApplyIn, RecognitionOut, VerificationOut, VerificationSkipIn, VerifyIn
from .auth import require_admin


class AnswerRoute(APIRoute):
    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def guarded(request: Request) -> Response:
            try:
                response = await handler(request)
            except AnswerError as error:
                response = JSONResponse(error.as_dict(), status_code=error.status_code)
            except HTTPException as error:
                if not isinstance(error.detail, dict) or "code" not in error.detail:
                    raise
                response = JSONResponse(error.detail, status_code=error.status_code, headers=error.headers)
            except SQLAlchemyError:
                response = JSONResponse({"code": "answer_transaction_unavailable",
                    "detail": "答案事务保存不可用，请查询已有回执；不会自动重复模型请求"}, status_code=409)
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response

        return guarded


router = APIRouter(prefix="/answers", tags=["answers"], route_class=AnswerRoute)

_MULTIPART = {
    "requestBody": {
        "required": True,
        "content": {"multipart/form-data": {"schema": {
            "type": "object", "additionalProperties": False, "required": ["expected_revision"],
            "properties": {
                "files": {"type": "array", "items": {"type": "string", "format": "binary"}},
                "data_urls": {"type": "array", "items": {"type": "string"}, "description": "重复图片 base64 data URL；不读取外部链接"},
                "document_id": {"type": "string"}, "problem_id": {"type": "string"},
                "part_id": {"type": "string", "pattern": "^[A-Za-z0-9_-]+$", "maxLength": 64},
                "expected_revision": {"type": "integer", "minimum": 1},
                "client_idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128},
            },
        }}},
    },
}


def _dispatch(job_id: str, callback, *, receipt_id: str) -> None:
    try:
        accepted = callback(job_id)
    except Exception as error:
        raise AnswerError(409, "answer_dispatch_not_confirmed", "已保存答案回执，但统一队列未确认接收，请查询任务而非重复上传",
                          recognition_or_verification_id=receipt_id, job_id=job_id) from error
    if not accepted:
        raise AnswerError(409, "answer_dispatch_not_confirmed", "已保存答案回执，统一队列未返回新接收确认，请查询任务状态",
                          recognition_or_verification_id=receipt_id, job_id=job_id)


@router.post("/recognize", response_model=RecognitionOut, status_code=202, openapi_extra=_MULTIPART)
async def recognize(request: Request, admin: User = Depends(require_admin), session: Session = Depends(get_session)):
    # Auth dependencies resolve before reading/spooling any teacher image bytes.
    payload = await parse_recognition_form(request)
    return await run_in_threadpool(_recognize_receipt, session, payload, admin.id)


def _recognize_receipt(session: Session, payload, actor_id: str):
    try:
        admission = create_recognition(session, payload, actor_id=actor_id)
        session.commit()
    except Exception:
        session.rollback()
        raise
    if admission.created:
        _dispatch(admission.job_id, enqueue_recognition, receipt_id=admission.id)
    return recognition_out(session, admission.id)


@router.get("/recognitions/{recognition_id}", response_model=RecognitionOut)
def get_recognition(recognition_id: str, admin: User = Depends(require_admin), session: Session = Depends(get_session)):
    return recognition_out(session, recognition_id)


@router.post("/recognitions/{recognition_id}/apply", response_model=RecognitionOut)
def apply(recognition_id: str, payload: RecognitionApplyIn, admin: User = Depends(require_admin), session: Session = Depends(get_session)):
    try:
        apply_recognition(session, recognition_id, payload, actor_id=admin.id)
        session.commit()
    except Exception:
        session.rollback()
        raise
    return recognition_out(session, recognition_id)


@router.post("/verify", response_model=VerificationOut, status_code=202)
def verify(payload: VerifyIn, admin: User = Depends(require_admin), session: Session = Depends(get_session)):
    try:
        admission = create_verification(session, payload, actor_id=admin.id)
        session.commit()
    except Exception:
        session.rollback()
        raise
    _dispatch(admission.job_id, enqueue_verification, receipt_id=admission.id)
    return verification_out(session, admission.id)


@router.post("/verification/skip", response_model=VerificationOut)
def skip(payload: VerificationSkipIn, admin: User = Depends(require_admin), session: Session = Depends(get_session)):
    try:
        identity = skip_verification(session, payload, actor_id=admin.id)
        session.commit()
    except Exception:
        session.rollback()
        raise
    return verification_out(session, identity)
