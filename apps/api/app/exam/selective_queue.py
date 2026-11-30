"""指定错题模式的异步任务队列 V2。

V2 流程：
1. 用户上传 PDF → 创建 Job(type=extract) → 入队
2. Worker 提取题目文字 → 保存结果到 Job.detail_json
3. 用户在前端勾选错题 + 手动截图配图 → 调用 import-selected
4. Worker 导入选中题目 → 深度分析
"""

from __future__ import annotations

import json
import logging
import queue
import threading
from pathlib import Path
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..config import MEDIA_DIR
from ..db import SessionLocal
from ..models import Document, Job, JobLog, utcnow
from ..storage import Storage
from .importer import render_pdf_pages
from .prompts import get_profile
from .selective import (
    # V2: 纯文字提取
    extract_problems_from_pages,
    ExtractResult,
    # V1: bbox 定位（保留兼容）
    locate_problems_in_pages,
    LocateResult,
    # 导入
    import_selected_problems,
    SelectiveImportOptions,
)
from .vlm import ExamVLM

logger = logging.getLogger(__name__)

SELECTIVE_JOBS_DIR = MEDIA_DIR / "selective_jobs"
_QUEUE: "queue.Queue[str]" = queue.Queue()
_WORKER: threading.Thread | None = None
_LOCK = threading.Lock()

# 任务取消标志
_CANCELLED: set[str] = set()
_CANCELLED_LOCK = threading.Lock()


class _CancelledException(Exception):
    pass


def payload_dir(job_id: str) -> Path:
    return SELECTIVE_JOBS_DIR / job_id


