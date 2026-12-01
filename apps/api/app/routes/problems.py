"""WP1 · 题目 CRUD（含 solutions / tags 关联读写）。"""

from __future__ import annotations

import json
from datetime import datetime, time
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..db import get_session
from ..exam.analysis_queue import active_analysis_problem_ids, create_analysis_jobs
from ..models import (
    Document,
    Mark,
    Problem,
    ProblemImage,
    ProblemTag,
    Region,
    Review,
    Solution,
    Tag,
    utcnow,
)
from ..schemas import (
    AnalyzeProblemIn,
    AnalyzeProblemOut,
    MarkIn,
    MarkOut,
    ProblemCreate,
    ProblemImageIn,
    ProblemImageOut,
    ProblemListOut,
    ProblemMergeIn,
    ProblemOut,
    ProblemPatch,
    ProblemReorderIn,
    ProblemTagOut,
    ProblemTagsIn,
    SolutionIn,
    SolutionOut,
)

router = APIRouter(tags=["problems"])


def _get_problem(session: Session, problem_id: str) -> Problem:
    problem = session.get(Problem, problem_id)
    if problem is None:
        raise HTTPException(status_code=404, detail="题目不存在")
    return problem


def _problem_out(session: Session, problem: Problem) -> ProblemOut:
    images = (
        session.query(ProblemImage)
        .filter(ProblemImage.problem_id == problem.id)
        .all()
    )
    solutions = (
        session.query(Solution).filter(Solution.problem_id == problem.id).all()
    )
    marks = session.query(Mark).filter(Mark.problem_id == problem.id).all()
    tag_rows = (
        session.query(ProblemTag, Tag)
        .join(Tag, Tag.id == ProblemTag.tag_id)
        .filter(ProblemTag.problem_id == problem.id)
        .order_by(Tag.type, Tag.name)
        .all()
    )
    return ProblemOut(
        id=problem.id,
        document_id=problem.document_id,
        subject=problem.subject,
        section=problem.section,
        number=problem.number,
        stem_latex=problem.stem_latex,
        stem_text=problem.stem_text,
        status=problem.status,
        created_at=problem.created_at,
        analysis_status=problem.analysis_status or "pending",
        analysis_source=problem.analysis_source or "",
        images=[ProblemImageOut.model_validate(image) for image in images],
        solutions=[
            SolutionOut(
                id=item.id,
                problem_id=item.problem_id,
                kind=item.kind,
                latex=item.latex,
                ink_role=item.ink_role,
                confidence=item.confidence,
            )
            for item in solutions
        ],
        marks=[
            MarkOut(
                id=item.id,
                problem_id=item.problem_id,
                region_id=item.region_id,
                verdict=item.verdict,
                raw_symbol=item.raw_symbol,
                score=item.score,
                solution_id=item.solution_id,
            )
            for item in marks
        ],
        tags=[
            ProblemTagOut(
                id=tag.id, type=tag.type, name=tag.name, source=link.source, weight=link.weight
            )
            for link, tag in tag_rows
        ],
    )


def _load_regions(session: Session, document_id: str, region_ids: list[str]) -> list[Region]:
    ids = list(dict.fromkeys(region_ids))
    if not ids:
        return []
    regions = session.query(Region).filter(Region.id.in_(ids)).all()
    if len(regions) != len(ids):
        raise HTTPException(status_code=404, detail="存在无效的 region_id")
    for region in regions:
        if region.document_id != document_id:
            raise HTTPException(status_code=400, detail="region 不属于该文档")
    return regions


def _replace_solutions(session: Session, problem_id: str, items: list[SolutionIn]) -> None:
    session.query(Solution).filter(Solution.problem_id == problem_id).delete(
        synchronize_session=False
    )
    for item in items:
        session.add(
            Solution(
                problem_id=problem_id,
                kind=item.kind,
                latex=item.latex,
                ink_role=item.ink_role,
                confidence=item.confidence,
            )
        )


def _replace_marks(session: Session, problem_id: str, items: list[MarkIn]) -> None:
    session.query(Mark).filter(Mark.problem_id == problem_id).delete(synchronize_session=False)
    for item in items:
        session.add(
            Mark(
                problem_id=problem_id,
                region_id=None,
                verdict=item.verdict,
                raw_symbol=item.raw_symbol,
                score=item.score,
                solution_id=item.solution_id,
            )
        )


