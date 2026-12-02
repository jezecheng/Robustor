"""Compatibility problem APIs, guarded by the same teacher workflow services."""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from sqlalchemy import false, or_, select
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import Document, Mark, Problem, ProblemImage, ProblemTag, Region, Review, Solution, Tag, User
from ..schemas import (
    AnalyzeProblemIn, AnalyzeProblemOut, MarkIn, MarkOut, ProblemCreate, ProblemImageIn,
    ProblemImageOut, ProblemListOut, ProblemMergeIn, ProblemOut, ProblemPatch, ProblemReorderIn,
    ProblemTagOut, ProblemTagsIn, SolutionIn, SolutionOut,
)
from ..workflow.analysis import reference_from_analysis
from ..workflow.assets import add_problem_image as save_image, decode_image_data, delete_problem_image as remove_image
from ..workflow.errors import WorkflowError
from ..workflow.generation import dispatch_generation, prepare_generation
from ..workflow.guards import (
    ensure_draft, ensure_problem_draft, get_visible_problem, is_retained,
    published_document_filter, retained_problem_filter, visible_problem_filter,
)
from ..workflow.lifecycle import create_manual_problem
from ..workflow.serialization import canonical_tag_rows
from ..workflow.service import _content, patch_problem_analysis, patch_problem_content, read_analysis, touch_content
from ..workflow.structure import merge_problems as merge_drafts, reorder_problems as reorder_drafts, soft_delete_problem
from .auth import get_current_user, require_admin

router = APIRouter(tags=["problems"])


def _get_problem(session: Session, problem_id: str, *, admin: bool = False) -> Problem:
    return get_visible_problem(session, problem_id, admin=admin)


def _problem_out(session: Session, problem: Problem) -> ProblemOut:
    document = session.get(Document, problem.document_id)
    images = list(session.scalars(select(ProblemImage).where(ProblemImage.problem_id == problem.id)
                                  .order_by(ProblemImage.sort_order, ProblemImage.id)))
    rows = list(session.scalars(select(Solution).where(Solution.problem_id == problem.id).order_by(Solution.id)))
    analysis = read_analysis(session, problem)
    answer = reference_from_analysis(analysis, _content(problem))
    solutions = []
    for item in rows:
        latex = item.latex
        if item.kind == "reference":
            latex = answer
        elif item.kind == "analysis":
            value = dict(analysis)
            known = {part["part_id"] for part in _content(problem).get("parts", [])}
            value["parts"] = [part for part in value.get("parts", []) or [] if part.get("part_id") in known]
            if _content(problem).get("parts"):
                value["answer"] = answer
            latex = json.dumps(value, ensure_ascii=False)
        solutions.append(SolutionOut(id=item.id, problem_id=item.problem_id, kind=item.kind,
                                      latex=latex, ink_role=item.ink_role, confidence=item.confidence))
    marks = list(session.scalars(select(Mark).where(Mark.problem_id == problem.id)))
    return ProblemOut(
        id=problem.id, document_id=problem.document_id, subject=problem.subject,
        section=problem.section, number=problem.number, stem_latex=problem.stem_latex, stem_text=problem.stem_text,
        status="confirmed" if document.publication_status == "published" else "draft", created_at=problem.created_at,
        analysis_status=problem.analysis_status or "pending", analysis_source=problem.analysis_source or "",
        images=[ProblemImageOut.model_validate(image) for image in images], solutions=solutions,
        marks=[MarkOut(id=item.id, problem_id=item.problem_id, region_id=item.region_id, verdict=item.verdict,
                       raw_symbol=item.raw_symbol, score=item.score, solution_id=item.solution_id) for item in marks],
        tags=[ProblemTagOut.model_validate(row) for row in canonical_tag_rows(session, problem)],
    )


def _load_regions(session: Session, document_id: str, region_ids: list[str]) -> list[Region]:
    ids = list(dict.fromkeys(region_ids))
    rows = list(session.scalars(select(Region).where(Region.id.in_(ids)))) if ids else []
    if len(rows) != len(ids):
        raise WorkflowError(404, "region_not_found", "存在无效的区域 ID")
    if any(row.document_id != document_id for row in rows):
        raise WorkflowError(422, "region_document_mismatch", "区域不属于该文档")
    return rows