def save_extract_payload(
    job_id: str,
    *,
    file_data: bytes,
    file_name: str,
    subject: str,
) -> None:
    """保存提取任务的 payload（V2）。"""
    target = payload_dir(job_id)
    target.mkdir(parents=True, exist_ok=True)
    
    # 保存文件
    suffix = Path(file_name).suffix.lower()
    stored = f"source{suffix}"
    (target / stored).write_bytes(file_data)
    
    # 保存元数据
    meta = {
        "type": "extract",  # V2: extract
        "file_name": file_name,
        "stored": stored,
        "subject": subject,
        "created_at": utcnow().isoformat(),
    }
    (target / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def save_locate_payload(
    job_id: str,
    *,
    file_data: bytes,
    file_name: str,
    subject: str,
) -> None:
    """保存定位任务的 payload（V1 兼容）。"""
    target = payload_dir(job_id)
    target.mkdir(parents=True, exist_ok=True)
    
    # 保存文件
    suffix = Path(file_name).suffix.lower()
    stored = f"source{suffix}"
    (target / stored).write_bytes(file_data)
    
    # 保存元数据
    meta = {
        "type": "locate",
        "file_name": file_name,
        "stored": stored,
        "subject": subject,
        "created_at": utcnow().isoformat(),
    }
    (target / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def save_import_payload(
    job_id: str,
    *,
    page_images: list[str],
    selected_numbers: list[str],
    source_name: str,
    subject: str,
    with_analysis: bool,
    figures: dict[str, list[str]] | None = None,  # 题号 -> 配图路径列表
    problems: list[dict] | None = None,  # 提取的题目数据（V2）
    document_id: str = "",  # V2: 来自 extract 阶段的文档 ID
) -> None:
    """保存导入任务的 payload。"""
    target = payload_dir(job_id)
    target.mkdir(parents=True, exist_ok=True)
    
    meta = {
        "type": "import",
        "page_images": page_images,
        "selected_numbers": selected_numbers,
        "source_name": source_name,
        "subject": subject,
        "with_analysis": with_analysis,
        "figures": figures or {},
        "problems": problems or [],
        "document_id": document_id,  # V2
        "created_at": utcnow().isoformat(),
    }
    (target / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def read_meta(job_id: str) -> dict[str, Any]:
    path = payload_dir(job_id) / "meta.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _write_meta(job_id: str, meta: dict[str, Any]) -> None:
    target = payload_dir(job_id)
    target.mkdir(parents=True, exist_ok=True)
    (target / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


class _Reporter:
    def __init__(self, session: Session, job: Job) -> None:
        self.session = session
        self.job = job
        self.seq = (
            session.query(func.count(JobLog.id)).filter(JobLog.job_id == job.id).scalar() or 0
        )

    def __call__(self, message: str, level: str = "info") -> None:
        self.seq += 1
        self.session.add(
            JobLog(
                job_id=self.job.id,
                seq=self.seq,
                level=level,
                message=str(message)[:2000],
            )
        )
        self.job.updated_at = utcnow()
        self.session.add(self.job)
        self.session.commit()


def enqueue(job_id: str) -> None:
    _ensure_worker()
    _QUEUE.put(job_id)


def cancel_job(job_id: str) -> bool:
    """取消任务。"""
    session = SessionLocal()
    try:
        job = session.get(Job, job_id)
        if job is None:
            return False
        if job.status in ("done", "failed", "cancelled"):
            return False
        
        with _CANCELLED_LOCK:
            _CANCELLED.add(job_id)
        
        if job.status == "queued":
            job.status = "cancelled"
            job.error = "用户取消"
            session.add(job)
            session.commit()
            _Reporter(session, job)("任务已取消", level="warn")
            return True
        
        _Reporter(session, job)("收到取消请求...", level="warn")
        return True
    finally:
        session.close()


def is_cancelled(job_id: str) -> bool:
    with _CANCELLED_LOCK:
        return job_id in _CANCELLED


def clear_cancelled(job_id: str) -> None:
    with _CANCELLED_LOCK:
        _CANCELLED.discard(job_id)


def _ensure_worker() -> None:
    global _WORKER
    with _LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            return
        _WORKER = threading.Thread(target=_loop, name="selective-job-worker", daemon=True)
        _WORKER.start()


def _loop() -> None:
    while True:
        job_id = _QUEUE.get()
        try:
            _run_job(job_id)
        except Exception:
            logger.exception("selective job crashed: %s", job_id)
        finally:
            _QUEUE.task_done()


def _run_job(job_id: str) -> None:
    session = SessionLocal()
    try:
        if is_cancelled(job_id):
            clear_cancelled(job_id)
            job = session.get(Job, job_id)
            if job and job.status not in ("done", "failed", "cancelled"):
                job.status = "cancelled"
                job.error = "用户取消"
                session.add(job)
                session.commit()
            return

        job = session.get(Job, job_id)
        if job is None:
            return
        if job.status in ("done", "failed", "cancelled"):
            return

        meta = read_meta(job_id)
        task_type = meta.get("type")
        
        if task_type == "extract":
            _run_extract_job(session, job, meta)  # V2: 纯文字提取
        elif task_type == "locate":
            _run_locate_job(session, job, meta)   # V1: bbox 定位（兼容）
        elif task_type == "import":
            _run_import_job(session, job, meta)
        else:
            raise RuntimeError(f"未知任务类型: {task_type}")
            
    except _CancelledException:
        logger.info("selective job cancelled: %s", job_id)
        try:
            session.rollback()
        except Exception:
            pass
        job = session.get(Job, job_id)
        if job is not None:
            job.status = "cancelled"
            job.error = "用户取消"
            session.add(job)
            session.commit()
            _Reporter(session, job)("任务已取消", level="warn")
    except Exception as exc:
        logger.exception("selective job failed: %s", job_id)
        try:
            session.rollback()
        except Exception:
            pass
        job = session.get(Job, job_id)
        if job is not None:
            job.status = "failed"
            job.error = f"{type(exc).__name__}: {exc}"
            session.add(job)
            session.commit()
            _Reporter(session, job)(f"任务失败: {job.error}", level="error")
    finally:
        clear_cancelled(job_id)
        session.close()


def _run_extract_job(session: Session, job: Job, meta: dict[str, Any]) -> None:
    """执行题目文字提取任务（V2）。"""
    reporter = _Reporter(session, job)
    storage = Storage()
    
    job.status = "running"
    job.stage = "extract"
    job.progress = 0.1
    session.add(job)
    session.commit()
    
    file_name = meta.get("file_name", "unknown.pdf")
    subject = meta.get("subject", "math")
    stored = meta.get("stored", "source.pdf")
    
    reporter(f"开始提取题目: {file_name}")
    
    # 读取文件
    file_path = payload_dir(job.id) / stored
    if not file_path.exists():
        raise RuntimeError("文件不存在")
    
    # 检查取消
    if is_cancelled(job.id):
        raise _CancelledException()
    
    # 渲染 PDF 为图片
    reporter("渲染 PDF 页面...")
    suffix = Path(file_name).suffix.lower()
    if suffix == ".pdf":
        page_images = render_pdf_pages(file_path)
    else:
        page_images = [file_path.read_bytes()]
    
    job.progress = 0.2
    session.add(job)
    session.commit()
    reporter(f"共 {len(page_images)} 页")
    
    # 检查取消
    if is_cancelled(job.id):
        raise _CancelledException()
    
    # 提取题目文字
    def progress_callback(msg: str):
        reporter(msg)
        # 更新进度
        if is_cancelled(job.id):
            raise _CancelledException()
    
    result = extract_problems_from_pages(
        session,
        page_images,
        source_name=file_name,
        subject=subject,
        storage=storage,
        progress=progress_callback,
        save_to_db=True,  # 保存整卷到数据库
    )
    
    # 保存结果
    meta["extract_result"] = result.as_dict()
    meta["page_images"] = result.page_images
    meta["document_id"] = result.document_id  # 保存文档 ID
    _write_meta(job.id, meta)
    
    job.status = "done"
    job.stage = "extract"
    job.progress = 1.0
    job.document_id = result.document_id  # 关联到文档
    job.detail_json = json.dumps({
        "type": "extract",
        "source_name": file_name,
        "page_count": result.page_count,
        "problem_count": len(result.problems),
        "page_images": result.page_images,
        "problems": [p.as_dict() for p in result.problems],
        "errors": result.errors,
        "document_id": result.document_id,
    }, ensure_ascii=False)
    session.add(job)
    session.commit()
    
    reporter(f"提取完成: {len(result.problems)} 道题目，文档: {result.document_id}")


def _run_locate_job(session: Session, job: Job, meta: dict[str, Any]) -> None:
    """执行题目定位任务（V1 兼容）。"""
    reporter = _Reporter(session, job)
    storage = Storage()
    
    job.status = "running"
    job.stage = "locate"
    job.progress = 0.1
    session.add(job)
    session.commit()
    
    file_name = meta.get("file_name", "unknown.pdf")
    subject = meta.get("subject", "math")
    stored = meta.get("stored", "source.pdf")
    
    reporter(f"开始定位题目: {file_name}")
    
    # 读取文件
    file_path = payload_dir(job.id) / stored
    if not file_path.exists():
        raise RuntimeError("文件不存在")
    
    file_data = file_path.read_bytes()
    
    # 检查取消
    if is_cancelled(job.id):
        raise _CancelledException()
    
    # 渲染 PDF 为图片
    reporter("渲染 PDF 页面...")
    suffix = Path(file_name).suffix.lower()
    if suffix == ".pdf":
        page_images = render_pdf_pages(file_path)
    else:
        page_images = [file_data]
    
    job.progress = 0.2
    session.add(job)
    session.commit()
    reporter(f"共 {len(page_images)} 页")
    
    # 检查取消
    if is_cancelled(job.id):
        raise _CancelledException()
    
    # 定位题目
    def progress_callback(msg: str):
        reporter(msg)
        if is_cancelled(job.id):
            raise _CancelledException()
    
    result = locate_problems_in_pages(
        session,
        page_images,
        source_name=file_name,
        subject=subject,
        storage=storage,
        progress=progress_callback,
    )
    
    # 保存结果
    meta["locate_result"] = result.as_dict()
    meta["page_images"] = result.page_images
    _write_meta(job.id, meta)
    
    job.status = "done"
    job.stage = "locate"
    job.progress = 1.0
    job.detail_json = json.dumps({
        "type": "locate",
        "source_name": file_name,
        "page_count": result.page_count,
        "problem_count": len(result.problems),
        "page_images": result.page_images,
        "problems": [p.as_dict() for p in result.problems],
        "errors": result.errors,
    }, ensure_ascii=False)
    session.add(job)
    session.commit()
    
    reporter(f"定位完成: {len(result.problems)} 道题目")


def _run_import_job(session: Session, job: Job, meta: dict[str, Any]) -> None:
    """执行导入任务。
    
    V2 流程：如果 meta 中有 document_id（来自 extract 阶段），
    则使用轻量级的 mark_wrong_and_analyze，不再重复提取。
    """
    from .selective import mark_wrong_and_analyze, MarkWrongSummary
    
    reporter = _Reporter(session, job)
    storage = Storage()
    
    job.status = "running"
    job.stage = "import"
    job.progress = 0.1
    session.add(job)
    session.commit()
    
    selected_numbers = meta.get("selected_numbers", [])
    source_name = meta.get("source_name", "unknown.pdf")
    subject = meta.get("subject", "math")
    with_analysis = meta.get("with_analysis", True)
    document_id = meta.get("document_id", "")  # V2: 来自 extract 阶段
    problems_data = meta.get("problems", [])  # V2: 来自 extract 阶段
    
    reporter(f"开始导入 {len(selected_numbers)} 道题目")
    
    # 检查取消
    if is_cancelled(job.id):
        raise _CancelledException()
    
    def progress_callback(msg: str):
        reporter(msg)
        if is_cancelled(job.id):
            raise _CancelledException()
    
    # V2 流程：使用轻量级标记
    if document_id and problems_data:
        reporter(f"使用 V2 流程（document: {document_id}）")
        
        summary = mark_wrong_and_analyze(
            session,
            document_id,
            selected_numbers,
            problems_data,
            with_analysis=with_analysis,
            subject=subject,
            storage=storage,
            progress=progress_callback,
        )
        
        job.status = "done"
        job.stage = "import"
        job.progress = 1.0
        job.document_id = document_id
        job.detail_json = json.dumps({
            "type": "import",
            "document_id": summary.document_id,
            "source_name": summary.source_name,
            "imported_count": summary.marked_count,  # 映射字段名
            "analysis_count": summary.analysis_count,
            "tags_matched": summary.tags_matched,
            "errors": summary.errors,
        }, ensure_ascii=False)
        session.add(job)
        session.commit()
        
        reporter(f"标记完成: {summary.marked_count} 道错题, 分析 {summary.analysis_count} 道")
        return
    
    # V1 流程：完整导入（兼容旧版）
    reporter("使用 V1 流程（完整导入）")
    page_images_paths = meta.get("page_images", [])
    
    # 读取页面图片
    page_images: list[bytes] = []
    for img_path in page_images_paths:
        abs_path = storage.abs(img_path)
        if Path(abs_path).exists():
            page_images.append(Path(abs_path).read_bytes())
    
    if not page_images:
        raise RuntimeError("页面图片不存在")
    
    options = SelectiveImportOptions(
        subject=subject,
        with_analysis=with_analysis,
    )
    
    summary = import_selected_problems(
        session,
        page_images,
        selected_numbers,
        source_name=source_name,
        options=options,
        storage=storage,
        progress=progress_callback,
    )
    
    job.status = "done"
    job.stage = "import"
    job.progress = 1.0
    job.document_id = summary.document_id
    job.detail_json = json.dumps({
        "type": "import",
        "document_id": summary.document_id,
        "source_name": summary.source_name,
        "imported_count": summary.imported_count,
        "analysis_count": summary.analysis_count,
        "tags_matched": summary.tags_matched,
        "errors": summary.errors,
    }, ensure_ascii=False)
    session.add(job)
    session.commit()
    
    reporter(f"导入完成: {summary.imported_count} 道题目, {summary.analysis_count} 道已分析")
