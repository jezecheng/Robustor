"""Teacher-only task reads and type-correct pool dispatch (B2 owns workers)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import User
from ..observability.filters import FilterSpec, filter_spec
from ..schemas import TaskEventListOut, TaskListOut, TaskOut, TaskRetryIn
from ..tasks import controller
from ..tasks.read import task_events, task_out, task_page
from .auth import require_admin

router = APIRouter(tags=["tasks"], dependencies=[Depends(require_admin)])


@router.get("/tasks", response_model=TaskListOut)
def list_tasks(spec: FilterSpec = Depends(filter_spec), page: int = Query(1, ge=1),
               size: int = Query(20, ge=1, le=200), session: Session = Depends(get_session)):
    return task_page(session, spec, page=page, size=size, pools=controller.queue_snapshot(session))


@router.get("/tasks/{job_id}", response_model=TaskOut)
def get_task(job_id: str, children_page: int = Query(1, ge=1), children_size: int = Query(20, ge=1, le=200),
             session: Session = Depends(get_session)):
    return task_out(session, job_id, children_page=children_page, children_size=children_size,
                    pools=controller.queue_snapshot(session))


@router.get("/tasks/{job_id}/events", response_model=TaskEventListOut)
def get_events(job_id: str, after_seq: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=200),
               include_descendants: bool = False, after_id: int | None = Query(None, ge=0),
               session: Session = Depends(get_session)):
    return task_events(session, job_id, after_seq=after_seq, limit=limit,
                       include_descendants=include_descendants, after_id=after_id)


@router.post("/tasks/{job_id}/cancel", response_model=TaskOut, status_code=202)
def cancel_task(job_id: str, session: Session = Depends(get_session)):
    controller.cancel(session, job_id)
    session.expire_all()
    return task_out(session, job_id, pools=controller.queue_snapshot(session))


@router.post("/tasks/{job_id}/retry", response_model=TaskOut, status_code=202)
def retry_task(job_id: str, body: TaskRetryIn, admin: User = Depends(require_admin),
               session: Session = Depends(get_session)):
    new_id = controller.retry(session, job_id, body, actor_id=admin.id)
    session.expire_all()
    return task_out(session, new_id, pools=controller.queue_snapshot(session))