def _replace_solutions(
    session: Session, problem_id: str, items: list[SolutionIn], *, actor_id: str | None,
    confirmed_locked_paths: list[str] | None = None,
) -> None:
    """Legacy PUT no longer deletes absent canonical fields or solution IDs."""
    for item in items:
        if item.kind in {"analysis", "reference", "ai"}:
            if item.kind == "analysis":
                try:
                    patch = json.loads(item.latex or "{}")
                except ValueError as exc:
                    raise WorkflowError(422, "invalid_analysis_json", "解析必须是 JSON 对象") from exc
                if not isinstance(patch, dict):
                    raise WorkflowError(422, "invalid_analysis_json", "解析必须是 JSON 对象")
            else:
                patch = {"answer": item.latex}
            patch_problem_analysis(session, problem_id, patch, expected_revision=None, actor_id=actor_id,
                                     confirmed_locked_paths=confirmed_locked_paths or ())
        else:
            problem = ensure_problem_draft(session, problem_id)
            row = session.scalar(select(Solution).where(Solution.problem_id == problem_id, Solution.kind == item.kind)
                                  .order_by(Solution.id))
            row = row or Solution(problem_id=problem_id, kind=item.kind)
            row.latex, row.ink_role, row.confidence = item.latex, item.ink_role, item.confidence
            session.add(row)
            touch_content(session, problem, paths=(f"solutions.{item.kind}",), actor_id=actor_id)
    session.flush()


def _replace_marks(session: Session, problem_id: str, items: list[MarkIn]) -> None:
    # Existing IDs are retained; absent entries are not a destructive delete.
    for item in items:
        session.add(Mark(problem_id=problem_id, region_id=None, verdict=item.verdict,
                         raw_symbol=item.raw_symbol, score=item.score, solution_id=item.solution_id))


