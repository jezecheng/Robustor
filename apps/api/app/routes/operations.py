"""Operation details aggregate the matching requests, not unrelated batch documents."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..db import get_session
from ..observability.filters import FilterSpec, filter_spec
from ..schemas import OperationOut
from ..tasks.read import operation_out
from ..tasks import controller
from .auth import require_admin

router = APIRouter(tags=["operations"], dependencies=[Depends(require_admin)])


@router.get("/operations/{operation_id}", response_model=OperationOut)
def get_operation(operation_id: str, spec: FilterSpec = Depends(filter_spec),
                  page: int = Query(1, ge=1), size: int = Query(100, ge=1, le=200),
                  session: Session = Depends(get_session)):
    return operation_out(session, operation_id, spec.scoped(operation_id=operation_id), page=page, size=size,
                         pools=controller.queue_snapshot(session))