@router.post("/problems", response_model=ProblemOut, status_code=201)
def create_problem(payload: ProblemCreate, session: Session = Depends(get_session)) -> ProblemOut:
    """人工确认入库：region_ids 全部指向同一 draft problem 时更新它，否则新建 confirmed。"""
    if session.get(Document, payload.document_id) is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    regions = _load_regions(session, payload.document_id, payload.region_ids)

    target: Problem | None = None
    if regions:
        bound = {region.problem_id for region in regions}
        if len(bound) == 1 and None not in bound:
            candidate = session.get(Problem, next(iter(bound)))
            if candidate is not None and candidate.status == "draft":
                target = candidate

    if target is not None:
        if payload.stem_latex.strip():
            target.stem_latex = payload.stem_latex
        target.subject = payload.subject
        target.status = "confirmed"
        problem = target
    else:
        problem = Problem(
            document_id=payload.document_id,
            subject=payload.subject,
            stem_latex=payload.stem_latex,
            stem_text="",
            status="confirmed",
        )
        session.add(problem)
        session.flush()
        for region in regions:
            region.problem_id = problem.id

    if payload.solutions:
        _replace_solutions(session, problem.id, payload.solutions)
    if payload.marks:
        _replace_marks(session, problem.id, payload.marks)

    session.commit()
    session.refresh(problem)
    return _problem_out(session, problem)


@router.get("/problems", response_model=ProblemListOut)
def list_problems(
    subject: str | None = None,
    document_id: str | None = None,
    tag_id: list[str] | None = Query(default=None),
    verdict: str | None = None,
    due: Literal["today", "overdue"] | None = None,
    q: str | None = None,
    status: Literal["draft", "confirmed", "all"] = "confirmed",
    page: int = 1,
    size: int = 20,
    session: Session = Depends(get_session),
) -> ProblemListOut:
    query = session.query(Problem)
    if status != "all":
        query = query.filter(Problem.status == status)
    if subject:
        query = query.filter(Problem.subject == subject)
    if document_id:
        query = query.filter(Problem.document_id == document_id)
    for tag in tag_id or []:
        query = query.filter(
            Problem.id.in_(
                session.query(ProblemTag.problem_id).filter(ProblemTag.tag_id == tag)
            )
        )
    if verdict:
        query = query.filter(
            Problem.id.in_(
                session.query(Mark.problem_id).filter(
                    Mark.verdict == verdict, Mark.problem_id.isnot(None)
                )
            )
        )
    if due == "overdue":
        query = query.filter(
            Problem.id.in_(
                session.query(Review.problem_id).filter(Review.due_at < utcnow())
            )
        )
    elif due == "today":
        end_of_day = datetime.combine(utcnow().date(), time(23, 59, 59))
        query = query.filter(
            Problem.id.in_(
                session.query(Review.problem_id).filter(Review.due_at <= end_of_day)
            )
        )
    if q:
        like = f"%{q}%"
        query = query.filter(
            or_(Problem.stem_latex.ilike(like), Problem.stem_text.ilike(like))
        )

    total = query.count()
    page = max(1, page)
    size = max(1, min(size, 100))
    rows = (
        query.order_by(Problem.created_at.desc())
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )
    return ProblemListOut(
        items=[_problem_out(session, problem) for problem in rows],
        total=total,
        page=page,
        size=size,
    )


@router.get("/problems/{problem_id}", response_model=ProblemOut)
def get_problem(problem_id: str, session: Session = Depends(get_session)) -> ProblemOut:
    return _problem_out(session, _get_problem(session, problem_id))


@router.patch("/problems/{problem_id}", response_model=ProblemOut)
def patch_problem(
    problem_id: str, payload: ProblemPatch, session: Session = Depends(get_session)
) -> ProblemOut:
    problem = _get_problem(session, problem_id)
    if payload.stem_latex is not None:
        problem.stem_latex = payload.stem_latex
    if payload.subject is not None:
        problem.subject = payload.subject
    if payload.status is not None:
        problem.status = payload.status
    if payload.section is not None:
        problem.section = payload.section
    if payload.number is not None:
        problem.number = payload.number
    session.commit()
    session.refresh(problem)
    return _problem_out(session, problem)


@router.put("/problems/{problem_id}/analysis", response_model=ProblemOut)
def update_problem_analysis(
    problem_id: str,
    payload: dict[str, Any],
    session: Session = Depends(get_session),
) -> ProblemOut:
    """手动覆盖题目的 AI 详细解答（analysis / reference 两条 solution）。

    传空对象表示清空解答并把分析状态退回 pending。
    """
    problem = _get_problem(session, problem_id)
    session.query(Solution).filter(
        Solution.problem_id == problem.id,
        Solution.kind.in_(["analysis", "reference"]),
    ).delete(synchronize_session=False)

    if payload:
        answer = str(payload.get("answer") or "").strip()
        if answer:
            session.add(
                Solution(
                    problem_id=problem.id,
                    kind="reference",
                    latex=answer,
                    ink_role="print",
                    confidence=0.95,
                )
            )
        session.add(
            Solution(
                problem_id=problem.id,
                kind="analysis",
                latex=json.dumps(payload, ensure_ascii=False),
                ink_role="print",
                confidence=0.90,
            )
        )
        problem.analysis_status = "done"
        problem.analysis_source = "manual"
        problem.analyzed_at = utcnow()
    else:
        problem.analysis_status = "pending"
        problem.analysis_source = ""
        problem.analyzed_at = None

    session.commit()
    session.refresh(problem)
    return _problem_out(session, problem)


