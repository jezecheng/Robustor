"""WP4 · 标签词表。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import Problem, ProblemTag, Tag, User
from ..schemas import TagIn, TagMergeIn, TagOut
from ..textutil import normalize_name
from ..workflow.errors import WorkflowError
from ..workflow.guards import ensure_problem_draft
from ..workflow.service import _content, patch_problem_analysis, read_analysis
from .auth import get_current_user, require_admin

router = APIRouter(tags=["tags"])


def _tag_out(tag: Tag) -> TagOut:
    return TagOut.model_validate(tag)


@router.get("/tags", response_model=list[TagOut])
def list_tags(
    type: str | None = None,
    q: str | None = None,
    status: str | None = None,
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[TagOut]:
    query = session.query(Tag)
    if user.role != "admin":
        query = query.filter(Tag.status == "approved")
    if type:
        query = query.filter(Tag.type == type)
    if status:
        query = query.filter(Tag.status == status)
    if q and q.strip():
        like = f"%{q.strip()}%"
        query = query.filter(or_(Tag.name.like(like), Tag.normalized_name.like(like)))
    return [_tag_out(tag) for tag in query.order_by(Tag.type, Tag.name).all()]


@router.post("/tags", response_model=TagOut, status_code=201)
def create_tag(payload: TagIn, admin: User = Depends(require_admin), session: Session = Depends(get_session)) -> TagOut:
    name = (payload.name or "").strip()
    normalized = normalize_name(name)
    if not normalized:
        raise HTTPException(status_code=400, detail="标签名不能为空")
    if payload.parent_id and session.get(Tag, payload.parent_id) is None:
        raise HTTPException(status_code=400, detail="父标签不存在")
    exists = (
        session.query(Tag)
        .filter(Tag.type == payload.type, Tag.normalized_name == normalized)
        .first()
    )
    if exists is not None:
        raise HTTPException(status_code=409, detail="标签已存在")

    tag = Tag(
        type=payload.type,
        name=name,
        normalized_name=normalized,
        parent_id=payload.parent_id,
        subject=payload.subject,
        status="pending",
    )
    session.add(tag)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(status_code=409, detail="标签已存在")
    session.refresh(tag)
    return _tag_out(tag)


@router.post("/tags/merge", response_model=TagOut)
def merge_tags(payload: TagMergeIn, admin: User = Depends(require_admin), session: Session = Depends(get_session)) -> TagOut:
    if payload.from_id == payload.to_id:
        raise HTTPException(status_code=400, detail="不能合并到自身")
    source = session.get(Tag, payload.from_id)
    target = session.get(Tag, payload.to_id)
    if source is None or target is None:
        raise HTTPException(status_code=404, detail="标签不存在")
    if source.type != target.type:
        raise WorkflowError(422, "tag_type_mismatch", "不能跨标签类型合并")
    if source.external_id or target.external_id:
        raise WorkflowError(409, "taxonomy_tags_immutable", "知识图谱标准节点不能通过兼容词表合并改写")

    affected = session.query(Problem).join(ProblemTag, ProblemTag.problem_id == Problem.id).filter(ProblemTag.tag_id == source.id).all()
    # Check every source association before changing any canonical string/link.
    # In particular, a vocabulary merge is not a covert published-content edit.
    for problem in affected:
        ensure_problem_draft(session, problem.id)
    for problem in affected:
        analysis = read_analysis(session, problem)
        patch = {}
        def replace_names(data):
            update = {}
            knowledge = data.get("knowledge") or {}
            if source.type == "knowledge" and isinstance(knowledge, dict):
                for key in ("direct", "prerequisites"):
                    values = knowledge.get(key) or []
                    if source.name in values:
                        update.setdefault("knowledge", {})[key] = list(dict.fromkeys(target.name if name == source.name else name for name in values))
            if source.type == "method" and source.name in (data.get("methods") or []):
                update["methods"] = list(dict.fromkeys(target.name if name == source.name else name for name in data["methods"]))
            return update
        patch.update(replace_names(analysis))
        known = {part["part_id"] for part in _content(problem)["parts"]}
        parts = []
        for part in analysis.get("parts", []) or []:
            if isinstance(part, dict) and part.get("part_id") in known:
                if update := replace_names(part):
                    parts.append({"part_id": part["part_id"], **update})
        if parts:
            patch["parts"] = parts
        if not patch:
            raise WorkflowError(409, "legacy_tag_binding_requires_migration", "旧标签关联缺少规范内容来源，请先核对迁移")
        patch_problem_analysis(session, problem.id, patch, expected_revision=problem.revision, actor_id=admin.id)

    existing = {
        row[0]
        for row in session.query(ProblemTag.problem_id)
        .filter(ProblemTag.tag_id == target.id)
        .all()
    }
    for link in session.query(ProblemTag).filter(ProblemTag.tag_id == source.id).all():
        if link.problem_id in existing:
            session.delete(link)
        else:
            link.tag_id = target.id
            existing.add(link.problem_id)

    session.query(Tag).filter(Tag.parent_id == source.id).update(
        {Tag.parent_id: target.id}, synchronize_session=False
    )
    session.delete(source)
    session.commit()
    session.refresh(target)
    return _tag_out(target)


@router.get("/tags/pending", response_model=list[TagOut])
def pending_tags(admin: User = Depends(require_admin), session: Session = Depends(get_session)) -> list[TagOut]:
    rows = (
        session.query(Tag)
        .filter(Tag.status == "pending")
        .order_by(Tag.type, Tag.name)
        .all()
    )
    return [_tag_out(tag) for tag in rows]
