"""试卷 + 答题卡合并上传：文件可混合提交，由后台 AI 识别角色后分别入库与判分。

新增「指定错题」模式（异步）：
- GET /exam/selective/jobs - 列出指定错题任务
- GET /exam/selective/jobs/{job_id} - 获取任务详情
- POST /exam/import-selected - 创建异步导入任务
- POST /exam/selective/jobs/{job_id}/cancel - 取消任务
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import List, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..db import get_session
from ..exam.classify import IMAGE_SUFFIXES
from ..exam.prompts import SUBJECT_PROFILES, unsupported_subject_message
from ..exam.queue import enqueue, read_meta, save_payload, cancel_job, get_queue_status
from ..ingest.queue import get_queue_status as get_ingest_queue_status
from ..exam.selective_queue import get_queue_status as get_selective_queue_status
from ..feature_flags import use_new_ingest
from ..models import Document, Job, JobLog, Problem, Solution, ProblemTag, ProblemImage
from .auth import require_admin

router = APIRouter(prefix="/exam", tags=["exam"], dependencies=[Depends(require_admin)])
logger = logging.getLogger(__name__)


def _ensure_supported_subject(subject: str) -> str:
    """显式传入的科目必须是已注册学科；空字符串表示交给后端自动识别。"""
    key = (subject or "").strip().lower()
    if key and key not in SUBJECT_PROFILES:
        raise HTTPException(400, unsupported_subject_message(key))
    return key


def _legacy_write_unavailable() -> None:
    raise HTTPException(409, detail={"code": "workflow_route_required",
        "detail": "旧导入/配图/删除流程暂不支持安全写入；请使用上传批次、校验台和统一任务 API"})


def _ensure_document_draft(session: Session, document_id: str) -> None:
    """发布状态是唯一权威：已发布试卷的任何写入都拒绝，草稿才放行。

    公开入口已被 _legacy_write_unavailable() 整体关闭，这里是对复用型
    辅助函数（入库/合并/配图）的纵深防御，保证即便被内部复用也绝不
    改动或删除已发布内容，与 routes/ingest.py 的 published_read_only 对齐。
    """
    document = session.get(Document, document_id, populate_existing=True)
    if document is None or document.publication_status != "draft":
        raise HTTPException(409, detail={"code": "published_read_only",
            "detail": "已发布试卷只读，请先整卷退回校验台"})


def _job_brief(job: Job, meta: dict) -> dict:
    return {
        "id": job.id,
        "document_id": job.document_id,
        "source_name": str(meta.get("source_name") or "未命名试卷"),
        "status": job.status,
        "stage": job.stage,
        "progress": job.progress,
        "error": job.error,
        "paper_pages": int(meta.get("paper_pages") or 0),
        "answer_pages": int(meta.get("answer_pages") or 0),
        "files": meta.get("files") or [],
        "created_at": job.created_at.isoformat(),
        "updated_at": job.updated_at.isoformat(),
    }


@router.get("/jobs")
def list_exam_jobs(
    limit: int = Query(20, ge=1, le=100),
    session: Session = Depends(get_session),
) -> list[dict]:
    """最近的试卷导入任务；页面离开后仍可从这里找回正在跑的任务。"""
    jobs = session.query(Job).order_by(Job.created_at.desc()).limit(200).all()
    result: list[dict] = []
    for job in jobs:
        meta = read_meta(job.id)
        if not meta:
            continue
        result.append(_job_brief(job, meta))
        if len(result) >= limit:
            break
    return result


@router.get("/jobs/{job_id}/logs")
def get_exam_job_logs(
    job_id: str,
    after: int = Query(0, ge=0),
    limit: int = Query(500, ge=1, le=2000),
    session: Session = Depends(get_session),
) -> dict:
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


@router.post("/jobs/{job_id}/cancel")
def cancel_exam_job(
    job_id: str,
    session: Session = Depends(get_session),
) -> dict:
    """取消任务。排队中的任务立即取消，运行中的任务在下一个检查点中止。"""
    _legacy_write_unavailable()
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "任务不存在")
    
    success = cancel_job(job_id)
    if not success:
        raise HTTPException(400, "任务已完成或已取消，无法再次取消")
    
    # 刷新状态
    session.refresh(job)
    meta = read_meta(job_id)
    return {
        "success": True,
        "job": _job_brief(job, meta),
        "message": "取消请求已发送" if job.status == "running" else "任务已取消",
    }


@router.get("/queue/status")
def get_exam_queue_status() -> dict:
    """获取旧导入队列与统一导入队列的汇总状态。"""
    exam_queue = get_queue_status()
    ingest_queue = get_ingest_queue_status()
    selective_queue = get_selective_queue_status()
    return {
        "queue_size": exam_queue["queue_size"] + ingest_queue["queue_size"] + selective_queue["queue_size"],
        "worker_alive": exam_queue["worker_alive"] or ingest_queue["worker_alive"] or selective_queue["worker_alive"],
        "cancelled_count": exam_queue["cancelled_count"] + ingest_queue["cancelled_count"] + selective_queue["cancelled_count"],
        "exam_worker_alive": exam_queue["worker_alive"],
        "ingest_worker_alive": ingest_queue["worker_alive"],
        "selective_worker_alive": selective_queue["worker_alive"],
    }


@router.post("/import")
def create_exam_import(
    files: list[UploadFile] = File(...),
    subject: str = Form("math"),
    skip_solutions: bool = Form(False),
    session: Session = Depends(get_session),
) -> dict:
    _legacy_write_unavailable()
    if not files:
        raise HTTPException(400, "请至少上传一份文件")
    subject = _ensure_supported_subject(subject)

    payload: list[tuple[str, bytes]] = []
    for upload in files:
        name = Path(upload.filename or "未命名文件").name
        suffix = Path(name).suffix.lower()
        if suffix and suffix != ".pdf" and suffix not in IMAGE_SUFFIXES:
            raise HTTPException(400, f"不支持的文件类型：{name}")
        data = upload.file.read()
        if data:
            payload.append((name, data))
    if not payload:
        raise HTTPException(400, "上传的文件为空，请重新选择")

    source_name = payload[0][0]
    document = Document(subject=subject, source_name=source_name, page_count=0)
    session.add(document)
    session.flush()
    job = Job(
        document_id=document.id,
        stage="preprocess",
        status="queued",
        progress=0.0,
        detail_json=json.dumps({"phase": "queued", "files": len(payload)}, ensure_ascii=False),
    )
    session.add(job)
    session.commit()

    document_id = document.id
    job_id = job.id
    save_payload(
        job_id,
        files=payload,
        source_name=source_name,
        subject=subject,
        skip_solutions=skip_solutions,
    )
    enqueue(job_id)
    return {
        "document_id": document_id,
        "job_id": job_id,
        "files": [{"name": name} for name, _data in payload],
    }


@router.get("/jobs/{job_id}/children")
def get_job_children(
    job_id: str,
    session: Session = Depends(get_session),
) -> list[dict]:
    """获取母任务的所有子任务"""
    children = session.query(Job).filter(Job.parent_job_id == job_id).order_by(Job.created_at).all()
    
    result = []
    for job in children:
        try:
            detail = json.loads(job.detail_json) if job.detail_json else {}
        except:
            detail = {}
        
        # 获取关联的题目信息
        problem_id = detail.get("problem_id")
        problem_stem = ""
        if problem_id:
            problem = session.get(Problem, problem_id)
            if problem:
                problem_stem = problem.stem_latex[:50] + "..." if len(problem.stem_latex) > 50 else problem.stem_latex
        
        result.append({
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
        })
    
    return result


@router.get("/jobs/{job_id}/delete-preview")
def get_delete_preview(
    job_id: str,
    session: Session = Depends(get_session),
) -> dict:
    """获取删除任务时会影响的数据预览"""
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    
    # 统计子任务
    child_count = session.query(Job).filter(Job.parent_job_id == job_id).count()
    
    # 统计关联数据
    problem_count = 0
    total_problem_count = 0
    related_job_count = 0
    document_name = None
    document_id = job.document_id
    
    if document_id:
        # 统计所有题目
        total_problem_count = session.query(Problem).filter(
            Problem.document_id == document_id
        ).count()
        
        # 统计错题
        problem_count = session.query(Problem).filter(
            Problem.document_id == document_id,
            Problem.is_wrong == True
        ).count()
        
        # 统计关联的其他任务
        related_job_count = session.query(Job).filter(
            Job.document_id == document_id,
            Job.id != job_id
        ).count()
        
        doc = session.get(Document, document_id)
        if doc:
            document_name = doc.source_name
    
    return {
        "job_id": job_id,
        "document_id": document_id,
        "document_name": document_name,
        "child_count": child_count,
        "problem_count": problem_count,
        "total_problem_count": total_problem_count,
        "related_job_count": related_job_count,
    }


@router.delete("/jobs/{job_id}")
def delete_job(
    job_id: str,
    cascade: bool = Query(False, description="是否级联删除关联数据"),
    session: Session = Depends(get_session),
) -> dict:
    """删除任务，可选级联删除关联的题目和文档
    
    这是统一的删除入口，无论从任务队列还是最近上传删除都调用此 API。
    """
    _legacy_write_unavailable()
    from ..exam.selective_queue import payload_dir
    from ..storage import Storage
    import shutil
    
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    
    # 收集要删除的内容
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
        # 清理子任务的 payload 文件
        child_payload = payload_dir(child.id)
        if child_payload.exists():
            shutil.rmtree(child_payload, ignore_errors=True)
        session.delete(child)
    
    # 清理当前任务的 payload 文件
    job_payload = payload_dir(job_id)
    if job_payload.exists():
        shutil.rmtree(job_payload, ignore_errors=True)
    
    # 级联删除：删除关联的文档和所有题目
    if cascade and document_id:
        deleted["document_id"] = document_id
        
        # 删除文档下的所有 Problem（不仅仅是错题）
        problems = session.query(Problem).filter(
            Problem.document_id == document_id
        ).all()
        
        for p in problems:
            # 删除关联的 Solution, ProblemTag, ProblemImage
            session.query(Solution).filter(Solution.problem_id == p.id).delete()
            session.query(ProblemTag).filter(ProblemTag.problem_id == p.id).delete()
            session.query(ProblemImage).filter(ProblemImage.problem_id == p.id).delete()
            session.delete(p)
            deleted["problem_count"] += 1
        
        # 删除文档关联的所有 Job（包括 extract/import/analyze 等）
        related_jobs = session.query(Job).filter(
            Job.document_id == document_id,
            Job.id != job_id  # 排除当前任务，稍后删除
        ).all()
        for rj in related_jobs:
            if rj.id not in deleted["job_ids"]:
                deleted["job_ids"].append(rj.id)
                # 清理 payload 文件
                rj_payload = payload_dir(rj.id)
                if rj_payload.exists():
                    shutil.rmtree(rj_payload, ignore_errors=True)
                session.delete(rj)
        
        # 删除文档
        doc = session.get(Document, document_id)
        if doc:
            # 清理文档关联的媒体文件
            storage = Storage()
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


# ---------------------------------------------------------------- 指定错题模式（异步）

from ..exam.selective_queue import (
    enqueue as selective_enqueue,
    save_extract_payload,
    save_import_payload,
    read_meta as selective_read_meta,
    cancel_job as selective_cancel_job,
)


class ExtractJobResponse(BaseModel):
    """V2: 提取任务响应"""
    job_id: str
    source_name: str
    status: str


class ImportSelectedRequest(BaseModel):
    job_id: str  # extract 任务的 job_id
    selected_numbers: List[str] = []  # 用户选中的题号（mode="wrong" 时必填）
    figures: dict = {}  # 题目标识（大题||题号）-> 配图路径列表，如 {"一、选择题||1": ["path1.png"]}
    problems: List[dict] = []  # 前端拖拽合并后的题目列表（覆盖任务结果，按展示顺序）
    absorbed_numbers: List[str] = []  # 被合并掉的题目标识（大题||题号），入库时删除对应草稿
    with_analysis: bool = True
    mode: Literal["wrong", "paper"] = "paper"  # paper=整卷入库（非错题）；wrong=旧版错题标记


class ImportSelectedResponse(BaseModel):
    job_id: str
    source_name: str
    status: str


@router.post("/extract", response_model=ExtractJobResponse)
async def extract_problems(
    file: UploadFile = File(...),
    subject: str = Form(""),  # 可选，为空时自动识别
    session: Session = Depends(get_session),
):
    """V2: 上传 PDF/图片，创建异步提取任务。
    
    当 USE_NEW_INGEST=true 时，代理到新 ingest API；
    否则使用旧的 selective 流程。
    
    - 自动识别科目（如果未指定）
    - 提取题目文字（不含 bbox），用户手动截图配图
    - 返回 job_id，前端轮询 /selective/jobs/{job_id} 获取进度和结果
    """
    _legacy_write_unavailable()
    if file.filename is None:
        raise HTTPException(400, "缺少文件名")
    subject = _ensure_supported_subject(subject)

    content = await file.read()
    
    # Feature Flag: 使用新流程还是旧流程
    if use_new_ingest():
        logger.info(f"[extract] 使用新 ingest 流程处理: {file.filename}")
        return _proxy_to_ingest_create(content, file.filename, subject, session)
    
    logger.info(f"[extract] 使用旧 selective 流程处理: {file.filename}")
    
    # 旧流程：创建 Job（科目待定，在处理时自动识别）
    job = Job(
        document_id="",
        job_kind="extract",
        stage="extract",
        status="queued",
        progress=0.0,
        detail_json=json.dumps({
            "type": "extract",
            "source_name": file.filename,
            "auto_subject": not subject,  # 标记是否需要自动识别科目
        }, ensure_ascii=False),
    )
    session.add(job)
    session.commit()
    
    # 保存 payload（subject 可能为空，处理时自动识别）
    save_extract_payload(
        job.id,
        file_data=content,
        file_name=file.filename,
        subject=subject,
    )
    
    # 入队
    selective_enqueue(job.id)
    
    return ExtractJobResponse(
        job_id=job.id,
        source_name=file.filename,
        status="queued",
    )


@router.post("/import-selected", response_model=ImportSelectedResponse)
async def import_selected(
    request: ImportSelectedRequest,
    session: Session = Depends(get_session),
):
    """整卷入库（默认）或旧版错题导入，后台异步分析。
    
    根据任务类型判断使用哪个流程：
    - job_kind="ingest" 的任务使用新 ingest 流程
    - job_kind="extract" 的任务使用旧 selective 流程
    """
    _legacy_write_unavailable()
    if request.mode == "wrong" and not request.selected_numbers:
        raise HTTPException(400, "未选择任何题目")
    
    # 检查任务类型
    job = session.get(Job, request.job_id)
    if not job:
        raise HTTPException(400, "任务不存在")
    
    # Feature Flag: 根据任务类型选择流程
    # 新 ingest 任务使用新流程代理
    if job.job_kind == "ingest":
        logger.info(f"[import-selected] 任务 {request.job_id} 使用新 ingest 流程")
        result = _proxy_to_ingest_confirm(
            job_id=request.job_id,
            selected_numbers=request.selected_numbers,
            figures=request.figures,
            problems=request.problems,
            absorbed_numbers=request.absorbed_numbers,
            with_analysis=request.with_analysis,
            mode=request.mode,
            session=session,
        )
        return ImportSelectedResponse(
            job_id=result["job_id"],
            source_name=result["source_name"],
            status=result["status"],
        )
    
    logger.info(f"[import-selected] 任务 {request.job_id} 使用旧 selective 流程")

    # 旧流程：读取任务结果
    task_meta = selective_read_meta(request.job_id)
    if not task_meta:
        raise HTTPException(400, "任务不存在")
    
    task_type = task_meta.get("type")
    if task_type != "extract":
        raise HTTPException(400, f"不支持的任务类型: {task_type}")
    result = task_meta.get("extract_result")
    
    if not result:
        raise HTTPException(400, "任务未完成")
    
    document_id = result.get("document_id", "")
    problems_data = request.problems or result.get("problems", [])
    source_name = result.get("source_name", "unknown.pdf")
    subject = task_meta.get("subject", "math")
    
    if not document_id:
        raise HTTPException(400, "文档不存在，请使用新版提取接口")
    
    # 1. 入库（同步，很快）：整卷模式确认全部题目，错题模式只标记选中题目
    if request.mode == "paper":
        imported_problem_ids = _import_paper_problems(
            session, document_id, problems_data, request.figures, request.absorbed_numbers
        )
    else:
        imported_problem_ids = _mark_wrong_problems(
            session, document_id, request.selected_numbers, problems_data, request.figures
        )

    # 2. 创建分析任务（母任务 + 子任务）
    from ..exam.analysis_queue import create_analysis_jobs
    
    if request.with_analysis and imported_problem_ids:
        parent_job_id = create_analysis_jobs(
            session, document_id, imported_problem_ids, source_name
        )
    else:
        parent_job_id = None
    
    return ImportSelectedResponse(
        job_id=parent_job_id or request.job_id,
        source_name=source_name,
        status="queued" if parent_job_id else "done",
    )


def _attach_figures(session: Session, problem: Problem, figure_list: list[str] | None) -> None:
    """把配图（dataUrl 或已保存路径）挂到题目上，已存在的路径不重复添加。"""
    from ..storage import Storage
    import base64

    _ensure_document_draft(session, problem.document_id)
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

                session.add(ProblemImage(
                    problem_id=problem.id,
                    image_path=rel_path,
                    caption=f"配图{idx + 1}",
                ))
            except Exception as e:
                print(f"保存配图失败: {e}")
        else:
            if fig_data in existing_paths:
                continue
            existing_paths.add(fig_data)
            session.add(ProblemImage(
                problem_id=problem.id,
                image_path=fig_data,
                caption=f"配图{idx + 1}",
            ))


def _import_paper_problems(
    session: Session,
    document_id: str,
    problems_data: list[dict],
    figures: dict[str, list[str]] | None = None,
    absorbed_numbers: list[str] | None = None,
) -> list[str]:
    """整卷入库：确认整份试卷的全部题目（非错题），写入题号/大题并挂配图。

    absorbed_numbers: 前端拖拽合并后被并入其他题的题目标识，入库时删除对应草稿。
        每项形如 "大题||题号"（同一份卷子各大题会重新编号，题号本身不唯一）；
        兼容旧前端只传题号的写法。
    """
    _ensure_document_draft(session, document_id)
    absorbed_pairs: set[tuple[str, str]] = set()
    absorbed_plain: set[str] = set()
    for raw in absorbed_numbers or []:
        text = str(raw)
        if "||" in text:
            section, number = text.split("||", 1)
            absorbed_pairs.add((section, number))
        else:
            absorbed_plain.add(text)

    existing = session.query(Problem).filter(
        Problem.document_id == document_id
    ).all()

    def _is_absorbed(problem: Problem) -> bool:
        section = problem.section or ""
        number = str(problem.number)
        return (section, number) in absorbed_pairs or number in absorbed_plain

    if absorbed_pairs or absorbed_plain:
        for problem in existing:
            if not _is_absorbed(problem):
                continue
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
        existing = [p for p in existing if not _is_absorbed(p)]

    key_to_problem = {(p.section or "", str(p.number)): p for p in existing}
    stem_to_problem = {p.stem_latex: p for p in existing}
    imported_ids: list[str] = []

    if problems_data:
        for data in problems_data:
            section = str(data.get("section") or "")
            number = str(data.get("number") or "")
            problem = key_to_problem.get((section, number)) or stem_to_problem.get(
                data.get("stem", "")
            )
            if problem is None or problem.id in imported_ids:
                continue
            problem.status = "confirmed"
            problem.is_wrong = False
            problem.section = section or problem.section or ""
            problem.number = number or problem.number or ""
            # 合并后的题干与草稿不同，这里显式覆盖
            merged_stem = str(data.get("stem") or "")
            if merged_stem:
                problem.stem_latex = merged_stem
            session.add(problem)
            # 配图按「大题||题号」定位，兼容旧前端只传题号
            figure_map = figures or {}
            figs = figure_map.get(f"{section}||{number}")
            if figs is None:
                figs = figure_map.get(number)
            _attach_figures(session, problem, figs)
            imported_ids.append(problem.id)
    else:
        # 兜底：没有提取明细时，整卷确认该文档下的全部题目
        for problem in existing:
            problem.status = "confirmed"
            problem.is_wrong = False
            session.add(problem)
            imported_ids.append(problem.id)

    session.commit()
    return imported_ids


def _mark_wrong_problems(
    session: Session,
    document_id: str,
    selected_numbers: list[str],
    problems_data: list[dict],
    figures: dict[str, list[str]] | None = None,
) -> list[str]:
    """旧版：快速标记错题，返回 problem IDs。"""
    _ensure_document_draft(session, document_id)
    # 建立题号到数据的映射
    number_to_data = {p["number"]: p for p in problems_data}

    existing = session.query(Problem).filter(
        Problem.document_id == document_id
    ).all()
    stem_to_problem = {p.stem_latex: p for p in existing}

    marked_ids = []
    for number in selected_numbers:
        data = number_to_data.get(number)
        if not data:
            continue
        problem = stem_to_problem.get(data.get("stem", ""))
        if problem is None:
            continue
        problem.is_wrong = True
        problem.analysis_status = "pending"
        problem.section = str(data.get("section") or problem.section or "")
        problem.number = str(data.get("number") or problem.number or "")
        session.add(problem)
        marked_ids.append(problem.id)
        _attach_figures(session, problem, (figures or {}).get(number, []))

    session.commit()
    return marked_ids


def _selective_job_brief(job: Job) -> dict:
    """构建 selective job 的简要信息。"""
    try:
        detail = json.loads(job.detail_json) if job.detail_json else {}
    except json.JSONDecodeError:
        detail = {}
    
    return {
        "id": job.id,
        "type": detail.get("type", "unknown"),
        "source_name": detail.get("source_name", "未命名"),
        "status": job.status,
        "stage": job.stage,
        "progress": job.progress,
        "error": job.error,
        "detail": detail,
        "created_at": job.created_at.isoformat(),
        "updated_at": job.updated_at.isoformat(),
    }


@router.get("/selective/jobs")
def list_selective_jobs(
    limit: int = Query(20, ge=1, le=100),
    session: Session = Depends(get_session),
) -> list[dict]:
    """列出指定错题模式的任务。
    
    查询条件：job_kind 为 extract/locate/import/analyze 的任务，
    或者 stage 为 extract/locate（旧版兼容）。
    排除子任务（parent_job_id 不为空的）。
    """
    jobs = (
        session.query(Job)
        .filter(
            # 新版：通过 job_kind 识别
            Job.job_kind.in_(["extract", "locate", "import", "analyze"])
            # 旧版兼容只检查没有 job_kind 的记录；新版 ingest 在建文档前
            # document_id 也是空串，不能仅凭 document_id 把它当 selective 任务。
            | (
                (Job.job_kind == "")
                & (Job.stage.in_(["extract", "locate"]) | (Job.document_id == ""))
            )
            | (
                Job.job_kind.is_(None)
                & (Job.stage.in_(["extract", "locate"]) | (Job.document_id == ""))
            )
        )
        # 排除子任务
        .filter(Job.parent_job_id.is_(None))
        .order_by(Job.created_at.desc())
        .limit(limit)
        .all()
    )
    return [_selective_job_brief(job) for job in jobs]


@router.get("/selective/jobs/{job_id}")
def get_selective_job(
    job_id: str,
    session: Session = Depends(get_session),
) -> dict:
    """获取指定错题任务的详情。"""
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "任务不存在")
    return _selective_job_brief(job)


@router.post("/selective/jobs/{job_id}/cancel")
def cancel_selective_job(
    job_id: str,
    session: Session = Depends(get_session),
) -> dict:
    """取消指定错题任务。"""
    _legacy_write_unavailable()
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "任务不存在")
    
    success = selective_cancel_job(job_id)
    if not success:
        raise HTTPException(400, "任务已完成或已取消")
    
    session.refresh(job)
    return {
        "success": True,
        "job": _selective_job_brief(job),
    }


# ---------------------------------------------------------------- 配图上传 API

from ..storage import Storage

FIGURES_DIR_NAME = "figures"


@router.post("/selective/jobs/{job_id}/figures")
async def upload_figure(
    job_id: str,
    problem_number: str = Form(...),
    figure: UploadFile = File(...),
    session: Session = Depends(get_session),
):
    """上传题目配图（用户在前端截取后上传）。
    
    返回配图的存储路径，供导入时使用。
    """
    _legacy_write_unavailable()
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "任务不存在")
    
    if job.status != "done":
        raise HTTPException(400, "任务未完成，无法上传配图")
    
    storage = Storage()
    figures_dir = storage.data_dir / "media" / FIGURES_DIR_NAME / job_id
    figures_dir.mkdir(parents=True, exist_ok=True)
    
    # 生成唯一文件名
    import uuid
    ext = Path(figure.filename or "image.png").suffix.lower() or ".png"
    filename = f"p{problem_number}_{uuid.uuid4().hex[:8]}{ext}"
    
    content = await figure.read()
    file_path = figures_dir / filename
    file_path.write_bytes(content)
    
    # 返回相对路径
    relative_path = str(file_path.relative_to(storage.data_dir))
    
    return {
        "success": True,
        "problem_number": problem_number,
        "figure_path": relative_path,
        "filename": filename,
    }


@router.delete("/selective/jobs/{job_id}/figures/{filename}")
def delete_figure(
    job_id: str,
    filename: str,
    session: Session = Depends(get_session),
):
    """删除题目配图。"""
    _legacy_write_unavailable()
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(404, "任务不存在")
    
    storage = Storage()
    file_path = storage.data_dir / "media" / FIGURES_DIR_NAME / job_id / filename
    
    if not file_path.exists():
        raise HTTPException(404, "配图不存在")
    
    file_path.unlink()
    
    return {
        "success": True,
        "filename": filename,
    }


# ---------------------------------------------------------------- 兼容层代理函数


def _proxy_to_ingest_create(
    file_data: bytes,
    file_name: str,
    subject: str,
    session: Session,
) -> ExtractJobResponse:
    """将旧 /exam/extract 请求代理到新 ingest API。
    
    参数映射：
    - file_data, file_name -> files: [(file_name, file_data)]
    - subject              -> subject（保持不变，空字符串表示自动检测）
    
    返回值转换：
    - 新 API 返回 {"document_id": str, "job_id": str, "files": [...]}
    - 旧 API 期望 {"job_id": str, "source_name": str, "status": str}
    """
    from ..ingest import enqueue as ingest_enqueue
    from ..ingest.payload import save_payload as ingest_save_payload
    
    logger.info(f"[代理] /exam/extract -> ingest, file={file_name}, subject={subject or '自动识别'}")
    
    # 创建 Job（使用新 ingest 流水线）
    job = Job(
        document_id="",
        job_kind="ingest",
        stage="preprocess",
        status="queued",
        progress=0.0,
        detail_json=json.dumps({
            "type": "ingest",
            "source_name": file_name,
            "mode": "full",  # extract API 默认使用 full 模式
            "auto_subject": not subject,
            "proxied_from": "extract",  # 标记代理来源
        }, ensure_ascii=False),
    )
    session.add(job)
    session.commit()
    
    # 保存 payload
    ingest_save_payload(
        job.id,
        files=[(file_name, file_data)],
        source_name=file_name,
        subject=subject,
        mode="full",
    )
    
    # 入队
    ingest_enqueue(job.id)
    
    logger.info(f"[代理] 任务已创建: job_id={job.id}")
    
    # 返回兼容旧 API 的格式
    return ExtractJobResponse(
        job_id=job.id,
        source_name=file_name,
        status="queued",
    )


def _proxy_to_ingest_confirm(
    job_id: str,
    selected_numbers: list[str],
    figures: dict,
    problems: list[dict],
    absorbed_numbers: list[str],
    with_analysis: bool,
    mode: str,
    session: Session,
) -> ImportSelectedResponse:
    """将旧 /exam/import-selected 请求代理到新 ingest confirm API。
    
    参数映射：
    - job_id           -> ingest_job_id（需验证是 ingest 任务）
    - selected_numbers -> 根据 mode 处理，转换为 selected_as_wrong
    - figures          -> figures（保持不变）
    - problems         -> 使用前端传入或从任务结果获取
    - absorbed_numbers -> absorbed_numbers（保持不变）
    - with_analysis    -> 仅当有错题时触发分析
    - mode             -> mode（"paper" | "wrong"）
    
    返回值转换：
    - 新 API 返回确认结果
    - 旧 API 期望 {"job_id": str, "source_name": str, "status": str}
    """
    from ..ingest.payload import read_meta as ingest_read_meta
    from .ingest import do_confirm
    
    logger.info(f"[代理] /exam/import-selected -> ingest confirm, job_id={job_id}, mode={mode}")
    
    # 1. 获取任务
    job = session.get(Job, job_id)
    if not job:
        raise HTTPException(404, "任务不存在")
    
    # 2. 读取任务元数据
    meta = ingest_read_meta(job_id)
    extract_result = meta.get("extract_result") or {}
    document_id = extract_result.get("document_id")
    source_name = str(meta.get("source_name") or "未命名试卷")
    
    if not document_id:
        raise HTTPException(400, "未找到关联文档，请确认任务已完成")
    
    # 3. 处理题目数据
    # 优先使用前端传入的 problems（可能经过合并）
    # 如果没有，则从任务结果中获取
    problems_data = problems or extract_result.get("problems") or []
    
    # 4. 处理错题标记
    # mode="wrong" 时，selected_numbers 中的题目标记为错题
    # mode="paper" 时，所有题目都是非错题
    selected_as_wrong: list[str] = []
    if mode == "wrong":
        # 将 selected_numbers（题号）转换为 problem key 格式
        for data in problems_data:
            number = str(data.get("number") or "")
            section = str(data.get("section") or "")
            if number in selected_numbers:
                # 生成 key: "section||number" 或 "number"
                key = f"{section}||{number}" if section else number
                selected_as_wrong.append(key)
    
    logger.info(f"[代理] document_id={document_id}, problems={len(problems_data)}, wrong={len(selected_as_wrong)}")
    
    # 5. 调用新 confirm 逻辑
    result = do_confirm(
        job_id=job_id,
        document_id=document_id,
        source_name=source_name,
        problems=problems_data,
        figures=figures,
        absorbed_numbers=absorbed_numbers,
        selected_as_wrong=selected_as_wrong,
        session=session,
    )
    
    logger.info(f"[代理] 确认完成: imported={result['imported_count']}, analysis_job={result.get('analysis_job_id')}")
    
    # 6. 返回兼容旧 API 的格式
    return ImportSelectedResponse(
        job_id=result.get("analysis_job_id") or job_id,
        source_name=source_name,
        status="queued" if result.get("analysis_job_id") else "done",
    )
