"""试卷导入后台队列：上传即入队，独立线程串行消费，进度与日志全部落库。

- 上传的原始文件落到 `data/media/exam_jobs/<job_id>/`，服务重启后排队任务仍可继续；
- 任务开始时由 AI 逐文件识别「试卷 / 答题卡」，再按角色渲染页图；
- 处理过程中的每条进度写入 `job_log`，前端轮询增量展示；
- 任务状态、进度写在 `job` 表，与页面是否打开无关。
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
from .classify import classify_file, render_file_pages
from .importer import ImportOptions, analyze_answer_sheet, import_exam_pages
from .prompts import get_profile
from .vlm import ExamVLM

logger = logging.getLogger(__name__)

JOBS_DIR = MEDIA_DIR / "exam_jobs"
_QUEUE: "queue.Queue[str]" = queue.Queue()
_WORKER: threading.Thread | None = None
_LOCK = threading.Lock()

# 任务取消标志：被标记的 job_id 在处理时会检查并中止
_CANCELLED: set[str] = set()
_CANCELLED_LOCK = threading.Lock()


class _CancelledException(Exception):
    """任务被取消的异常。"""
    pass

# 试卷保留印刷清晰度即可；答题卡需要更高倍率以保留手写细节。
PAPER_SCALE = 2.2
ANSWER_SCALE = 3.4


def payload_dir(job_id: str) -> Path:
    return JOBS_DIR / job_id


def save_payload(
    job_id: str,
    *,
    files: list[tuple[str, bytes]],
    source_name: str,
    subject: str,
    skip_solutions: bool,
) -> None:
    """把原始上传文件持久化，供 worker 在任意时刻（含重启后）读取并识别角色。"""
    target = payload_dir(job_id)
    target.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    for index, (name, data) in enumerate(files, start=1):
        stored = f"file-{index:03d}{Path(name).suffix.lower()}"
        (target / stored).write_bytes(data)
        entries.append({"name": name, "stored": stored, "kind": None, "pages": 0})
    meta = {
        "source_name": source_name,
        "subject": subject,
        "skip_solutions": skip_solutions,
        "files": entries,
        "paper_pages": 0,
        "answer_pages": 0,
        "created_at": utcnow().isoformat(),
    }
    _write_meta(job_id, meta)


def _write_meta(job_id: str, meta: dict[str, Any]) -> None:
    target = payload_dir(job_id)
    target.mkdir(parents=True, exist_ok=True)
    (target / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def read_meta(job_id: str) -> dict[str, Any]:
    path = payload_dir(job_id) / "meta.json"
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _load_payload(job_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    folder = payload_dir(job_id)
    meta = read_meta(job_id)
    files: list[dict[str, Any]] = []
    for entry in meta.get("files") or []:
        if not isinstance(entry, dict):
            continue
        stored = str(entry.get("stored") or "")
        path = folder / stored
        if not stored or not path.exists():
            continue
        files.append({"name": str(entry.get("name") or stored), "data": path.read_bytes()})
    return meta, files


def _cleanup_payload(job_id: str) -> None:
    """完成后删除原始文件，保留 meta.json 以便任务列表仍能显示来源与角色。"""
    for path in payload_dir(job_id).glob("file-*"):
        path.unlink(missing_ok=True)


class _Reporter:
    """把 importer 的进度文字写成 job_log，并保持 job.updated_at 刷新。"""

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
    """取消任务。如果任务在队列中等待，直接标记为 cancelled；如果正在运行，设置取消标志。
    
    返回 True 表示成功发起取消（不保证立即生效），False 表示任务不存在或已完成。
    """
    session = SessionLocal()
    try:
        job = session.get(Job, job_id)
        if job is None:
            return False
        
        if job.status in ("done", "failed", "cancelled"):
            return False
        
        # 设置取消标志
        with _CANCELLED_LOCK:
            _CANCELLED.add(job_id)
        
        # 如果任务还在排队，直接标记为 cancelled
        if job.status == "queued":
            job.status = "cancelled"
            job.error = "用户取消"
            session.add(job)
            session.commit()
            _Reporter(session, job)("任务已取消", level="warn")
            _cleanup_payload(job_id)
            return True
        
        # 如果正在运行，标记取消请求（worker 会检查并中止）
        # 这里只更新日志，状态由 worker 在检查点更新
        _Reporter(session, job)("收到取消请求，正在中止...", level="warn")
        return True
    finally:
        session.close()


def is_cancelled(job_id: str) -> bool:
    """检查任务是否被取消（供 worker 在处理过程中检查）。"""
    with _CANCELLED_LOCK:
        return job_id in _CANCELLED


def clear_cancelled(job_id: str) -> None:
    """清除取消标志。"""
    with _CANCELLED_LOCK:
        _CANCELLED.discard(job_id)


def get_queue_status() -> dict:
    """获取队列状态。"""
    return {
        "queue_size": _QUEUE.qsize(),
        "worker_alive": _WORKER is not None and _WORKER.is_alive(),
        "cancelled_count": len(_CANCELLED),
    }


def _ensure_worker() -> None:
    global _WORKER
    with _LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            return
        _WORKER = threading.Thread(target=_loop, name="exam-job-worker", daemon=True)
        _WORKER.start()


def _loop() -> None:
    while True:
        job_id = _QUEUE.get()
        try:
            _run_job(job_id)
        except Exception:  # noqa: BLE001 - 单任务异常不能拖垮队列
            logger.exception("exam job crashed: %s", job_id)
        finally:
            _QUEUE.task_done()


def _run_job(job_id: str) -> None:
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
        document = session.get(Document, job.document_id) if job is not None else None
        if job is None or document is None:
            return
        if job.status in ("done", "failed", "cancelled"):
            return

        meta, files = _load_payload(job_id)
        if not files:
            raise RuntimeError("任务载荷缺失，无法继续处理")

        # 定义取消检查点函数
        def check_cancelled():
            if is_cancelled(job_id):
                raise _CancelledException("用户取消")

        options = ImportOptions(
            subject=str(meta.get("subject") or document.subject),
            skip_solutions=bool(meta.get("skip_solutions")),
        )
        reporter = _Reporter(session, job)
        job.status = "running"
        job.progress = 0.02
        job.detail_json = json.dumps(
            {"phase": "classify", "files": len(files)}, ensure_ascii=False
        )
        job.error = None
        session.add(job)
        session.commit()
        names = "、".join(str(item["name"]) for item in files)
        reporter(f"开始处理：共 {len(files)} 个文件（{names}），正在识别试卷与答题卡")

        # 取消检查点 1：文件识别前
        check_cancelled()

        # 角色识别：逐文件看首页扫描图，失败时按文件名兜底。
        vlm = ExamVLM(session, usage_session=session, job_id=job.id, document_id=document.id)
        profile = get_profile(options.subject)
        roles: list[dict[str, Any]] = []
        for index, item in enumerate(files, start=1):
            check_cancelled()  # 取消检查点 2：每个文件识别前
            reporter(f"识别第 {index}/{len(files)} 个文件：{item['name']}")
            verdict = classify_file(vlm, profile, item["name"], item["data"])
            roles.append({**item, **verdict})
            label = "试卷" if verdict["kind"] == "paper" else "答题卡"
            detail = f"置信度 {verdict['confidence']:.0%}"
            if verdict.get("source") == "name":
                detail += "，按文件名判断"
            if verdict.get("reason"):
                detail += f"，{verdict['reason']}"
            reporter(f"识别结果：{item['name']} → {label}（{detail}）")

        paper_roles = [item for item in roles if item["kind"] == "paper"]
        meta["files"] = [
            {
                "name": item["name"],
                "kind": item["kind"],
                "confidence": item["confidence"],
                "pages": 0,
            }
            for item in roles
        ]
        if not paper_roles:
            _write_meta(job_id, meta)
            answers = "、".join(str(item["name"]) for item in roles)
            raise RuntimeError(
                f"没有识别到试卷文件（{answers} 被判为答题卡），请至少上传一份试卷"
            )
        source_name = paper_roles[0]["name"]
        meta["source_name"] = source_name
        _write_meta(job_id, meta)
        document.source_name = source_name

        # 按角色渲染页图：试卷 2.2 倍，答题卡 3.4 倍；仅提取试卷时跳过答题卡渲染。
        paper: list[bytes] = []
        answer: list[bytes] = []
        skipped_answer = False
        for item in roles:
            check_cancelled()  # 取消检查点 3：每个文件渲染前
            if item["kind"] == "answer" and options.skip_solutions:
                skipped_answer = True
                reporter(f"已选择「仅提取试卷」，跳过答题卡：{item['name']}")
                continue
            label = "试卷" if item["kind"] == "paper" else "答题卡"
            reporter(f"渲染{label}：{item['name']}")
            scale = PAPER_SCALE if item["kind"] == "paper" else ANSWER_SCALE
            pages = render_file_pages(item["name"], item["data"], scale=scale)
            item["pages"] = len(pages)
            if item["kind"] == "paper":
                paper.extend(pages)
            else:
                answer.extend(pages)
            reporter(f"{label}：{item['name']}，{len(pages)} 页")

        if skipped_answer:
            reporter("答题卡不参与判分")

        # 取消检查点 4：入库前
        check_cancelled()

        meta["paper_pages"] = len(paper)
        meta["answer_pages"] = len(answer)
        meta["files"] = [
            {
                "name": item["name"],
                "kind": item["kind"],
                "confidence": item["confidence"],
                "pages": item.get("pages", 0),
            }
            for item in roles
        ]
        _write_meta(job_id, meta)

        job.progress = 0.05
        job.detail_json = json.dumps(
            {"phase": "import", "paper_pages": len(paper), "answer_pages": len(answer)},
            ensure_ascii=False,
        )
        session.add(job)
        session.commit()
        reporter(f"试卷 {len(paper)} 页，答题卡 {len(answer)} 页，开始结构化入库")

        grading_enabled = bool(answer) and not options.skip_solutions
        summary = import_exam_pages(
            session,
            paper,
            source_name=source_name,
            options=options,
            progress=reporter,
            job=job,
            document=document,
            finalize=not grading_enabled,
            check_cancelled=check_cancelled,  # 传入取消检查函数
        )

        # 取消检查点 5：判分前
        check_cancelled()

        grading = None
        if grading_enabled:
            job.stage = "tag"
            job.status = "running"
            job.progress = 0.85
            job.detail_json = json.dumps(
                {"phase": "grading", "import": summary.as_dict()}, ensure_ascii=False
            )
            session.add(job)
            session.commit()
            reporter("试卷入库完成，开始识别答题卡")
            grading = analyze_answer_sheet(
                session, document.id, answer, progress=reporter, job=job
            )

        detail = summary.as_dict()
        detail["files"] = meta["files"]
        if grading is not None:
            detail["grading"] = grading
        job.stage = "tag"
        job.status = "done"
        job.progress = 1.0
        job.detail_json = json.dumps(detail, ensure_ascii=False)
        job.error = None
        session.add(job)
        session.commit()
        reporter("任务完成")
        _cleanup_payload(job_id)
    except _CancelledException:
        # 任务被取消
        logger.info("exam job cancelled: %s", job_id)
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
        _cleanup_payload(job_id)
    except Exception as exc:  # noqa: BLE001 - 失败也要回写任务状态与日志
        logger.exception("exam job failed: %s", job_id)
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
    """Quarantine unversioned legacy work; V3 recovery alone owns new JobRuns.

    Old workers cannot satisfy the current Lock/application/audit contract. Never
    auto-enqueue a V3 ingest/generation job into this legacy executor on restart.
    """
    session = SessionLocal()
    try:
        jobs = session.query(Job).filter(Job.status.in_(("queued", "running", "cancel_requested")),
            Job.current_run_id.is_(None),
            Job.job_kind.notin_(("ingest", "analyze_problem", "answer_recognize", "answer_verify")) | Job.job_kind.is_(None)).all()
        for job in jobs:
            job.status = "interrupted"
            job.error = "旧任务缺少统一执行/版本依据，未自动重发；外部请求可能已收费，请在任务中心核对历史"
        session.commit()
    finally:
        session.close()
