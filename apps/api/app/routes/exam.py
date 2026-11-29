"""试卷 + 答题卡 双通道上传：试卷结构化入库，答题卡判分写入对错。"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from ..db import SessionLocal, get_session
from ..exam.importer import (
    ImportOptions,
    analyze_answer_sheet,
    import_exam_pages,
    render_pdf_pages,
)
from ..models import Document, Job

router = APIRouter(prefix="/exam", tags=["exam"])

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}


def _files_to_images(files: list[UploadFile], *, scale: float = 2.2) -> list[bytes]:
    """把上传的 PDF / 图片统一转成页图片列表；答题卡用更高倍率渲染以保留手写细节。"""
    images: list[bytes] = []
    for upload in files:
        data = upload.file.read()
        if not data:
            continue
        suffix = Path(upload.filename or "").suffix.lower()
        if suffix == ".pdf":
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                tmp.write(data)
                tmp_name = tmp.name
            try:
                images.extend(render_pdf_pages(Path(tmp_name), scale=scale))
            finally:
                Path(tmp_name).unlink(missing_ok=True)
        elif suffix in _IMAGE_SUFFIXES or not suffix:
            images.append(data)
        else:
            raise HTTPException(400, f"不支持的文件类型：{upload.filename}")
    return images


def _run_exam_import(
    document_id: str,
    job_id: str,
    paper_images: list[bytes],
    answer_images: list[bytes],
    source_name: str,
    subject: str,
    skip_solutions: bool,
) -> None:
    session = SessionLocal()
    try:
        job = session.get(Job, job_id)
        document = session.get(Document, document_id)
        if job is None or document is None:
            return
        options = ImportOptions(subject=subject, skip_solutions=skip_solutions)
        grading = None
        summary = import_exam_pages(
            session,
            paper_images,
            source_name=source_name,
            options=options,
            job=job,
            document=document,
            finalize=not (answer_images and not skip_solutions),
        )
        if answer_images and not skip_solutions:
            job.stage = "tag"
            job.status = "running"
            job.progress = 0.9
            job.detail_json = json.dumps(
                {"phase": "grading", "import": summary.as_dict()}, ensure_ascii=False
            )
            session.add(job)
            session.commit()
            grading = analyze_answer_sheet(
                session, document.id, answer_images, progress=None, job=job
            )
        detail = summary.as_dict()
        if grading is not None:
            detail["grading"] = grading
        job.stage = "tag"
        job.status = "done"
        job.progress = 1.0
        job.detail_json = json.dumps(detail, ensure_ascii=False)
        job.error = None
        session.add(job)
        session.commit()
    except Exception as exc:  # noqa: BLE001 - 后台任务需要兜底并回写任务
        job = session.get(Job, job_id)
        if job is not None:
            job.status = "failed"
            job.error = f"{type(exc).__name__}: {exc}"
            job.detail_json = json.dumps({"phase": "failed"}, ensure_ascii=False)
            session.add(job)
            session.commit()
    finally:
        session.close()


@router.post("/import")
def create_exam_import(
    background: BackgroundTasks,
    paper_files: list[UploadFile] = File(...),
    answer_files: list[UploadFile] = File(default=[]),
    subject: str = Form("math"),
    skip_solutions: bool = Form(False),
    session: Session = Depends(get_session),
) -> dict:
    if not paper_files:
        raise HTTPException(400, "请至少上传一份试卷文件")
    try:
        paper_images = _files_to_images(paper_files)
        answer_images = (
            [] if skip_solutions else _files_to_images(answer_files, scale=3.4)
        )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"文件解析失败：{exc}") from exc
    if not paper_images:
        raise HTTPException(400, "试卷文件为空或无法解析")

    source_name = Path(paper_files[0].filename or "试卷").name
    document = Document(
        subject=subject,
        source_name=source_name,
        page_count=len(paper_images),
    )
    session.add(document)
    session.flush()
    job = Job(
        document_id=document.id,
        stage="preprocess",
        status="queued",
        progress=0.0,
        detail_json=json.dumps(
            {
                "phase": "queued",
                "paper_pages": len(paper_images),
                "answer_pages": len(answer_images),
            },
            ensure_ascii=False,
        ),
    )
    session.add(job)
    session.commit()

    document_id = document.id
    job_id = job.id
    background.add_task(
        _run_exam_import,
        document_id,
        job_id,
        paper_images,
        answer_images,
        source_name,
        subject,
        skip_solutions,
    )
    return {
        "document_id": document_id,
        "job_id": job_id,
        "paper_pages": len(paper_images),
        "answer_pages": len(answer_images),
    }
