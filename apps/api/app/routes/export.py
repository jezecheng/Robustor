"""导出路由 —— Anki .apkg 生成与预览。"""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..anki import generate_apkg, generate_preview_html
from ..config import DATA_DIR
from ..db import get_session
from ..models import Mark, Problem, ProblemImage, ProblemTag, Solution, Tag
from ..schemas import (
    ExportAnkiIn,
    ExportPreviewIn,
    ExportPreviewOut,
    MarkOut,
    ProblemImageOut,
    ProblemOut,
    ProblemTagOut,
    SolutionOut,
)

router = APIRouter(prefix="/export", tags=["export"])


def _problem_out(session: Session, problem: Problem) -> ProblemOut:
    """将 Problem ORM 对象转换为 ProblemOut schema。"""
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


def _query_problems(
    session: Session,
    problem_ids: list[str] | None,
    filter_obj: dict | None,
) -> list[ProblemOut]:
    """根据 ID 列表或筛选条件查询题目。"""
    query = session.query(Problem).filter(Problem.status == "confirmed")

    if problem_ids:
        # 按指定 ID 查询
        query = query.filter(Problem.id.in_(problem_ids))
    elif filter_obj:
        # 按筛选条件查询
        if filter_obj.get("subject"):
            query = query.filter(Problem.subject == filter_obj["subject"])
        
        for tag_id in filter_obj.get("tag_ids", []):
            query = query.filter(
                Problem.id.in_(
                    session.query(ProblemTag.problem_id).filter(ProblemTag.tag_id == tag_id)
                )
            )
        
        if filter_obj.get("weak_only"):
            # 薄弱点：有 wrong 判定的题目
            query = query.filter(
                Problem.id.in_(
                    session.query(Mark.problem_id).filter(
                        Mark.verdict == "wrong",
                        Mark.problem_id.isnot(None),
                    )
                )
            )
    
    problems = query.order_by(Problem.created_at.desc()).all()
    return [_problem_out(session, p) for p in problems]


@router.post("/preview", response_model=ExportPreviewOut)
def preview_export(
    payload: ExportPreviewIn,
    session: Session = Depends(get_session),
) -> ExportPreviewOut:
    """预览导出内容，返回卡片数量和示例。"""
    filter_dict = payload.filter.model_dump() if payload.filter else None
    problems = _query_problems(session, payload.problem_ids or None, filter_dict)
    
    if not problems:
        return ExportPreviewOut(count=0, sample=None)
    
    # 生成第一道题的预览
    first_problem = problems[0]
    front_html, back_html = generate_preview_html(first_problem, payload.config)
    
    return ExportPreviewOut(
        count=len(problems),
        sample={
            "front_html": front_html,
            "back_html": back_html,
        },
    )


@router.post("/anki")
def export_anki(
    payload: ExportAnkiIn,
    session: Session = Depends(get_session),
) -> Response:
    """生成并返回 .apkg 文件。"""
    filter_dict = payload.filter.model_dump() if payload.filter else None
    problems = _query_problems(session, payload.problem_ids or None, filter_dict)
    
    if not problems:
        raise HTTPException(status_code=400, detail="没有可导出的题目")
    
    # 生成 .apkg 文件
    apkg_bytes = generate_apkg(
        problems=problems,
        config=payload.config,
        data_dir=DATA_DIR,
        deck_name=payload.config.deck_name,
    )
    
    # 返回二进制文件流
    # 使用 RFC 5987 编码非 ASCII 文件名
    filename = f"{payload.config.deck_name}.apkg"
    filename_ascii = filename.encode("ascii", errors="replace").decode("ascii")
    filename_encoded = quote(filename, safe="")
    
    return Response(
        content=apkg_bytes,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename=\"{filename_ascii}\"; filename*=UTF-8''{filename_encoded}",
            "Content-Length": str(len(apkg_bytes)),
        },
    )