@router.post("/problems", response_model=ProblemOut, status_code=201)
def create_problem(
    payload: ProblemCreate, expected_revision: int | None = Query(None, ge=1),
    admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> ProblemOut:
    """Stable region-ID compatibility only. Creation/confirmation never publishes."""
    document = ensure_draft(session, payload.document_id)
    regions = _load_regions(session, document.id, payload.region_ids)
    bound = {region.problem_id for region in regions if region.problem_id}
    if len(bound) > 1:
        raise WorkflowError(409, "ambiguous_region_binding", "这些区域属于不同题目，请显式按题目 ID 合并")
    if bound:
        problem = ensure_problem_draft(session, next(iter(bound)), expected_revision=expected_revision)
        if payload.stem_latex:
            problem = patch_problem_content(session, problem.id, {"stem": payload.stem_latex},
                                              expected_revision=None, actor_id=admin.id)
    else:
        problem = create_manual_problem(session, document.id, {"stem": payload.stem_latex},
                                         expected_revision=expected_revision, actor_id=admin.id)
        for region in regions:
            region.problem_id = problem.id
    if payload.solutions:
        _replace_solutions(session, problem.id, payload.solutions, actor_id=admin.id)
    if payload.marks:
        _replace_marks(session, problem.id, payload.marks)
    session.commit()
    return _problem_out(session, problem)


@router.get("/problems", response_model=ProblemListOut)
def list_problems(
    subject: str | None = None, document_id: str | None = None, tag_id: list[str] | None = Query(None),
    verdict: str | None = None, due: Literal["today", "overdue"] | None = None, q: str | None = None,
    status: Literal["draft", "confirmed", "all"] = "confirmed", page: int = 1, size: int = 20,
    user: User = Depends(get_current_user), session: Session = Depends(get_session),
) -> ProblemListOut:
    query = session.query(Problem).filter(retained_problem_filter())
    if user.role != "admin":
        query = query.filter(visible_problem_filter())
        if status == "draft":
            query = query.filter(false())
    elif status != "all":
        query = query.join(Document, Document.id == Problem.document_id).filter(
            Document.publication_status == ("draft" if status == "draft" else "published"))
    if subject:
        query = query.filter(Problem.subject == subject)
    if document_id:
        query = query.filter(Problem.document_id == document_id)
    for tag in tag_id or []:
        query = query.filter(Problem.id.in_(session.query(ProblemTag.problem_id).filter(ProblemTag.tag_id == tag)))
    if verdict:
        query = query.filter(Problem.id.in_(session.query(Mark.problem_id).filter(Mark.verdict == verdict, Mark.problem_id.is_not(None))))
    if due:
        now = datetime.now(timezone.utc)
        boundary = now.replace(tzinfo=None)
        if due == "today":
            next_day = now.astimezone(ZoneInfo("Asia/Shanghai")).date() + timedelta(days=1)
            boundary = datetime.combine(next_day, time.min, ZoneInfo("Asia/Shanghai")).astimezone(timezone.utc).replace(tzinfo=None)
        query = query.filter(Problem.id.in_(session.query(Review.problem_id).filter(Review.due_at < boundary)))
    if q:
        query = query.filter(or_(Problem.stem_latex.ilike(f"%{q}%"), Problem.stem_text.ilike(f"%{q}%")))
    total = query.count()
    page, size = max(1, page), max(1, min(size, 200))
    order = (Problem.order_index, Problem.id) if document_id else (Problem.created_at.desc(), Problem.id.desc())
    rows = query.order_by(*order).offset((page - 1) * size).limit(size).all()
    return ProblemListOut(items=[_problem_out(session, row) for row in rows], total=total, page=page, size=size)


@router.get("/problems/{problem_id}", response_model=ProblemOut)
def get_problem(problem_id: str, user: User = Depends(get_current_user), session: Session = Depends(get_session)) -> ProblemOut:
    return _problem_out(session, _get_problem(session, problem_id, admin=user.role == "admin"))


@router.patch("/problems/{problem_id}", response_model=ProblemOut)
def patch_problem(
    problem_id: str, payload: ProblemPatch, expected_revision: int | None = Query(None, ge=1),
    confirmed_locked_paths: list[str] = Query(default=[]), admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> ProblemOut:
    problem = ensure_problem_draft(session, problem_id, expected_revision=expected_revision)
    patch = payload.model_dump(exclude_unset=True)
    if "status" in patch:
        raise WorkflowError(422, "publication_state_not_patchable", "保存内容不能发布或退回，请使用独立生命周期操作")
    if "subject" in patch:
        raise WorkflowError(422, "subject_document_scope", "请在草稿试卷元信息中更改学科")
    if "stem_latex" in patch:
        patch["stem"] = patch.pop("stem_latex")
    problem = patch_problem_content(session, problem.id, patch, expected_revision=None, actor_id=admin.id,
                                      confirmed_locked_paths=confirmed_locked_paths)
    session.commit()
    return _problem_out(session, problem)


@router.put("/problems/{problem_id}/analysis", response_model=ProblemOut)
def update_problem_analysis(
    problem_id: str, payload: dict[str, Any], expected_revision: int | None = Query(None, ge=1),
    confirmed_locked_paths: list[str] = Query(default=[]), admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> ProblemOut:
    """Compatibility field PATCH; {} is a no-op, never an implicit full clear."""
    problem = patch_problem_analysis(session, problem_id, payload, expected_revision=expected_revision, actor_id=admin.id,
                                       confirmed_locked_paths=confirmed_locked_paths)
    session.commit()
    return _problem_out(session, problem)


@router.post("/problems/{problem_id}/analyze", response_model=AnalyzeProblemOut, status_code=202)
def analyze_problem(
    problem_id: str, payload: AnalyzeProblemIn, admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> AnalyzeProblemOut:
    problem = ensure_problem_draft(session, problem_id)
    # Legacy force is intentionally ignored. Manual provenance is not a lock.
    plan = prepare_generation(session, problem.document_id, [problem.id])
    result = dispatch_generation(session, plan, actor_id=admin.id)
    return AnalyzeProblemOut(problem_id=problem.id, job_id=result.job_id)


@router.delete("/problems/{problem_id}", status_code=204)
def delete_problem(
    problem_id: str, expected_revision: int | None = Query(None, ge=1),
    admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> None:
    soft_delete_problem(session, problem_id, expected_revision=expected_revision, actor_id=admin.id)
    session.commit()


@router.put("/problems/{problem_id}/solutions", response_model=list[SolutionOut])
def replace_solutions(
    problem_id: str, payload: list[SolutionIn], expected_revision: int | None = Query(None, ge=1),
    confirmed_locked_paths: list[str] = Query(default=[]), admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> list[SolutionOut]:
    problem = ensure_problem_draft(session, problem_id, expected_revision=expected_revision)
    _replace_solutions(session, problem.id, payload, actor_id=admin.id, confirmed_locked_paths=confirmed_locked_paths)
    session.commit()
    return _problem_out(session, problem).solutions


@router.put("/problems/{problem_id}/tags", response_model=list[ProblemTagOut])
def replace_tags(
    problem_id: str, payload: ProblemTagsIn, expected_revision: int | None = Query(None, ge=1),
    confirmed_locked_paths: list[str] = Query(default=[]), admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> list[ProblemTagOut]:
    problem = ensure_problem_draft(session, problem_id, expected_revision=expected_revision)

    def names(ids: list[str], expected: str) -> list[str]:
        result = []
        for tag_id in dict.fromkeys(ids):
            tag = session.get(Tag, tag_id)
            if tag is None or tag.type != expected:
                raise WorkflowError(422, "invalid_tag", "标签不存在或类型不匹配")
            result.append(tag.name)
        return result

    patch = {"knowledge": {"direct": names(payload.knowledge, "knowledge"), "prerequisites": []},
             "methods": names(payload.method, "method")}
    problem = patch_problem_analysis(session, problem.id, patch, expected_revision=None, actor_id=admin.id,
                                       confirmed_locked_paths=confirmed_locked_paths)
    session.commit()
    return _problem_out(session, problem).tags


@router.post("/problems/merge", response_model=ProblemOut)
def merge_problems(
    payload: ProblemMergeIn, expected_revision: int | None = Query(None, ge=1),
    admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> ProblemOut:
    target = merge_drafts(session, payload.source_id, payload.target_id, expected_revision=expected_revision, actor_id=admin.id)
    session.commit()
    return _problem_out(session, target)


@router.post("/problems/{problem_id}/images", response_model=ProblemImageOut)
def add_problem_image(
    problem_id: str, payload: ProblemImageIn, expected_revision: int | None = Query(None, ge=1),
    confirmed_locked_paths: list[str] = Query(default=[]), admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> ProblemImageOut:
    ensure_problem_draft(session, problem_id, expected_revision=expected_revision)
    image = save_image(session, problem_id, decode_image_data(payload.image_data), expected_revision=None, actor_id=admin.id,
                        caption=payload.caption or "", confirmed_locked_paths=confirmed_locked_paths)
    session.commit()
    return ProblemImageOut.model_validate(image)


@router.delete("/problems/{problem_id}/images/{image_id}", status_code=204)
def delete_problem_image(
    problem_id: str, image_id: str, expected_revision: int | None = Query(None, ge=1),
    confirmed_locked_paths: list[str] = Query(default=[]), admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> None:
    remove_image(session, problem_id, image_id, expected_revision=expected_revision, actor_id=admin.id,
                   confirmed_locked_paths=confirmed_locked_paths)
    session.commit()


@router.post("/problems/reorder", response_model=list[ProblemOut])
def reorder_problems(
    payload: ProblemReorderIn, expected_revision: int | None = Query(None, ge=1),
    admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> list[ProblemOut]:
    if not payload.items:
        raise WorkflowError(422, "empty_selection", "排序列表不能为空")
    first = ensure_problem_draft(session, payload.items[0].id)
    rows = reorder_drafts(session, first.document_id, [item.id for item in payload.items],
                            expected_revision=expected_revision, actor_id=admin.id)
    session.commit()
    return [_problem_out(session, problem) for problem in rows]
