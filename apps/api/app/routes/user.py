"""Personal notes/reviews survive withdrawal without exposing the editing draft."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import Document, Problem, User, UserWrongProblem, utcnow
from ..schemas import APIModel
from ..workflow.errors import WorkflowError
from ..workflow.guards import is_published, is_retained, published_problem_for_association
from .auth import get_current_user

router = APIRouter(prefix="/user", tags=["user"])


class ProblemBrief(APIModel):
    id: str
    stem_text: str
    stem_latex: str
    subject: str
    document_name: str
    analysis_status: str
    available: bool = True
    unavailable_reason: str | None = None


class UserWrongProblemOut(APIModel):
    id: str
    problem_id: str
    note: str
    review_count: int
    last_review_at: datetime | None
    created_at: datetime
    problem: ProblemBrief


class AddWrongProblemRequest(APIModel):
    problem_id: str
    note: str = ""


class UpdateWrongProblemRequest(APIModel):
    note: str | None = None


def _item_out(session: Session, item: UserWrongProblem) -> UserWrongProblemOut:
    problem = session.get(Problem, item.problem_id, populate_existing=True)
    document = session.get(Document, problem.document_id, populate_existing=True) if problem else None
    available = bool(problem and is_retained(problem) and is_published(document))
    brief = ProblemBrief(
        id=item.problem_id,
        stem_text=problem.stem_text or "" if available else "原题暂时下架",
        stem_latex=problem.stem_latex or "" if available else "",
        subject=problem.subject if available else "",
        document_name=document.source_name if available else "",
        analysis_status=problem.analysis_status or "pending" if available else "unavailable",
        available=available, unavailable_reason=None if available else "原题暂时下架",
    )
    return UserWrongProblemOut(id=item.id, problem_id=item.problem_id, note=item.note,
                               review_count=item.review_count, last_review_at=item.last_review_at,
                               created_at=item.created_at, problem=brief)


def _owned_item(session: Session, item_id: str, user: User) -> UserWrongProblem:
    item = session.scalar(select(UserWrongProblem).where(UserWrongProblem.id == item_id, UserWrongProblem.user_id == user.id))
    if item is None:
        raise WorkflowError(404, "user_item_not_found", "错题记录不存在")
    return item


@router.get("/wrong-problems", response_model=list[UserWrongProblemOut])
def list_wrong_problems(user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    rows = session.scalars(select(UserWrongProblem).where(UserWrongProblem.user_id == user.id)
                           .order_by(UserWrongProblem.created_at.desc(), UserWrongProblem.id.desc()))
    return [_item_out(session, row) for row in rows]


@router.post("/wrong-problems", response_model=UserWrongProblemOut)
def add_wrong_problem(
    request: AddWrongProblemRequest, user: User = Depends(get_current_user), session: Session = Depends(get_session),
):
    # Even an admin's personal wrong-book can only add currently published items.
    published_problem_for_association(session, request.problem_id)
    existing = session.scalar(select(UserWrongProblem).where(
        UserWrongProblem.user_id == user.id, UserWrongProblem.problem_id == request.problem_id))
    if existing:
        raise WorkflowError(409, "user_item_exists", "该题目已在错题本中")
    item = UserWrongProblem(user_id=user.id, problem_id=request.problem_id, note=request.note)
    session.add(item)
    session.commit()
    return _item_out(session, item)


@router.patch("/wrong-problems/{item_id}", response_model=UserWrongProblemOut)
def update_wrong_problem(
    item_id: str, request: UpdateWrongProblemRequest, user: User = Depends(get_current_user), session: Session = Depends(get_session),
):
    item = _owned_item(session, item_id, user)
    if "note" in request.model_fields_set:
        item.note = request.note or ""
    # This is a personal item update, not a global Problem write. Do not call
    # ensure_draft, raise the Problem revision, or expose the current draft.
    session.commit()
    return _item_out(session, item)


@router.post("/wrong-problems/{item_id}/review", response_model=UserWrongProblemOut)
def review_wrong_problem(item_id: str, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    item = _owned_item(session, item_id, user)
    item.review_count += 1
    item.last_review_at = utcnow()
    session.commit()
    return _item_out(session, item)


@router.delete("/wrong-problems/{item_id}")
def remove_wrong_problem(item_id: str, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    item = _owned_item(session, item_id, user)
    session.delete(item)
    session.commit()
    return {"success": True}
