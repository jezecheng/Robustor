"""错题并行分析队列。

母任务创建后，为每道错题创建子任务并入队。
Worker 池并行处理子任务，完成后更新母任务进度。
"""

from __future__ import annotations

import json
import logging
import math
import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import Job, Problem, ProblemImage, Solution, ProblemTag, utcnow
from ..storage import Storage
from .prompts import get_profile
from .vlm import ExamVLM, image_bytes

logger = logging.getLogger(__name__)

# 配置
MAX_WORKERS = 4  # 并行度
_QUEUE: "queue.Queue[str]" = queue.Queue()
_EXECUTOR: ThreadPoolExecutor | None = None
_LOCK = threading.Lock()
_RESUME_DONE = False  # 防止多次恢复


def enqueue_analysis(job_id: str) -> None:
    """将分析任务入队"""
    _ensure_workers()
    _QUEUE.put(job_id)


def create_analysis_jobs(
    session: Session,
    document_id: str,
    problem_ids: list[str],
    source_name: str,
) -> str:
    """创建母任务和子任务，返回母任务 ID"""
    # 1. 创建母任务
    parent_job = Job(
        document_id=document_id,
        job_kind="analyze",
        stage="analyze",
        status="running",
        progress=0.0,
        detail_json=json.dumps({
            "type": "analyze",
            "source_name": source_name,
            "total_count": len(problem_ids),
            "done_count": 0,
            "token_input": 0,
            "token_output": 0,
        }, ensure_ascii=False),
    )
    session.add(parent_job)
    session.flush()
    
    now = utcnow()
    
    # 2. 为每道题创建子任务，并标记 Problem.analysis_queued_at
    for problem_id in problem_ids:
        child_job = Job(
            document_id=document_id,
            parent_job_id=parent_job.id,
            job_kind="analyze_problem",
            stage="analyze",
            status="queued",
            progress=0.0,
            detail_json=json.dumps({
                "type": "analyze_problem",
                "problem_id": problem_id,
            }, ensure_ascii=False),
        )
        session.add(child_job)
        
        # 更新 Problem.analysis_queued_at 用于去重和恢复
        problem = session.get(Problem, problem_id)
        if problem:
            problem.analysis_queued_at = now
    
    session.commit()
    
    # 3. 子任务入队
    for child in session.query(Job).filter(Job.parent_job_id == parent_job.id).all():
        enqueue_analysis(child.id)
    
    return parent_job.id


def active_analysis_problem_ids(session: Session, document_id: str | None = None) -> set[str]:
    """返回当前排队或运行中的分析子任务对应的题目 ID，用于避免重复入队。"""
    query = session.query(Job).filter(
        Job.job_kind == "analyze_problem",
        Job.status.in_(["queued", "running"]),
    )
    if document_id:
        query = query.filter(Job.document_id == document_id)

    problem_ids: set[str] = set()
    for job in query.all():
        try:
            detail = json.loads(job.detail_json or "{}")
        except ValueError:
            continue
        problem_id = detail.get("problem_id")
        if problem_id:
            problem_ids.add(problem_id)
    return problem_ids


def _ensure_workers() -> None:
    """确保 worker 池运行"""
    global _EXECUTOR
    with _LOCK:
        if _EXECUTOR is None:
            _EXECUTOR = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="analyze-")
            # 启动消费线程
            for _ in range(MAX_WORKERS):
                _EXECUTOR.submit(_worker_loop)


def _worker_loop() -> None:
    """Worker 循环"""
    while True:
        try:
            job_id = _QUEUE.get(timeout=60)
        except queue.Empty:
            continue
        try:
            _run_analyze_problem(job_id)
        except Exception:
            logger.exception("analyze job failed: %s", job_id)
        finally:
            _QUEUE.task_done()


def _load_problem_images(session: Session, problem: Problem) -> list[tuple[str, bytes]]:
    """读取题目配图。与学科无关：任何学科的分析都按同样方式附带图片。"""
    storage = Storage()
    rows = (
        session.query(ProblemImage)
        .filter(ProblemImage.problem_id == problem.id)
        .order_by(ProblemImage.id.asc())
        .all()
    )
    images: list[tuple[str, bytes]] = []
    for row in rows:
        try:
            images.append(image_bytes(storage.abs(row.image_path)))
        except OSError:
            logger.warning("配图不存在，已跳过：%s", row.image_path)
    return images


def _build_analysis_prompt(profile: dict[str, Any], problem: Problem, image_count: int) -> str:
    """生成分析用 user prompt：题干 + 配图说明（所有学科统一走这里）。"""
    prompt = profile["analysis_user"].substitute(stem=problem.stem_latex)
    if image_count > 0:
        prompt += (
            f"\n\n随附图片共 {image_count} 张，均为本题的配图（图形、图像、表格等）。"
            "请先结合图片理解题意，再求解并分析。"
        )
    return prompt


