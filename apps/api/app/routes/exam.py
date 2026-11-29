"""试卷 + 答题卡合并上传：文件可混合提交，由后台 AI 识别角色后分别入库与判分。"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from ..db import get_session
from ..exam.classify import IMAGE_SUFFIXES
from ..exam.queue import enqueue, read_meta, save_payload
from ..models import Document, Job, JobLog

router = APIRouter(prefix="/exam", tags=["exam"])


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


@router.post("/import")
def create_exam_import(
    files: list[UploadFile] = File(...),
    subject: str = Form("math"),
    skip_solutions: bool = Form(False),
    session: Session = Depends(get_session),
) -> dict:
    if not files:
        raise HTTPException(400, "请至少上传一份文件")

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