@router.post("/problems/{problem_id}/analyze", response_model=AnalyzeProblemOut, status_code=202)
def analyze_problem(
    problem_id: str,
    payload: AnalyzeProblemIn,
    session: Session = Depends(get_session),
) -> AnalyzeProblemOut:
    """重新用 AI 生成单题解答。

    正在分析中的题返回 409；已人工校正的题需显式 force 才覆盖。
    """
    problem = _get_problem(session, problem_id)

    if problem.id in active_analysis_problem_ids(session):
        raise HTTPException(status_code=409, detail="该题正在分析中，请稍后再试")
    if problem.analysis_source == "manual" and not payload.force:
        raise HTTPException(status_code=409, detail="该题已人工校正，重新生成会覆盖，请确认后重试")

    document = session.get(Document, problem.document_id)
    job_id = create_analysis_jobs(
        session,
        problem.document_id,
        [problem.id],
        document.source_name if document is not None else "",
    )
    return AnalyzeProblemOut(problem_id=problem.id, job_id=job_id)


@router.delete("/problems/{problem_id}", status_code=204)
def delete_problem(problem_id: str, session: Session = Depends(get_session)) -> None:
    problem = _get_problem(session, problem_id)
    session.query(Mark).filter(Mark.problem_id == problem.id).delete(synchronize_session=False)
    session.query(ProblemTag).filter(ProblemTag.problem_id == problem.id).delete(
        synchronize_session=False
    )
    session.query(Review).filter(Review.problem_id == problem.id).delete(synchronize_session=False)
    session.query(Solution).filter(Solution.problem_id == problem.id).delete(
        synchronize_session=False
    )
    session.query(ProblemImage).filter(ProblemImage.problem_id == problem.id).delete(
        synchronize_session=False
    )
    session.query(Region).filter(Region.problem_id == problem.id).update(
        {Region.problem_id: None}, synchronize_session=False
    )
    session.delete(problem)
    session.commit()


@router.put("/problems/{problem_id}/solutions", response_model=list[SolutionOut])
def replace_solutions(
    problem_id: str, payload: list[SolutionIn], session: Session = Depends(get_session)
) -> list[SolutionOut]:
    problem = _get_problem(session, problem_id)
    _replace_solutions(session, problem.id, payload)
    session.commit()
    rows = session.query(Solution).filter(Solution.problem_id == problem.id).all()
    return [
        SolutionOut(
            id=item.id,
            problem_id=item.problem_id,
            kind=item.kind,
            latex=item.latex,
            ink_role=item.ink_role,
            confidence=item.confidence,
        )
        for item in rows
    ]


@router.put("/problems/{problem_id}/tags", response_model=list[ProblemTagOut])
def replace_tags(
    problem_id: str, payload: ProblemTagsIn, session: Session = Depends(get_session)
) -> list[ProblemTagOut]:
    problem = _get_problem(session, problem_id)

    def resolve(tag_ids: list[str], expected: str) -> list[Tag]:
        resolved: list[Tag] = []
        for tag_id in dict.fromkeys(tag_ids):
            tag = session.get(Tag, tag_id)
            if tag is None:
                raise HTTPException(status_code=400, detail=f"标签不存在: {tag_id}")
            if tag.type != expected:
                raise HTTPException(status_code=400, detail=f"标签类型不匹配: {tag.name}")
            resolved.append(tag)
        return resolved

    knowledge = resolve(payload.knowledge, "knowledge")
    method = resolve(payload.method, "method")

    session.query(ProblemTag).filter(ProblemTag.problem_id == problem.id).delete(
        synchronize_session=False
    )
    for tag in knowledge + method:
        session.add(
            ProblemTag(problem_id=problem.id, tag_id=tag.id, weight=1.0, source="manual")
        )
    session.commit()
    return [
        ProblemTagOut(id=tag.id, type=tag.type, name=tag.name, source="manual", weight=1.0)
        for tag in knowledge + method
    ]


# ---------------------------------------------------------------- 合并题目


