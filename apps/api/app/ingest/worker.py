"""Worker 主循环：串行执行队列任务，调度各阶段。

阶段顺序：
1. render   PDF → PNG
2. detect   科目识别（可选，当 subject 未指定时）
3. clean    去手写
4. extract  VLM 提取
5. draft    创建 Document/Problem
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Callable

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import Document, Job, JobLog, utcnow
from .payload import cleanup_payload, payload_dir, read_meta, read_payload, update_meta
from .queue import _get_queue, clear_cancelled, is_cancelled
from .stages import STAGE_ORDER, run_stages

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)


class CancelledException(Exception):
    """任务被取消的异常。"""
    pass


class _Reporter:
    """把进度文字写成 job_log，并保持 job.updated_at 刷新。"""

    def __init__(self, session: Session, job: Job) -> None:
        self.session = session
        self.job = job
        self.seq = (
            session.query(func.count(JobLog.id))
            .filter(JobLog.job_id == job.id)
            .scalar() or 0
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


def _loop() -> None:
    """Worker 主循环：从队列取任务并执行。"""
    q = _get_queue()
    while True:
        job_id = q.get()
        try:
            _run_job(job_id)
        except Exception:  # noqa: BLE001 - 单任务异常不能拖垮队列
            logger.exception("ingest job crashed: %s", job_id)
        finally:
            q.task_done()


def _persist_extract_result(session: Session, job_id: str, meta: dict) -> None:
    """把 extract + draft 阶段的结果组装成 extract_result，写回 meta.json。

    preview / confirm 两个 API 都读 meta["extract_result"]；
    V2 ingest 链路之前没人写这个 key，导致校对台永远显示 0 道题。
    """
    from .payload import update_meta
    from ..models import Page

    extracted_pages = meta.get("extracted_pages") or []
    document_id = meta.get("document_id") or ""

    # 1. 页面图片路径（从 DB 查，draft 阶段已写入）
    page_images: list[str] = []
    if document_id:
        pages = (
            session.query(Page)
            .filter(Page.document_id == document_id)
            .order_by(Page.idx)
            .all()
        )
        page_images = [p.image_path for p in pages if p.image_path]

    # 2. 题目列表（从 extracted_pages 挖，跨页续接已在 extract 阶段合并去重）
    seen: set[tuple[str, str, str]] = set()
    problems_flat: list[dict] = []
    for page_data in extracted_pages:
        page_no = int(page_data.get("page_index") or page_data.get("global_index") or 1)
        for prob in page_data.get("problems", []):
            number = str(prob.get("number") or "")
            section = str(prob.get("section") or "")
            letter = str(prob.get("letter") or "")
            key = (section, letter, number)
            if not number or key in seen:
                continue
            seen.add(key)
            problems_flat.append({
                "page": page_no,
                "number": number,
                "section": section,
                "stem": str(prob.get("stem") or ""),
                "letter": prob.get("letter"),
                "title": prob.get("title"),
                "sub_questions": prob.get("sub_questions") or [],
                "has_figure": bool(prob.get("has_figure")),
                "figure_desc": prob.get("figure_desc"),
            })

    # 3. 汇总 warnings / errors
    errors: list[str] = []
    for page_data in extracted_pages:
        if page_data.get("error"):
            errors.append(f"第{page_data.get('page_index')}页：{page_data['error']}")

    update_meta(job_id, {
        "extract_result": {
            "document_id": document_id,
            "problems": problems_flat,
            "page_images": page_images,
            "errors": errors,
        },
    })


def _run_job(job_id: str) -> None:
    """执行单个任务。"""
    session = SessionLocal()
    try:
        # 检查是否已被取消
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
            logger.warning("job not found: %s", job_id)
            return
        if job.status in ("done", "failed", "cancelled"):
            return

        # 加载 payload
        meta, files = read_payload(job_id)
        if not files:
            raise RuntimeError("任务载荷缺失，无法继续处理")

        # 创建取消检查函数
        def check_cancelled() -> None:
            if is_cancelled(job_id):
                raise CancelledException("用户取消")

        # 创建进度报告器
        reporter = _Reporter(session, job)

        # 更新任务状态
        job.status = "running"
        job.progress = 0.01
        job.error = None
        session.add(job)
        session.commit()

        file_names = "、".join(f["name"] for f in files)
        reporter(f"开始处理：共 {len(files)} 个文件（{file_names}）")

        # 运行各阶段
        result = run_stages(
            session=session,
            job=job,
            meta=meta,
            files=files,
            reporter=reporter,
            check_cancelled=check_cancelled,
        )

        # 组装 extract_result 写入 meta —— preview 接口靠它返回题目和页面
        _persist_extract_result(session, job_id, meta)

        # 如果最终一道题都没抽出来，标为失败，不要进入 review 空壳界面
        # stats 嵌在各阶段里：extract.stats.problems_found + draft.stats.problems_created
        stage_results = result.get("stages") or {}
        extract_stats = (stage_results.get("extract") or {}).get("stats") or {}
        draft_stats = (stage_results.get("draft") or {}).get("stats") or {}
        problems_found = int(extract_stats.get("problems_found") or 0)
        problems_created = int(draft_stats.get("problems_created") or 0)

        if problems_created == 0 and problems_found == 0:
            job.status = "failed"
            job.progress = 1.0
            job.detail_json = json.dumps(result, ensure_ascii=False)
            job.error = (
                "AI 未从该试卷识别出任何题目。"
                "可能原因：PDF 模糊、页面旋转、缺少清晰题号；"
                "请尝试重新拍摄/扫描，或联系管理员查看日志。"
            )
            session.add(job)
            session.commit()
            reporter(job.error, level="error")
            # 清理 draft 阶段创建的空 Document/Problem（如果有）
            try:
                document_id = meta.get("document_id")
                if document_id:
                    doc = session.get(Document, document_id)
                    if doc:
                        session.delete(doc)
                        session.commit()
            except Exception:  # noqa: BLE001 - 清理失败不影响主流程
                session.rollback()
            cleanup_payload(job_id)
            return

        # 正常情况：等待用户进入校对台确认入库
        job.status = "review"
        job.progress = 1.0
        job.detail_json = json.dumps(result, ensure_ascii=False)
        job.error = None
        session.add(job)
        session.commit()
        reporter("提取完成，等待确认入库")
        # 注意：不清理 payload，因为 preview 和 confirm 还需要使用

    except CancelledException:
        logger.info("ingest job cancelled: %s", job_id)
        try:
            session.rollback()
        except Exception:  # noqa: BLE001
            pass
        job = session.get(Job, job_id)
        if job is not None:
            job.status = "cancelled"
            job.error = "用户取消"
            job.detail_json = json.dumps({"phase": "cancelled"}, ensure_ascii=False)
            session.add(job)
            session.commit()
            _Reporter(session, job)("任务已取消", level="warn")
        cleanup_payload(job_id)

    except Exception as exc:  # noqa: BLE001 - 失败也要回写任务状态与日志
        logger.exception("ingest job failed: %s", job_id)
        try:
            session.rollback()
        except Exception:  # noqa: BLE001
            pass
        job = session.get(Job, job_id)
        if job is not None:
            job.status = "failed"
            job.error = f"{type(exc).__name__}: {exc}"
            job.detail_json = json.dumps({"phase": "failed"}, ensure_ascii=False)
            session.add(job)
            session.commit()
            _Reporter(session, job)(f"任务失败：{job.error}", level="error")

    finally:
        clear_cancelled(job_id)
        session.close()


def resume_pending() -> None:
    """服务启动时恢复排队任务；running 任务标记失败，避免重复入库。"""
    from .queue import enqueue

    session = SessionLocal()
    try:
        jobs = (
            session.query(Job)
            .filter(Job.job_kind == "ingest", Job.status.in_(("queued", "running")))
            .all()
        )
        for job in jobs:
            if job.status == "running":
                job.status = "failed"
                job.error = "服务重启，任务中断，请重新上传"
                session.add(job)
                session.commit()
                _Reporter(session, job)("服务重启，任务中断，请重新上传", level="error")
            elif not (payload_dir(job.id) / "meta.json").exists():
                job.status = "failed"
                job.error = "任务载荷缺失，无法恢复，请重新上传"
                session.add(job)
                session.commit()
                _Reporter(session, job)(job.error, level="error")
            else:
                session.add(job)
                session.commit()
                enqueue(job.id)
    finally:
        session.close()
