"""错题并行分析队列。

母任务创建后，为每道错题创建子任务并入队。
Worker 池并行处理子任务，完成后更新母任务进度。
"""

from __future__ import annotations

import json
import logging
import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import Job, Problem, Solution, ProblemTag, utcnow
from ..storage import Storage
from .prompts import get_profile
from .vlm import ExamVLM

logger = logging.getLogger(__name__)

# 配置
MAX_WORKERS = 4  # 并行度
_QUEUE: "queue.Queue[str]" = queue.Queue()
_EXECUTOR: ThreadPoolExecutor | None = None
_LOCK = threading.Lock()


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
    
    # 2. 为每道题创建子任务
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
    
    session.commit()
    
    # 3. 子任务入队
    for child in session.query(Job).filter(Job.parent_job_id == parent_job.id).all():
        enqueue_analysis(child.id)
    
    return parent_job.id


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
        vlm = ExamVLM(session, usage_session=session, document_id=problem.document_id)
        
        try:
            # 使用 complete_json_with_usage 获取 token
            result = vlm.complete_json_with_usage(
                profile["analysis_system"],
                profile["analysis_user"].substitute(stem=problem.stem_latex),
                scene="exam_analysis",
                images=[],
            )
            payload = result.payload
            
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


def _save_analysis(session: Session, problem: Problem, payload: dict) -> None:
    """保存分析结果到数据库"""
    # 存储标准答案
    answer = str(payload.get("answer") or "").strip()
    if answer:
        session.add(Solution(
            problem_id=problem.id,
            kind="reference",
            latex=answer,
            ink_role="print",
            confidence=0.95,
        ))
    
    # 存储完整分析
    session.add(Solution(
        problem_id=problem.id,
        kind="analysis",
        latex=json.dumps(payload, ensure_ascii=False),
        ink_role="print",
        confidence=0.90,
    ))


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