@router.post("/problems/merge", response_model=ProblemOut)
def merge_problems(
    payload: ProblemMergeIn, session: Session = Depends(get_session)
) -> ProblemOut:
    """合并两个题目：将 source 的内容追加到 target，然后删除 source。"""
    source = _get_problem(session, payload.source_id)
    target = _get_problem(session, payload.target_id)

    if source.document_id != target.document_id:
        raise HTTPException(status_code=400, detail="只能合并同一份试卷中的题目")

    # 合并题干
    target.stem_latex = f"{target.stem_latex.rstrip()}\\n\\n{source.stem_latex.lstrip()}"
    if source.stem_text:
        target.stem_text = f"{target.stem_text.rstrip()}\\n\\n{source.stem_text.lstrip()}"

    # 转移配图
    session.query(ProblemImage).filter(ProblemImage.problem_id == source.id).update(
        {ProblemImage.problem_id: target.id}, synchronize_session=False
    )

    # 转移标签（避免重复）
    existing_tags = {
        pt.tag_id
        for pt in session.query(ProblemTag).filter(ProblemTag.problem_id == target.id).all()
    }
    for pt in session.query(ProblemTag).filter(ProblemTag.problem_id == source.id).all():
        if pt.tag_id not in existing_tags:
            session.add(
                ProblemTag(
                    problem_id=target.id, tag_id=pt.tag_id, weight=pt.weight, source=pt.source
                )
            )

    # 删除 source 相关数据
    session.query(Mark).filter(Mark.problem_id == source.id).delete(synchronize_session=False)
    session.query(ProblemTag).filter(ProblemTag.problem_id == source.id).delete(
        synchronize_session=False
    )
    session.query(Review).filter(Review.problem_id == source.id).delete(synchronize_session=False)
    session.query(Solution).filter(Solution.problem_id == source.id).delete(
        synchronize_session=False
    )
    session.query(Region).filter(Region.problem_id == source.id).update(
        {Region.problem_id: None}, synchronize_session=False
    )
    session.delete(source)

    session.commit()
    session.refresh(target)
    return _problem_out(session, target)


# ---------------------------------------------------------------- 题目配图


@router.post("/problems/{problem_id}/images", response_model=ProblemImageOut)
def add_problem_image(
    problem_id: str, payload: ProblemImageIn, session: Session = Depends(get_session)
) -> ProblemImageOut:
    """为题目添加配图（Base64 上传）。"""
    import base64
    from pathlib import Path
    from uuid import uuid4

    from ..storage import storage

    problem = _get_problem(session, problem_id)

    # 解析 base64 图片
    image_data = payload.image_data
    if image_data.startswith("data:"):
        # data:image/png;base64,xxxxx
        header, encoded = image_data.split(",", 1)
        ext = "png"
        if "jpeg" in header or "jpg" in header:
            ext = "jpg"
        elif "webp" in header:
            ext = "webp"
    else:
        encoded = image_data
        ext = "png"

    try:
        image_bytes = base64.b64decode(encoded)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"无效的图片数据: {exc}") from exc

    # 保存文件
    filename = f"{uuid4().hex[:12]}.{ext}"
    rel_path = f"media/figures/{problem.id}_{filename}"
    abs_path = storage.data_dir / rel_path
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_bytes(image_bytes)

    # 计算排序
    max_sort = (
        session.query(ProblemImage.sort_order)
        .filter(ProblemImage.problem_id == problem.id)
        .order_by(ProblemImage.sort_order.desc())
        .first()
    )
    next_sort = (max_sort[0] + 1) if max_sort and max_sort[0] is not None else 0

    # 创建记录
    image = ProblemImage(
        problem_id=problem.id,
        image_path=rel_path,
        caption=payload.caption,
        sort_order=next_sort,
    )
    session.add(image)
    session.commit()
    session.refresh(image)

    return ProblemImageOut.model_validate(image)


@router.delete("/problems/{problem_id}/images/{image_id}", status_code=204)
def delete_problem_image(
    problem_id: str, image_id: str, session: Session = Depends(get_session)
) -> None:
    """删除题目的某张配图。"""
    from pathlib import Path

    from ..storage import storage

    problem = _get_problem(session, problem_id)
    image = session.get(ProblemImage, image_id)
    if image is None or image.problem_id != problem.id:
        raise HTTPException(status_code=404, detail="配图不存在")

    # 删除文件
    abs_path = storage.data_dir / image.image_path
    if abs_path.exists():
        abs_path.unlink()

    session.delete(image)
    session.commit()


# ---------------------------------------------------------------- 批量更新题目顺序


@router.post("/problems/reorder", response_model=list[ProblemOut])
def reorder_problems(
    payload: ProblemReorderIn, session: Session = Depends(get_session)
) -> list[ProblemOut]:
    """批量更新题目的 section 和 number，用于调整题目顺序。"""
    updated: list[Problem] = []
    for item in payload.items:
        problem = session.get(Problem, item.id)
        if problem is None:
            raise HTTPException(status_code=404, detail=f"题目不存在: {item.id}")
        problem.section = item.section
        problem.number = item.number
        updated.append(problem)
    
    session.commit()
    for p in updated:
        session.refresh(p)
    
    return [_problem_out(session, p) for p in updated]

