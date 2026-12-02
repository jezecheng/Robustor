"""One upload operation, one durable original/Document/Job per file receipt."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from ..exam.prompts import SUBJECT_PROFILES
from ..models import AiOperation, Document, Job, new_id, utcnow
from ..schemas import (
    APIErrorOut,
    UploadBatchCompleteIn,
    UploadBatchCreateIn,
    UploadBatchOut,
    UploadItemOut,
    execution_status,
)
from ..tasks import runtime
from .payload import payload_dir, save_payload_reference, save_source, update_meta
from .transactions import serialize_writes

logger = logging.getLogger(__name__)
MAX_UPLOAD_BYTES = int(os.environ.get("RB_MAX_UPLOAD_BYTES", str(50 * 1024 * 1024)))
MAX_BATCH_FILES = int(os.environ.get("RB_MAX_BATCH_FILES", "100"))


class UploadError(Exception):
    def __init__(self, status: int, code: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.error = APIErrorOut(code=code, detail=detail)


def source_name(filename: str | None) -> str:
    name = Path((filename or "").replace("\\", "/")).name.strip()
    if not name or len(name) > 255 or "\x00" in name:
        raise UploadError(422, "invalid_filename", "请选择名称有效的文件")
    return name


def supported_subject(subject: str) -> str:
    key = (subject or "").strip().lower()
    if key and key not in SUBJECT_PROFILES:
        raise UploadError(422, "unsupported_subject", "该学科尚未接入，请选择数学、物理或英语")
    return key


def validate_pdf(name: str, content: bytes) -> int:
    if Path(name).suffix.lower() != ".pdf":
        raise UploadError(422, "pdf_required", "批量上传仅接受 PDF；每个 PDF 独立创建一张试卷")
    if not content:
        raise UploadError(422, "empty_upload", "上传文件为空，请重新选择")
    if len(content) > MAX_UPLOAD_BYTES:
        raise UploadError(413, "upload_too_large", "PDF 超过允许的上传大小")
    if b"%PDF-" not in content[:1024]:
        raise UploadError(422, "invalid_pdf", "文件内容不是有效的 PDF")
    try:
        import pypdfium2 as pdfium

        document = pdfium.PdfDocument(content)
        try:
            page_count = len(document)
            if not page_count:
                raise ValueError("empty PDF")
        finally:
            document.close()
    except Exception as exc:
        raise UploadError(422, "invalid_pdf", "PDF 无法读取，请检查文件是否损坏或加密") from exc
    return page_count


def _operation(session: Session, operation_id: str, actor_id: str, *, write: bool = False) -> AiOperation:
    if write:
        serialize_writes(session)
    operation = (
        session.query(AiOperation)
        .filter(AiOperation.id == operation_id)
        .populate_existing()
        .with_for_update()
        .first()
    )
    if operation is None or operation.kind != "upload" or operation.created_by != actor_id:
        raise UploadError(404, "upload_batch_not_found", "上传批次不存在")
    return operation


def _detail(operation: AiOperation) -> dict:
    return dict(operation.detail_json or {})


def _receipts(operation: AiOperation) -> list[dict]:
    return list(_detail(operation).get("upload_items") or [])


def _manifest(operation: AiOperation) -> dict[str, dict]:
    return {entry["file_client_id"]: entry for entry in _detail(operation).get("upload_files") or []}


def batch_out(operation: AiOperation, *, reused: bool = False) -> UploadBatchOut:
    items = [UploadItemOut.model_validate(entry).model_copy(update={"reused": reused}) for entry in _receipts(operation)]
    return UploadBatchOut(
        operation_id=operation.id,
        status=execution_status(operation.status),
        submission_complete=operation.submission_completed_at is not None,
        created_at=operation.created_at,
        started_at=operation.started_at,
        finished_at=operation.finished_at,
        submission_completed_at=operation.submission_completed_at,
        items=items,
        accepted_count=sum(item.status == "received" for item in items),
        failed_count=sum(item.status == "failed" for item in items),
    )


def create_batch(session: Session, actor_id: str, request: UploadBatchCreateIn) -> UploadBatchOut:
    if len(request.files) > MAX_BATCH_FILES:
        raise UploadError(422, "too_many_files", "本次选择的 PDF 数量超过上限")
    files = [entry.model_dump(mode="json") for entry in request.files]
    if len({entry["file_client_id"] for entry in files}) != len(files):
        raise UploadError(422, "duplicate_file_client_id", "同一批次的文件标识不能重复")
    for entry in files:
        entry["source_name"] = source_name(entry["source_name"])
    serialize_writes(session)
    operation = (
        session.query(AiOperation)
        .filter(AiOperation.created_by == actor_id, AiOperation.client_idempotency_key == request.client_idempotency_key)
        .populate_existing()
        .with_for_update()
        .first()
    )
    if operation is not None:
        if operation.kind != "upload" or _detail(operation).get("upload_files", []) != files:
            raise UploadError(409, "idempotency_conflict", "该操作标识已用于不同的上传，请查询原批次回执")
        result = batch_out(operation, reused=True)
        session.commit()
        return result
    operation = runtime.create_operation(
        session,
        kind="upload",
        created_by=actor_id,
        display_name=request.display_name or "上传试卷",
        idempotency_key=request.client_idempotency_key,
        object_snapshot={"documents": []},
        accepting_jobs=True,
    )
    operation.detail_json = {"upload_files": files, "upload_items": []}
    session.commit()
    return batch_out(operation)


def get_batch(session: Session, operation_id: str, actor_id: str) -> UploadBatchOut:
    return batch_out(_operation(session, operation_id, actor_id))


def received_item(session: Session, operation_id: str, actor_id: str, file_client_id: str) -> UploadItemOut | None:
    operation = _operation(session, operation_id, actor_id)
    for entry in _receipts(operation):
        if entry["file_client_id"] == file_client_id and entry["status"] == "received":
            return UploadItemOut.model_validate(entry).model_copy(update={"reused": True})
    return None


def _check_file_id(operation: AiOperation, file_client_id: str) -> dict | None:
    if not file_client_id or len(file_client_id) > 128:
        raise UploadError(422, "invalid_file_client_id", "缺少有效的文件标识")
    manifest = _manifest(operation)
    if not manifest and not any(entry["file_client_id"] == file_client_id for entry in _receipts(operation)) and len(_receipts(operation)) >= MAX_BATCH_FILES:
        raise UploadError(422, "too_many_files", "此批次的文件数量超过上限")
    if manifest and file_client_id not in manifest:
        raise UploadError(422, "unknown_file_client_id", "该文件不属于此上传批次")
    if not manifest and operation.submission_completed_at and not any(
        entry["file_client_id"] == file_client_id for entry in _receipts(operation)
    ):
        raise UploadError(409, "upload_batch_complete", "该批次已收尾，请为新增文件创建新的上传操作")
    return manifest.get(file_client_id)


def _put_receipt(operation: AiOperation, item: UploadItemOut) -> None:
    detail = _detail(operation)
    receipts = _receipts(operation)
    existing = next((index for index, entry in enumerate(receipts) if entry["file_client_id"] == item.file_client_id), None)
    if existing is None:
        receipts.append(item.model_dump(mode="json"))
    else:
        receipts[existing] = item.model_dump(mode="json")
    detail["upload_items"] = receipts
    operation.detail_json = detail


def record_failure(
    session: Session,
    operation_id: str,
    actor_id: str,
    file_client_id: str,
    name: str,
    error: APIErrorOut,
) -> None:
    operation = _operation(session, operation_id, actor_id, write=True)
    planned = _check_file_id(operation, file_client_id)
    if any(entry["file_client_id"] == file_client_id and entry["status"] == "received" for entry in _receipts(operation)):
        session.commit()
        return
    _put_receipt(operation, UploadItemOut(
        file_client_id=file_client_id,
        source_name=(planned or {}).get("source_name") or name,
        operation_id=operation.id,
        status="failed",
        error=error,
    ))
    runtime.refresh_operation(session, operation)
    session.commit()


def receive_file(
    session: Session,
    operation_id: str,
    actor_id: str,
    *,
    file_client_id: str,
    name: str,
    content: bytes,
    subject: str = "",
    mode: str = "full",
    pdf_only: bool = True,
) -> UploadItemOut:
    """Source + meta are durable before the DB receipt; dispatch is after commit.

    A crash before commit can leave unreferenced local evidence, but cannot
    expose or charge for a duplicate Document.  A crash after commit is safely
    recovered from the persisted queued Job even if enqueue was never called.
    """
    operation = _operation(session, operation_id, actor_id, write=True)
    planned = _check_file_id(operation, file_client_id)
    existing = next((entry for entry in _receipts(operation) if entry["file_client_id"] == file_client_id and entry["status"] == "received"), None)
    if existing:
        result = UploadItemOut.model_validate(existing).model_copy(update={"reused": True})
        session.commit()
        return result
    name = source_name(name)
    if planned and planned["source_name"] != name:
        raise UploadError(409, "file_identity_conflict", "文件标识与原批次的文件名不一致")
    subject = supported_subject(subject)
    if pdf_only or Path(name).suffix.lower() == ".pdf":
        page_count = validate_pdf(name, content)
    else:
        if Path(name).suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}:
            raise UploadError(422, "unsupported_file_format", "单文件兼容入口仅接受 PDF 或支持的图片格式")
        if not content:
            raise UploadError(422, "empty_upload", "上传文件为空")
        if len(content) > MAX_UPLOAD_BYTES:
            raise UploadError(413, "upload_too_large", "文件超过允许的上传大小")
        try:
            import io
            from PIL import Image

            with Image.open(io.BytesIO(content)) as image:
                image.verify()
        except Exception as exc:
            raise UploadError(422, "invalid_image", "上传图片无法读取") from exc
        page_count = 1
    if planned and planned.get("size_bytes") is not None and planned["size_bytes"] != len(content):
        raise UploadError(422, "upload_size_mismatch", "上传文件大小与批次清单不一致")

    document_id, job_id = new_id(), new_id()
    try:
        original = save_source(document_id, name, content)
        save_payload_reference(
            job_id,
            original_file_path=original,
            source_name=name,
            subject=subject,
            mode=mode,
            extra={"document_id": document_id, "operation_id": operation.id, "source_job_id": job_id, "created_by": actor_id},
        )
    except (OSError, ValueError) as exc:
        raise UploadError(503, "upload_storage_unavailable", "原文件保存失败，未启动处理；请稍后补传此文件") from exc
    document = Document(
        id=document_id,
        subject=subject,
        source_name=name,
        publication_status="draft",
        created_by=actor_id,
        original_file_path=original,
        source_ingest_job_id=job_id,
        import_mode=mode,
        page_count=page_count,
    )
    job = Job(
        id=job_id,
        document_id=document_id,
        operation_id=operation.id,
        job_kind="ingest",
        stage="queued",
        status="queued",
        progress=0.0,
        payload_path=str(payload_dir(job_id)),
        detail_json=json.dumps({"type": "ingest", "source_name": name, "file_client_id": file_client_id, "mode": mode, "auto_subject": not subject}, ensure_ascii=False),
    )
    item = UploadItemOut(
        file_client_id=file_client_id,
        source_name=name,
        operation_id=operation.id,
        status="received",
        document_id=document_id,
        job_id=job_id,
        received_at=utcnow(),
        size_bytes=len(content),
    )
    _put_receipt(operation, item)
    snapshot = dict(operation.object_snapshot_json or {})
    snapshot["documents"] = list(snapshot.get("documents") or []) + [{"document_id": document_id, "source_name": name, "subject": subject or None}]
    operation.object_snapshot_json = snapshot
    session.add_all([document, job, operation])
    try:
        session.flush()
        run = runtime.enqueue(session, job, operation_id=operation.id, pool="ingest",
                              unit_type="page", total_units=page_count, scene="exam_extract",
                              subject=subject or None)
        update_meta(job_id, {"run_id": run.id, "operation_id": operation.id})
        session.commit()
    except (SQLAlchemyError, runtime.InvalidTransition, OSError, ValueError) as exc:
        session.rollback()
        raise UploadError(503, "upload_registration_failed", "文件回执暂无法保存，未启动处理；请查询批次后补传") from exc
    # No AI is sent until both the source and registered job have committed.
    from .dispatcher import dispatch

    try:
        dispatch(job_id, session_factory=sessionmaker(bind=session.get_bind(), expire_on_commit=False))
    except Exception:
        # Durable queued jobs are recovered on startup / repeated dispatch.
        logger.exception("dispatch deferred for received upload job %s", job_id)
    return item


def complete_batch(session: Session, operation_id: str, actor_id: str, request: UploadBatchCompleteIn) -> UploadBatchOut:
    operation = _operation(session, operation_id, actor_id, write=True)
    manifest = _manifest(operation)
    receipts = {entry["file_client_id"]: entry for entry in _receipts(operation)}
    failed_ids = set(request.failed_file_client_ids)
    for file_id in failed_ids:
        _check_file_id(operation, file_id)
    if manifest and failed_ids - manifest.keys():
        raise UploadError(422, "unknown_file_client_id", "失败清单包含不属于此批次的文件")
    # Every declared file must settle; a lost client response must not downgrade
    # a server-accepted file to failed.
    failed_ids.update(manifest.keys() - receipts.keys())
    for file_id in sorted(failed_ids):
        if file_id in receipts and receipts[file_id]["status"] == "received":
            continue
        if file_id in receipts:
            continue
        _put_receipt(operation, UploadItemOut(
            file_client_id=file_id,
            source_name=manifest.get(file_id, {}).get("source_name") or file_id,
            operation_id=operation.id,
            status="failed",
            size_bytes=manifest.get(file_id, {}).get("size_bytes"),
            error=APIErrorOut(code="upload_not_received", detail="此文件未收到，可单独补传；成功文件无需重传"),
        ))
    if operation.submission_completed_at is None:
        runtime.seal_operation(session, operation.id)
    else:
        runtime.refresh_operation(session, operation)
    session.commit()
    return batch_out(operation)
