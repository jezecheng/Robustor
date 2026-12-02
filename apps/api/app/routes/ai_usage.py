"""Teacher-only request attempts, shared FilterSpec summaries and controlled debugging."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import AiOperation, AiUsageLog
from ..observability.debug import DebugStore, DebugUnavailable
from ..observability.filters import FilterSpec, filter_spec
from ..observability.queries import request_out, request_page, usage_summary
from ..observability.redaction import redact
from ..schemas import AiRequestDetailOut, AiRequestListOut, AiUsageSummaryV3Out
from .auth import require_admin

router = APIRouter(tags=["ai-usage"], dependencies=[Depends(require_admin)])


@router.get("/ai-usage/summary", response_model=AiUsageSummaryV3Out)
def ai_usage_summary(spec: FilterSpec = Depends(filter_spec), bucket: Literal["day", "month"] | None = None,
                     session: Session = Depends(get_session), response: Response = None):
    if response is not None:
        response.headers["Cache-Control"] = "no-store"
    return usage_summary(session, spec, bucket=bucket)


@router.get("/ai-usage/requests", response_model=AiRequestListOut)
def ai_usage_requests(spec: FilterSpec = Depends(filter_spec), page: int = Query(1, ge=1),
                      size: int = Query(20, ge=1, le=200), session: Session = Depends(get_session), response: Response = None):
    if response is not None:
        response.headers["Cache-Control"] = "no-store"
    return request_page(session, spec, page=page, size=size)


def _request(session: Session, request_id: str):
    row = session.get(AiUsageLog, request_id)
    if row is None:
        raise HTTPException(404, detail={"code": "request_not_found", "detail": "请求记录不存在"})
    snapshot = row.request_snapshot_json or {}
    if row.record_kind in ("fixture_replay", "qa_replay", "context_fixture") or snapshot.get("fixture_replay") or snapshot.get("execution_mode") in ("fixture_replay", "qa_replay", "context_fixture"):
        raise HTTPException(404, detail={"code": "request_not_found", "detail": "私有 fixture 回放不是 Provider HTTP 请求记录"})
    operation = session.get(AiOperation, row.operation_id) if row.operation_id else None
    return row, operation


@router.get("/ai-usage/requests/{request_id}", response_model=AiRequestDetailOut)
def ai_request_detail(request_id: str, session: Session = Depends(get_session), response: Response = None):
    if response is not None:
        response.headers["Cache-Control"] = "no-store"
    row, operation = _request(session, request_id)
    return request_out(row, operation)


def _debug_snapshot(session: Session, request_id: str):
    row, operation = _request(session, request_id)
    if row.record_kind != "http_attempt" or not row.debug_path:
        raise HTTPException(404, detail={"code": "debug_not_available", "detail": "此历史记录没有真实 HTTP 调试快照"})
    try:
        return row, operation, DebugStore().read(request_id)
    except (OSError, ValueError, DebugUnavailable) as exc:
        raise HTTPException(404, detail={"code": "debug_not_available", "detail": "调试快照不可用"}) from exc


@router.get("/ai-usage/requests/{request_id}/debug", response_model=AiRequestDetailOut)
def ai_request_debug(request_id: str, session: Session = Depends(get_session), response: Response = None):
    if response is not None:
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
    row, operation, snapshot = _debug_snapshot(session, request_id)
    result = request_out(row, operation)
    request = snapshot.get("request", {})
    parameters = dict(result.get("request_parameters") or {})
    for message in request.get("payload", {}).get("messages", []):
        if not isinstance(message, dict) or message.get("role") not in ("system", "user"):
            continue
        content = message.get("content")
        if isinstance(content, list):
            content = "\n".join(str(item.get("text") or "") for item in content if isinstance(item, dict) and item.get("type") == "text")
        parameters["system_prompt" if message["role"] == "system" else "user_prompt"] = str(content or "")
    stored_response = snapshot.get("response", {})
    body = stored_response.get("body")
    choices = body.get("choices") if isinstance(body, dict) else None
    first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    message = first.get("message") if isinstance(first.get("message"), dict) else {}
    result.update(request_parameters=redact(parameters), response={
        "finish_reason": first.get("finish_reason"), "response_text": str(message.get("content") or "") or None,
        "payload": redact(body) if isinstance(body, dict) else redact(stored_response) if stored_response.get("truncated") else None,
    })
    return result


@router.get("/ai-usage/requests/{request_id}/debug.zip")
def ai_request_debug_zip(request_id: str, session: Session = Depends(get_session)):
    _debug_snapshot(session, request_id)
    try:
        content = DebugStore().zip(request_id)
    except (OSError, ValueError, DebugUnavailable) as exc:
        raise HTTPException(404, detail={"code": "debug_not_available", "detail": "调试快照不可用"}) from exc
    return Response(content, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="ai-request-{request_id}.zip"',
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
    })