def _run_analyze_problem(job_id: str) -> None:
    """执行单题分析"""
    session = SessionLocal()
    try:
        job = session.get(Job, job_id)
        if not job or job.status != "queued":
            return
        
        detail = json.loads(job.detail_json or "{}")
        problem_id = detail.get("problem_id")
        if not problem_id:
            return
        
        problem = session.get(Problem, problem_id)
        if not problem:
            job.status = "failed"
            job.error = "题目不存在"
            session.commit()
            return
        
        # 更新状态
        job.status = "running"
        problem.analysis_status = "analyzing"
        session.commit()
        
        # 调用 AI 分析
        profile = get_profile(problem.subject)
        vlm = ExamVLM(
            session,
            usage_session=session,
            job_id=job.id,
            document_id=problem.document_id,
        )
        
        try:
            # 读取本题配图，与题干一起发给 AI
            images = _load_problem_images(session, problem)

            # 使用 complete_json_with_usage 获取 token
            result = vlm.complete_json_with_usage(
                profile["analysis_system"],
                _build_analysis_prompt(profile, problem, len(images)),
                scene="exam_analysis",
                images=images,
            )
            payload = result.payload

            # 任务排队后用户又人工校正过，则不覆盖人工结果
            if (
                problem.analysis_source == "manual"
                and problem.analyzed_at
                and problem.analyzed_at > job.created_at
            ):
                problem.analysis_status = "done"
                detail["skipped_manual"] = True
                job.detail_json = json.dumps(detail, ensure_ascii=False)
                job.status = "done"
                job.progress = 1.0
                session.commit()
                if job.parent_job_id:
                    _update_parent_job(session, job.parent_job_id)
                return

            # 保存分析结果
            _save_analysis(session, problem, payload)
            
            problem.analysis_status = "done"
            problem.analyzed_at = utcnow()
            job.status = "done"
            job.progress = 1.0
            job.token_input = result.token_input
            job.token_output = result.token_output
            
        except Exception as e:
            problem.analysis_status = "failed"
            job.status = "failed"
            job.error = str(e)
        
        session.commit()
        
        # 更新母任务
        if job.parent_job_id:
            _update_parent_job(session, job.parent_job_id)
        
    finally:
        session.close()


def _coerce_confidence(value: Any) -> float:
    """把 AI 自评信心指数收敛到 0.01–1.0，非法值回退 0.90。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.90
    if not math.isfinite(number):
        return 0.90
    return min(1.0, max(0.01, number))


def _save_analysis(session: Session, problem: Problem, payload: dict) -> None:
    """保存分析结果：覆盖旧的 analysis / reference，并标记来源为 AI。"""
    confidence = _coerce_confidence(payload.get("confidence"))

    session.query(Solution).filter(
        Solution.problem_id == problem.id,
        Solution.kind.in_(["analysis", "reference"]),
    ).delete(synchronize_session=False)

    # 存储标准答案
    answer = str(payload.get("answer") or "").strip()
    if answer:
        session.add(Solution(
            problem_id=problem.id,
            kind="reference",
            latex=answer,
            ink_role="print",
            confidence=confidence,
        ))
    
    # 存储完整分析
    session.add(Solution(
        problem_id=problem.id,
        kind="analysis",
        latex=json.dumps(payload, ensure_ascii=False),
        ink_role="print",
        confidence=confidence,
    ))

    problem.analysis_source = "ai"


def _update_parent_job(session: Session, parent_job_id: str) -> None:
    """更新母任务进度和 token 统计"""
    parent = session.get(Job, parent_job_id)
    if not parent:
        return
    
    children = session.query(Job).filter(Job.parent_job_id == parent_job_id).all()
    
    total = len(children)
    done = sum(1 for c in children if c.status == "done")
    failed = sum(1 for c in children if c.status == "failed")
    token_in = sum(c.token_input for c in children)
    token_out = sum(c.token_output for c in children)
    
    parent.progress = (done + failed) / total if total > 0 else 0
    parent.token_input = token_in
    parent.token_output = token_out
    
    detail = json.loads(parent.detail_json or "{}")
    detail["done_count"] = done
    detail["failed_count"] = failed
    detail["token_input"] = token_in
    detail["token_output"] = token_out
    parent.detail_json = json.dumps(detail, ensure_ascii=False)
    
    if done + failed >= total:
        parent.status = "done" if failed == 0 else "failed"
    
    session.commit()


def resume_pending_analysis() -> None:
    """服务启动时恢复未完成的分析任务。
    
    - running 状态的子任务：重置为 queued 并重新入队（AI 调用可安全重试）
    - queued 状态的子任务：直接重新入队
    - 对应 Problem 的 analysis_status 重置为 pending
    """
    global _RESUME_DONE
    with _LOCK:
        if _RESUME_DONE:
            return
        _RESUME_DONE = True
    
    session = SessionLocal()
    try:
        # 查找所有未完成的分析子任务
        jobs = (
            session.query(Job)
            .filter(
                Job.job_kind == "analyze_problem",
                Job.status.in_(("queued", "running")),
            )
            .all()
        )
        
        if not jobs:
            logger.info("分析队列恢复：无待恢复任务")
            return
        
        resumed_count = 0
        reset_count = 0
        
        for job in jobs:
            # 解析 problem_id
            try:
                detail = json.loads(job.detail_json or "{}")
            except ValueError:
                continue
            problem_id = detail.get("problem_id")
            
            # 如果是 running 状态，说明服务重启时正在处理，需要重置
            if job.status == "running":
                job.status = "queued"
                reset_count += 1
                logger.info("分析任务重置：job_id=%s, problem_id=%s", job.id, problem_id)
            
            # 重置对应 Problem 的 analysis_status
            if problem_id:
                problem = session.get(Problem, problem_id)
                if problem and problem.analysis_status == "analyzing":
                    problem.analysis_status = "pending"
            
            session.commit()
            
            # 重新入队
            enqueue_analysis(job.id)
            resumed_count += 1
        
        logger.info(
            "分析队列恢复完成：共 %d 个任务入队，其中 %d 个从 running 重置",
            resumed_count,
            reset_count,
        )
    finally:
        session.close()
