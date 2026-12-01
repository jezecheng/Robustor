"""统一试卷导入 API。

新入口：
- POST /exam/ingest - 上传文件创建任务
- GET /exam/ingest/jobs - 任务列表
- GET /exam/ingest/jobs/{job_id} - 任务详情
- GET /exam/ingest/jobs/{job_id}/logs - 任务日志
- GET /exam/ingest/jobs/{job_id}/preview - 校对预览
- POST /exam/ingest/jobs/{job_id}/confirm - 确认入库
- POST /exam/ingest/jobs/{job_id}/cancel - 取消任务
- DELETE /exam/ingest/jobs/{job_id} - 删除任务
- GET /exam/ingest/jobs/{job_id}/children - 子任务列表
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from ..db import get_session
from ..exam.analysis_queue import create_analysis_jobs
from ..exam.classify import IMAGE_SUFFIXES
from ..exam.prompts import SUBJECT_PROFILES, unsupported_subject_message
from ..ingest import cancel_job as ingest_cancel, clear_cancelled, enqueue
from ..ingest.payload import cleanup_payload, payload_dir, read_meta, save_payload
from ..models import Document, Job, JobLog, Problem, ProblemImage, ProblemTag, Solution
from ..schemas import (
    IngestConfirmRequest,
    IngestConfirmResponse,
    IngestJobBrief,
    IngestJobDetail,
    IngestPreviewProblem,
    IngestPreviewResponse,
    IngestResponse,
)
from ..storage import Storage

router = APIRouter(prefix="/exam/ingest", tags=["ingest"])


def _ensure_supported_subject(subject: str) -> str:
    """显式传入的科目必须是已注册学科；空字符串表示交给后端自动识别。"""
    key = (subject or "").strip().lower()
    if key and key not in SUBJECT_PROFILES:
        raise HTTPException(400, unsupported_subject_message(key))
    return key


def _job_to_brief(job: Job, meta: dict) -> IngestJobBrief:
    """将 Job + meta 转换为 IngestJobBrief。"""
    return IngestJobBrief(
        id=job.id,
        kind=job.job_kind or "ingest",
        status=job.status,
        stage=job.stage,
        progress=job.progress,
        source_name=str(meta.get("source_name") or "未命名试卷"),
        created_at=job.created_at,
        updated_at=job.updated_at,
        error=job.error,
    )


def _job_to_detail(job: Job, meta: dict, session: Session) -> IngestJobDetail:
    """将 Job + meta 转换为 IngestJobDetail。"""
    document_id = job.document_id if job.document_id else None
    page_count = 0
    problem_count = 0

    if document_id:
        doc = session.get(Document, document_id)
        if doc:
            page_count = doc.page_count
        problem_count = (
            session.query(Problem).filter(Problem.document_id == document_id).count()
        )

    # 子任务统计
    children_summary = None
    children = session.query(Job).filter(Job.parent_job_id == job.id).all()
    if children:
        total = len(children)
        done = sum(1 for c in children if c.status == "done")
        failed = sum(1 for c in children if c.status == "failed")
        children_summary = {
            "total": total,
            "done": done,
            "failed": failed,
            "running": total - done - failed,
        }

    return IngestJobDetail(
        id=job.id,
        kind=job.job_kind or "ingest",
        status=job.status,
        stage=job.stage,
        progress=job.progress,
        source_name=str(meta.get("source_name") or "未命名试卷"),
        document_id=document_id,
        page_count=page_count,
        problem_count=problem_count,
        token_input=job.token_input,
        token_output=job.token_output,
        created_at=job.created_at,
        updated_at=job.updated_at,
        error=job.error,
        children_summary=children_summary,
    )


@router.post("", response_model=IngestResponse)
async def create_ingest(
    file: UploadFile = File(...),
    mode: Literal["full", "wrong"] = Form("full"),
    subject: str = Form(""),
    session: Session = Depends(get_session),
):
    """上传文件创建导入任务。

    - mode: "full" 整卷入库，"wrong" 标记错题模式
    - subject: 可选，为空时自动识别
    """
    if file.filename is None:
        raise HTTPException(400, "缺少文件名")

    subject = _ensure_supported_subject(subject)
    name = Path(file.filename).name
    suffix = Path(name).suffix.lower()

    if suffix and suffix != ".pdf" and suffix not in IMAGE_SUFFIXES:
        raise HTTPException(400, f"不支持的文件类型：{name}")

    content = await file.read()
    if not content:
        raise HTTPException(400, "上传的文件为空，请重新选择")

    # 创建 Job（document_id 留空，在处理阶段创建）
    job = Job(
        document_id="",
        job_kind="ingest",
        stage="preprocess",
        status="queued",
        progress=0.0,
        detail_json=json.dumps(
            {
                "type": "ingest",
                "source_name": name,
                "mode": mode,
                "auto_subject": not subject,
            },
            ensure_ascii=False,
        ),
    )
    session.add(job)
    session.commit()

    # 保存 payload
    save_payload(
        job.id,
        files=[(name, content)],
        source_name=name,
        subject=subject,
        mode=mode,
    )

    # 入队
    enqueue(job.id)

    return IngestResponse(
        job_id=job.id,
        source_name=name,
        status="queued",
    )


@router.get("/jobs", response_model=list[IngestJobBrief])
def list_ingest_jobs(
    limit: int = Query(20, ge=1, le=100),
    session: Session = Depends(get_session),
):
    """获取导入任务列表。"""
    jobs = (
        session.query(Job)
        .filter(Job.job_kind == "ingest")
        .filter(Job.parent_job_id.is_(None))  # 排除子任务
        .order_by(Job.created_at.desc())
        .limit(limit)
        .all()
    )

    result: list[IngestJobBrief] = []
    for job in jobs:
        meta = read_meta(job.id)
        result.append(_job_to_brief(job, meta))

    return result


@router.get("/jobs/{job_id}", response_model=IngestJobDetail)
def get_ingest_job(
    job_id: str,
    session: Session = Depends(get_session),
):
    """获取任务详情。"""
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "任务不存在")

    meta = read_meta(job_id)
    return _job_to_detail(job, meta, session)


@router.get("/jobs/{job_id}/logs")
def get_ingest_logs(
    job_id: str,
    after: int = Query(0, ge=0),
    limit: int = Query(500, ge=1, le=2000),
    session: Session = Depends(get_session),
):
    """获取任务日志（增量）。"""
    if session.get(Job, job_id) is None:
        raise HTTPException(404, "任务不存在")

    rows = (
        session.query(JobLog)
        .filter(JobLog.job_id == job_id, JobLog.seq > after)
        .order_by(JobLog.seq.asc())
        .limit(limit)
        .all()
    )
    return {
        "logs": [
            {
                "seq": row.seq,
                "level": row.level,
                "message": row.message,
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ]
    }


@router.get("/jobs/{job_id}/preview", response_model=IngestPreviewResponse)
def get_ingest_preview(
    job_id: str,
    session: Session = Depends(get_session),
):
    """获取校对预览（待校对 / 已确认入库 状态可用）。"""
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "任务不存在")

    # review：提取完成等待人工校对；done：已确认入库后回看。
    # running / failed / cancelled 状态没有可校对的提取结果。
    if job.status not in ("review", "done"):
        raise HTTPException(400, f"当前状态 {job.status} 无法预览，需先完成题目提取")

    meta = read_meta(job_id)
    source_name = str(meta.get("source_name") or "未命名试卷")
    subject = str(meta.get("subject") or "math")

    # 从 meta 中获取提取结果
    extract_result = meta.get("extract_result") or {}
    problems_data = extract_result.get("problems") or []
    page_images = extract_result.get("page_images") or []
    errors = extract_result.get("errors") or []

    problems: list[IngestPreviewProblem] = []
    for p in problems_data:
        problems.append(
            IngestPreviewProblem(
                page=int(p.get("page") or 1),
                number=str(p.get("number") or ""),
                section=str(p.get("section") or ""),
                stem=str(p.get("stem") or ""),
                letter=p.get("letter"),
                title=p.get("title"),
                sub_questions=p.get("sub_questions") or [],
                has_figure=bool(p.get("has_figure")),
                figure_desc=p.get("figure_desc"),
            )
        )

    return IngestPreviewResponse(
        job_id=job_id,
        source_name=source_name,
        subject=subject,
        page_count=len(page_images),
        page_images=page_images,
        problems=problems,
        errors=errors,
    )


def do_confirm(
    job_id: str,
    document_id: str,
    source_name: str,
    problems: list[dict],
    figures: dict[str, list[str]],
    absorbed_numbers: list[str],
    selected_as_wrong: list[str],
    session: Session,
) -> dict:
    """确认入库的核心逻辑（供 confirm_ingest 和旧 API 代理调用）。
    
    Args:
        job_id: 任务 ID
        document_id: 文档 ID
        source_name: 来源名称
        problems: 题目列表（字典格式，包含 page/number/section/stem 等）
        figures: 配图映射 {"section||number" 或 "number": [path1, ...]}
        absorbed_numbers: 被合并掉的题目标识列表
        selected_as_wrong: 被标记为错题的题目 key 列表
        session: 数据库会话
        
    Returns:
        {
            "job_id": str,
            "document_id": str,
            "imported_count": int,
            "analysis_job_id": str | None,
        }
    """
    from ..ingest.structure import flatten_problem

    # 获取文档下的所有草稿题目
    existing = (
        session.query(Problem).filter(Problem.document_id == document_id).all()
    )

    # 被合并掉的题目标识
    absorbed_pairs: set[tuple[str, str]] = set()
    absorbed_plain: set[str] = set()
    for raw in absorbed_numbers:
        text = str(raw)
        if "||" in text:
            section, number = text.split("||", 1)
            absorbed_pairs.add((section, number))
        else:
            absorbed_plain.add(text)

    # 删除被合并掉的题目
    if absorbed_pairs or absorbed_plain:
        for problem in existing:
            section = problem.section or ""
            number = str(problem.number)
            if (section, number) in absorbed_pairs or number in absorbed_plain:
                session.query(ProblemImage).filter(
                    ProblemImage.problem_id == problem.id
                ).delete(synchronize_session=False)
                session.query(ProblemTag).filter(
                    ProblemTag.problem_id == problem.id
                ).delete(synchronize_session=False)
                session.query(Solution).filter(
                    Solution.problem_id == problem.id
                ).delete(synchronize_session=False)
                session.delete(problem)
        session.flush()
        existing = (
            session.query(Problem).filter(Problem.document_id == document_id).all()
        )

    # 建立映射
    key_to_problem = {(p.section or "", str(p.number)): p for p in existing}
    stem_to_problem = {p.stem_latex: p for p in existing}

    # 错题选中集合
    wrong_set: set[str] = set(selected_as_wrong)

    imported_ids: list[str] = []
    for data in problems:
        # 支持字典格式和 Pydantic 模型格式
        if hasattr(data, "section"):
            section = data.section or ""
            number = data.number or ""
            stem = data.stem
        else:
            section = data.get("section") or ""
            number = data.get("number") or ""
            stem = (
                flatten_problem(data)
                if data.get("title") or data.get("letter") or data.get("sub_questions")
                else data.get("stem") or ""
            )
            
        problem = key_to_problem.get((section, number)) or stem_to_problem.get(stem)

        if problem is None or problem.id in imported_ids:
            continue

        problem.status = "confirmed"
        problem.section = section or problem.section or ""
        problem.number = number or problem.number or ""
        if stem:
            problem.stem_latex = stem

        # 检查是否被标记为错题
        problem_key = f"{section}||{number}" if section else number
        problem.is_wrong = problem_key in wrong_set

        session.add(problem)

        # 配图处理
        figure_key = f"{section}||{number}"
        figs = figures.get(figure_key) or figures.get(number)
        _attach_figures(session, problem, figs)

        imported_ids.append(problem.id)

    session.commit()

    # 对错题创建分析任务
    wrong_ids = [
        p.id for p in existing if p.id in imported_ids and p.is_wrong
    ]
    analysis_job_id = None
    if wrong_ids:
        analysis_job_id = create_analysis_jobs(
            session, document_id, wrong_ids, source_name
        )

    return {
        "job_id": job_id,
        "document_id": document_id,
        "imported_count": len(imported_ids),
        "analysis_job_id": analysis_job_id,
    }


@router.post("/jobs/{job_id}/confirm", response_model=IngestConfirmResponse)
def confirm_ingest(
    job_id: str,
    request: IngestConfirmRequest,
    session: Session = Depends(get_session),
):
    """确认入库。"""
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "任务不存在")

    if job.status != "review":
        raise HTTPException(400, "任务尚未完成提取或已确认，无法再次确认")

    meta = read_meta(job_id)
    extract_result = meta.get("extract_result") or {}
    document_id = extract_result.get("document_id")
    source_name = str(meta.get("source_name") or "未命名试卷")

    if not document_id:
        raise HTTPException(400, "未找到关联文档")

    # 转换 Pydantic 模型为字典列表
    problems_data = [p.model_dump() for p in request.problems]
    
    result = do_confirm(
        job_id=job_id,
        document_id=document_id,
        source_name=source_name,
        problems=problems_data,
        figures=request.figures,
        absorbed_numbers=request.absorbed_numbers,
        selected_as_wrong=request.selected_as_wrong,
        session=session,
    )

    # 确认入库成功后，更新任务状态为 done 并清理 payload
    job.status = "done"
    session.add(job)
    session.commit()
    
    # 清理 payload 文件
    from ..ingest.payload import cleanup_payload
    cleanup_payload(job_id)

    return IngestConfirmResponse(
        job_id=result["job_id"],
        document_id=result["document_id"],
        imported_count=result["imported_count"],
        analysis_job_id=result["analysis_job_id"],
    )


def _attach_figures(
    session: Session, problem: Problem, figure_list: list[str] | None
) -> None:
    """把配图（dataUrl 或已保存路径）挂到题目上，已存在的路径不重复添加。"""
    import base64

    storage = Storage()
    existing_paths = {
        row.image_path
        for row in session.query(ProblemImage).filter(
            ProblemImage.problem_id == problem.id
        )
    }

    for idx, fig_data in enumerate(figure_list or []):
        if not fig_data:
            continue
        if fig_data.startswith("data:"):
            try:
                header, encoded = fig_data.split(",", 1)
                mime = header.split(";")[0].split(":")[1]
                ext = "png" if "png" in mime else "jpg"
                image_data = base64.b64decode(encoded)

                rel_path = f"media/figures/{problem.id}_{idx}.{ext}"
                if rel_path in existing_paths:
                    continue
                abs_path = storage.data_dir / rel_path
                abs_path.parent.mkdir(parents=True, exist_ok=True)
                abs_path.write_bytes(image_data)
                existing_paths.add(rel_path)

                session.add(
                    ProblemImage(
                        problem_id=problem.id,
                        image_path=rel_path,
                        caption=f"配图{idx + 1}",
                    )
                )
            except Exception as e:
                print(f"保存配图失败: {e}")
        else:
            if fig_data in existing_paths:
                continue
            existing_paths.add(fig_data)
            session.add(
                ProblemImage(
                    problem_id=problem.id,
                    image_path=fig_data,
                    caption=f"配图{idx + 1}",
                )
            )


@router.post("/jobs/{job_id}/cancel")
def cancel_ingest(
    job_id: str,
    session: Session = Depends(get_session),
):
    """取消任务。"""
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "任务不存在")

    success = ingest_cancel(job_id)
    if not success:
        raise HTTPException(400, "任务已完成或已取消，无法再次取消")

    session.refresh(job)
    meta = read_meta(job_id)

    return {
        "success": True,
        "job": _job_to_brief(job, meta).model_dump(),
        "message": "取消请求已发送" if job.status == "running" else "任务已取消",
    }


@router.delete("/jobs/{job_id}")
def delete_ingest(
    job_id: str,
    cascade: bool = Query(False),
    session: Session = Depends(get_session),
):
    """删除任务。"""
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(404, "任务不存在")

    deleted = {
        "job_ids": [job_id],
        "problem_count": 0,
        "document_deleted": False,
        "document_id": None,
    }

    document_id = job.document_id

    # 删除子任务
    children = session.query(Job).filter(Job.parent_job_id == job_id).all()
    for child in children:
        deleted["job_ids"].append(child.id)
        child_payload = payload_dir(child.id)
        if child_payload.exists():
            shutil.rmtree(child_payload, ignore_errors=True)
        session.delete(child)

    # 清理当前任务的 payload 文件
    job_payload = payload_dir(job_id)
    if job_payload.exists():
        shutil.rmtree(job_payload, ignore_errors=True)
    clear_cancelled(job_id)

    # 级联删除
    if cascade and document_id:
        deleted["document_id"] = document_id
        storage = Storage()

        # 删除文档下的所有 Problem
        problems = (
            session.query(Problem).filter(Problem.document_id == document_id).all()
        )
        for p in problems:
            session.query(Solution).filter(Solution.problem_id == p.id).delete()
            session.query(ProblemTag).filter(ProblemTag.problem_id == p.id).delete()
            session.query(ProblemImage).filter(ProblemImage.problem_id == p.id).delete()
            session.delete(p)
            deleted["problem_count"] += 1

        # 删除文档关联的所有 Job
        related_jobs = (
            session.query(Job)
            .filter(Job.document_id == document_id, Job.id != job_id)
            .all()
        )
        for rj in related_jobs:
            if rj.id not in deleted["job_ids"]:
                deleted["job_ids"].append(rj.id)
                rj_payload = payload_dir(rj.id)
                if rj_payload.exists():
                    shutil.rmtree(rj_payload, ignore_errors=True)
                session.delete(rj)

        # 删除文档
        doc = session.get(Document, document_id)
        if doc:
            doc_media = storage.data_dir / "media" / "pages" / document_id
            if doc_media.exists():
                shutil.rmtree(doc_media, ignore_errors=True)
            session.delete(doc)
            deleted["document_deleted"] = True

    session.delete(job)
    session.commit()

    return {
        "success": True,
        "deleted": deleted,
    }


@router.get("/jobs/{job_id}/children")
def get_ingest_children(
    job_id: str,
    session: Session = Depends(get_session),
):
    """获取子任务列表。"""
    if session.get(Job, job_id) is None:
        raise HTTPException(404, "任务不存在")

    children = (
        session.query(Job)
        .filter(Job.parent_job_id == job_id)
        .order_by(Job.created_at)
        .all()
    )

    result = []
    for job in children:
        try:
            detail = json.loads(job.detail_json) if job.detail_json else {}
        except (json.JSONDecodeError, TypeError):
            detail = {}

        problem_id = detail.get("problem_id")
        problem_stem = ""
        if problem_id:
            problem = session.get(Problem, problem_id)
            if problem:
                problem_stem = (
                    problem.stem_latex[:50] + "..."
                    if len(problem.stem_latex) > 50
                    else problem.stem_latex
                )

        result.append(
            {
                "id": job.id,
                "status": job.status,
                "progress": job.progress,
                "error": job.error,
                "token_input": job.token_input,
                "token_output": job.token_output,
                "problem_id": problem_id,
                "problem_stem": problem_stem,
                "created_at": job.created_at.isoformat(),
                "updated_at": job.updated_at.isoformat(),
            }
        )

    return result
