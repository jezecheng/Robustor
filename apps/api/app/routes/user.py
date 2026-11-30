"""用户错题本 API"""

from __future__ import annotations

from datetime import datetime
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import User, UserWrongProblem, Problem, Document, utcnow
from .auth import get_current_user

router = APIRouter(prefix="/user", tags=["user"])


# ========== Schema ==========

class ProblemBrief(BaseModel):
    id: str
    stem_text: str
    stem_latex: str
    subject: str
    document_name: str
    analysis_status: str


class UserWrongProblemOut(BaseModel):
    id: str
    problem_id: str
    note: str
    review_count: int
    last_review_at: datetime | None
    created_at: datetime
    problem: ProblemBrief


class AddWrongProblemRequest(BaseModel):
    problem_id: str
    note: str = ""


class UpdateWrongProblemRequest(BaseModel):
    note: str | None = None


# ========== API ==========

@router.get("/wrong-problems", response_model=List[UserWrongProblemOut])
def list_wrong_problems(
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """获取用户的错题列表"""
    items = (
        session.query(UserWrongProblem)
        .filter(UserWrongProblem.user_id == user.id)
        .order_by(UserWrongProblem.created_at.desc())
        .all()
    )
    
    result = []
    for item in items:
        problem = session.get(Problem, item.problem_id)
        if not problem:
            continue
        
        document = session.get(Document, problem.document_id) if problem.document_id else None
        
        result.append(UserWrongProblemOut(
            id=item.id,
            problem_id=item.problem_id,
            note=item.note,
            review_count=item.review_count,
            last_review_at=item.last_review_at,
            created_at=item.created_at,
            problem=ProblemBrief(
                id=problem.id,
                stem_text=problem.stem_text or "",
                stem_latex=problem.stem_latex or "",
                subject=problem.subject,
                document_name=document.source_name if document else "",
                analysis_status=problem.analysis_status or "pending",
            ),
        ))
    
    return result


@router.post("/wrong-problems", response_model=UserWrongProblemOut)
def add_wrong_problem(
    request: AddWrongProblemRequest,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """添加错题到用户的错题本"""
    # 检查题目是否存在
    problem = session.get(Problem, request.problem_id)
    if not problem:
        raise HTTPException(404, "题目不存在")
    
    # 检查是否已添加
    existing = session.query(UserWrongProblem).filter(
        UserWrongProblem.user_id == user.id,
        UserWrongProblem.problem_id == request.problem_id,
    ).first()
    
    if existing:
        raise HTTPException(400, "该题目已在错题本中")
    
    item = UserWrongProblem(
        user_id=user.id,
        problem_id=request.problem_id,
        note=request.note,
    )
    session.add(item)
    session.commit()
    
    document = session.get(Document, problem.document_id) if problem.document_id else None
    
    return UserWrongProblemOut(
        id=item.id,
        problem_id=item.problem_id,
        note=item.note,
        review_count=item.review_count,
        last_review_at=item.last_review_at,
        created_at=item.created_at,
        problem=ProblemBrief(
            id=problem.id,
            stem_text=problem.stem_text or "",
            stem_latex=problem.stem_latex or "",
            subject=problem.subject,
            document_name=document.source_name if document else "",
            analysis_status=problem.analysis_status or "pending",
        ),
    )


@router.patch("/wrong-problems/{item_id}", response_model=UserWrongProblemOut)
def update_wrong_problem(
    item_id: str,
    request: UpdateWrongProblemRequest,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """更新错题笔记"""
    item = session.query(UserWrongProblem).filter(
        UserWrongProblem.id == item_id,
        UserWrongProblem.user_id == user.id,
    ).first()
    
    if not item:
        raise HTTPException(404, "错题记录不存在")
    
    if request.note is not None:
        item.note = request.note
    
    session.commit()
    
    problem = session.get(Problem, item.problem_id)
    document = session.get(Document, problem.document_id) if problem and problem.document_id else None
    
    return UserWrongProblemOut(
        id=item.id,
        problem_id=item.problem_id,
        note=item.note,
        review_count=item.review_count,
        last_review_at=item.last_review_at,
        created_at=item.created_at,
        problem=ProblemBrief(
            id=problem.id if problem else "",
            stem_text=problem.stem_text if problem else "",
            stem_latex=problem.stem_latex if problem else "",
            subject=problem.subject if problem else "",
            document_name=document.source_name if document else "",
            analysis_status=problem.analysis_status if problem else "pending",
        ),
    )


@router.post("/wrong-problems/{item_id}/review", response_model=UserWrongProblemOut)
def review_wrong_problem(
    item_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """记录复习"""
    item = session.query(UserWrongProblem).filter(
        UserWrongProblem.id == item_id,
        UserWrongProblem.user_id == user.id,
    ).first()
    
    if not item:
        raise HTTPException(404, "错题记录不存在")
    
    item.review_count += 1
    item.last_review_at = utcnow()
    session.commit()
    
    problem = session.get(Problem, item.problem_id)
    document = session.get(Document, problem.document_id) if problem and problem.document_id else None
    
    return UserWrongProblemOut(
        id=item.id,
        problem_id=item.problem_id,
        note=item.note,
        review_count=item.review_count,
        last_review_at=item.last_review_at,
        created_at=item.created_at,
        problem=ProblemBrief(
            id=problem.id if problem else "",
            stem_text=problem.stem_text if problem else "",
            stem_latex=problem.stem_latex if problem else "",
            subject=problem.subject if problem else "",
            document_name=document.source_name if document else "",
            analysis_status=problem.analysis_status if problem else "pending",
        ),
    )


@router.delete("/wrong-problems/{item_id}")
def remove_wrong_problem(
    item_id: str,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """从错题本移除"""
    item = session.query(UserWrongProblem).filter(
        UserWrongProblem.id == item_id,
        UserWrongProblem.user_id == user.id,
    ).first()
    
    if not item:
        raise HTTPException(404, "错题记录不存在")
    
    session.delete(item)
    session.commit()
    
    return {"success": True}
