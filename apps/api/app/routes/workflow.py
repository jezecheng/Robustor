"""Admin-only workbench API. Saving/confirming/generating never publishes."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import tempfile
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import Document, Job, Problem, User
from ..schemas import (
    AnalysisPatchIn, ConfirmContentIn, ContentPatchIn, DocumentArchiveOut, DocumentPatchIn,
    ExpectedRevisionIn, GenerateIn, GenerateOut, LocksIn, ProblemImageIn, ProblemMergeIn,
    ProblemPartsAddIn, ProblemPartsOut, ProblemReorderIn, ProblemSplitIn, ProblemSplitOut,
    PublishIn, StandardAnswerResultOut, WithdrawIn, WorkflowDocumentListOut, WorkflowDocumentOut,
    WorkflowImageOut, WorkflowProblemListOut, WorkflowProblemOut,
)
from ..workflow.assets import add_problem_image, decode_image_data, delete_problem_image
from ..workflow.errors import WorkflowError
from ..workflow.generation import dispatch_generation, prepare_generation
from ..workflow.guards import ensure_problem_draft, get_visible_document, get_visible_problem
from ..workflow.lifecycle import (
    archive_document, confirm_document_content, confirm_problem_content, create_manual_problem,
    patch_document, publish_document, retained_problems, withdraw_document,
)
from ..workflow.serialization import document_out, extraction_ready, image_out, problem_out
from ..workflow.service import _content, patch_problem_analysis, patch_problem_content, set_problem_locks
from ..workflow.structure import add_problem_parts, merge_problems, reorder_problems, soft_delete_problem, split_problem
from .auth import require_admin

router = APIRouter(prefix="/workflow", tags=["workflow"], dependencies=[Depends(require_admin)])


@router.get("/documents", response_model=WorkflowDocumentListOut)
def list_workflow_documents(
    publication_status: str | None = None, subject: str | None = None, q: str | None = None,
    ready_only: bool = False, include_archived: bool = False, page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=200),
    session: Session = Depends(get_session),
):
    query = select(Document)
    if publication_status is not None:
        if publication_status not in {"draft", "published"}:
            raise WorkflowError(422, "invalid_publication_status", "发布筛选必须是 draft 或 published")
        query = query.where(Document.publication_status == publication_status)
    if not include_archived and hasattr(Document, "archived_at"):
        query = query.where(Document.archived_at.is_(None))
    if subject:
        query = query.where(Document.subject == subject)
    if q:
        query = query.where(Document.source_name.ilike(f"%{q}%"))
    rows = list(session.scalars(query.order_by(Document.created_at.desc(), Document.id.desc())))
    if ready_only:
        rows = [row for row in rows if extraction_ready(session, row, retained_problems(session, row.id))]
    items = [document_out(session, document, detail=False) for document in rows[(page - 1) * size:page * size]]
    return WorkflowDocumentListOut(items=items, total=len(rows), page=page, size=size)


@router.get("/documents/{document_id}", response_model=WorkflowDocumentOut)
def get_workflow_document(
    document_id: str, problem_page: int = Query(1, ge=1), problem_size: int = Query(200, ge=1, le=200),
    session: Session = Depends(get_session),
):
    document = get_visible_document(session, document_id, admin=True)
    return document_out(session, document, problem_page=problem_page, problem_size=problem_size)


@router.patch("/documents/{document_id}", response_model=WorkflowDocumentOut)
def patch_workflow_document(
    document_id: str, payload: DocumentPatchIn, admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    patch = payload.model_dump(exclude_unset=True, exclude={"expected_revision"})
    document = patch_document(session, document_id, patch, expected_revision=payload.expected_revision, actor_id=admin.id)
    session.commit()
    return document_out(session, document)


@router.post("/documents/{document_id}/confirm-content", response_model=WorkflowDocumentOut)
def confirm_workflow_document_content(
    document_id: str, payload: ConfirmContentIn, admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    revisions = {item.problem_id: item.expected_revision for item in payload.problems} if payload.problems else None
    if payload.problems and len(revisions) != len(payload.problems):
        raise WorkflowError(422, "duplicate_problem_id", "确认题目 ID 不能重复")
    document = confirm_document_content(session, document_id, revisions.keys() if revisions is not None else None,
                                        expected_revision=payload.expected_revision, actor_id=admin.id, problem_revisions=revisions)
    session.commit()
    return document_out(session, document)


@router.post("/documents/{document_id}/publish", response_model=WorkflowDocumentOut)
def publish_workflow_document(
    document_id: str, payload: PublishIn, admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    document = publish_document(session, document_id, expected_revision=payload.expected_revision, actor_id=admin.id,
                                answers_confirmed=payload.confirm_final_answers)
    session.commit()
    return document_out(session, document)


@router.post("/documents/{document_id}/withdraw", response_model=WorkflowDocumentOut)
def withdraw_workflow_document(
    document_id: str, payload: WithdrawIn, admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    document = withdraw_document(session, document_id, expected_revision=payload.expected_revision, actor_id=admin.id,
                                 reason=payload.reason)
    session.commit()
    return document_out(session, document)


@router.post("/documents/{document_id}/archive", response_model=DocumentArchiveOut)
def archive_workflow_document(
    document_id: str, payload: WithdrawIn, admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    document = archive_document(session, document_id, expected_revision=payload.expected_revision, actor_id=admin.id,
                                reason=payload.reason)
    session.commit()
    return DocumentArchiveOut(document_id=document.id, archived_at=document.archived_at,
                              archived_by=document.archived_by, revision=document.revision)


@router.post("/documents/{document_id}/problems", response_model=WorkflowProblemOut, status_code=201)
def create_workflow_problem(
    document_id: str, payload: ContentPatchIn, order_index: int | None = Query(None, ge=0),
    admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    # Reuse the frozen content DTO until M0 supplies a dedicated manual-create DTO.
    if payload.remove_part_ids or payload.confirmed_locked_paths:
        raise WorkflowError(422, "invalid_manual_problem", "新补录题目不能删除旧小问或确认旧锁")
    content = payload.model_dump(exclude_unset=True, exclude={"expected_revision", "remove_part_ids", "confirmed_locked_paths"})
    problem = create_manual_problem(session, document_id, content, expected_revision=payload.expected_revision,
                                     actor_id=admin.id, section=payload.section or "", number=payload.number or "", order_index=order_index)
    session.commit()
    return problem_out(session, problem)


@router.post("/documents/{document_id}/problems/{problem_id}/split", response_model=ProblemSplitOut, status_code=201)
def split_workflow_problem(
    document_id: str, problem_id: str, payload: ProblemSplitIn,
    admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    children = split_problem(session, document_id, problem_id,
                             [child.model_dump(exclude_unset=True) for child in payload.children],
                             expected_revision=payload.expected_revision, actor_id=admin.id,
                             confirmed_locked_paths=payload.confirmed_locked_paths)
    session.commit()
    return ProblemSplitOut(source_problem_id=problem_id, new_problem_ids=[child.id for child in children])


@router.get("/documents/{document_id}/problems", response_model=WorkflowProblemListOut)
def list_workflow_problems(
    document_id: str, page: int = Query(1, ge=1), size: int = Query(200, ge=1, le=200), session: Session = Depends(get_session),
):
    document = get_visible_document(session, document_id, admin=True)
    rows = retained_problems(session, document.id)
    return WorkflowProblemListOut(items=[problem_out(session, row, document) for row in rows[(page - 1) * size:page * size]],
                                   total=len(rows), page=page, size=size)


@router.get("/problems/{problem_id}", response_model=WorkflowProblemOut)
def get_workflow_problem(problem_id: str, include_deleted: bool = False, session: Session = Depends(get_session)):
    if include_deleted:
        problem = session.get(Problem, problem_id)
        if problem is None:
            raise WorkflowError(404, "problem_not_found", "题目不存在")
        get_visible_document(session, problem.document_id, admin=True)
    else:
        problem = get_visible_problem(session, problem_id, admin=True)
    return problem_out(session, problem)


@router.patch("/problems/{problem_id}/content", response_model=WorkflowProblemOut)
def patch_workflow_problem_content(
    problem_id: str, payload: ContentPatchIn, admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    patch = payload.model_dump(exclude_unset=True, exclude={"expected_revision", "confirmed_locked_paths"})
    problem = patch_problem_content(session, problem_id, patch, expected_revision=payload.expected_revision, actor_id=admin.id,
                                    confirmed_locked_paths=payload.confirmed_locked_paths)
    session.commit()
    return problem_out(session, problem)


@router.post("/problems/{problem_id}/parts", response_model=ProblemPartsOut, status_code=201)
def add_workflow_problem_parts(
    problem_id: str, payload: ProblemPartsAddIn, admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    problem = add_problem_parts(session, problem_id,
                                [part.model_dump(exclude_unset=True) for part in payload.parts],
                                expected_revision=payload.expected_revision, actor_id=admin.id,
                                confirmed_locked_paths=payload.confirmed_locked_paths)
    session.commit()
    content = _content(problem)
    return ProblemPartsOut(problem_id=problem.id, revision=problem.revision,
                           content_revision=problem.content_revision, parts=content.get("parts", []))


@router.patch("/problems/{problem_id}/analysis", response_model=WorkflowProblemOut)
def patch_workflow_problem_analysis(
    problem_id: str, payload: AnalysisPatchIn, admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    patch = payload.model_dump(exclude_unset=True, exclude={"expected_revision", "confirmed_locked_paths"})
    problem = patch_problem_analysis(session, problem_id, patch, expected_revision=payload.expected_revision, actor_id=admin.id,
                                     confirmed_locked_paths=payload.confirmed_locked_paths)
    session.commit()
    return problem_out(session, problem)


@router.put("/problems/{problem_id}/locks", response_model=WorkflowProblemOut)
def put_workflow_problem_locks(
    problem_id: str, payload: LocksIn, admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    problem = set_problem_locks(session, problem_id, payload.locks, expected_revision=payload.expected_revision, actor_id=admin.id)
    session.commit()
    return problem_out(session, problem)


@router.post("/problems/{problem_id}/confirm-content", response_model=WorkflowProblemOut)
def confirm_workflow_problem_content(
    problem_id: str, payload: ExpectedRevisionIn, admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    problem = confirm_problem_content(session, problem_id, expected_revision=payload.expected_revision, actor_id=admin.id)
    session.commit()
    return problem_out(session, problem)


@router.post("/documents/{document_id}/generate", response_model=GenerateOut, status_code=202)
def generate_workflow_document(
    document_id: str, payload: GenerateIn, admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    plan = prepare_generation(session, document_id, payload.problem_ids, update_paths=payload.update_paths,
                               expected_revision=payload.expected_revision)
    return dispatch_generation(session, plan, actor_id=admin.id, client_idempotency_key=payload.client_idempotency_key)


@router.post("/problems/{problem_id}/generate", response_model=GenerateOut, status_code=202)
def generate_workflow_problem(
    problem_id: str, payload: GenerateIn, admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    if payload.problem_ids is not None and payload.problem_ids != [problem_id]:
        raise WorkflowError(422, "single_problem_scope", "单题生成不能包含其他题目 ID")
    problem = ensure_problem_draft(session, problem_id, expected_revision=payload.expected_revision)
    plan = prepare_generation(session, problem.document_id, [problem.id], update_paths=payload.update_paths)
    return dispatch_generation(session, plan, actor_id=admin.id, client_idempotency_key=payload.client_idempotency_key)


@router.delete("/problems/{problem_id}", status_code=204)
def delete_workflow_problem(
    problem_id: str, expected_revision: int = Query(..., ge=1), admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    soft_delete_problem(session, problem_id, expected_revision=expected_revision, actor_id=admin.id)
    session.commit()


@router.post("/problems/{problem_id}/images", response_model=WorkflowImageOut, status_code=201)
def add_workflow_problem_image(
    problem_id: str, payload: ProblemImageIn, expected_revision: int = Query(..., ge=1),
    confirmed_locked_paths: list[str] = Query(default=[]), admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    image = add_problem_image(session, problem_id, decode_image_data(payload.image_data), expected_revision=expected_revision,
                               actor_id=admin.id, caption=payload.caption or "", confirmed_locked_paths=confirmed_locked_paths)
    session.commit()
    return image_out(image)


@router.delete("/problems/{problem_id}/images/{image_id}", status_code=204)
def delete_workflow_problem_image(
    problem_id: str, image_id: str, expected_revision: int = Query(..., ge=1),
    confirmed_locked_paths: list[str] = Query(default=[]), admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    delete_problem_image(session, problem_id, image_id, expected_revision=expected_revision, actor_id=admin.id,
                           confirmed_locked_paths=confirmed_locked_paths)
    session.commit()


@router.post("/problems/merge", response_model=WorkflowProblemOut)
def merge_workflow_problems(
    payload: ProblemMergeIn, expected_revision: int = Query(..., ge=1),
    confirmed_locked_paths: list[str] = Query(default=[]), admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    target = merge_problems(session, payload.source_id, payload.target_id, expected_revision=expected_revision, actor_id=admin.id,
                             confirmed_locked_paths=confirmed_locked_paths)
    session.commit()
    return problem_out(session, target)


@router.post("/problems/reorder", response_model=WorkflowProblemListOut)
def reorder_workflow_problems(
    payload: ProblemReorderIn, document_id: str, expected_revision: int = Query(..., ge=1),
    admin: User = Depends(require_admin), session: Session = Depends(get_session),
):
    rows = reorder_problems(session, document_id, [item.id for item in payload.items], expected_revision=expected_revision, actor_id=admin.id)
    session.commit()
    return WorkflowProblemListOut(items=[problem_out(session, row) for row in rows[:200]], total=len(rows), page=1, size=200)


# ========== 标准答案上传（异步后台任务）==========

from ..schemas import StandardAnswerMatchOut
from ..workflow.standard_answers import apply_standard_answers, recognize_standard_answers


@router.post("/documents/{document_id}/standard-answers", response_model=StandardAnswerResultOut)
async def upload_standard_answers(
    document_id: str,
    file: UploadFile = File(...),
    expected_revision: int = Query(..., ge=1),
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    """上传标准答案文件，异步后台处理 VLM 识别 + 匹配。
    
    立即返回 202 + job_id，前端轮询 /tasks 查看状态。
    匹配成功的答案会自动写入对应题目并锁定 answer 字段。
    """
    from io import BytesIO
    from PIL import Image
    import pypdfium2 as pdfium
    from starlette.concurrency import run_in_threadpool
    from ..db import SessionLocal
    from ..exam.vlm import ExamVLM
    from ..workflow.guards import ensure_draft

    logger = logging.getLogger("robustor.map_standard")

    # 验证文档
    document = session.get(Document, document_id)
    if document is None:
        raise WorkflowError(404, "document_not_found", "文档不存在")
    if document.publication_status != "draft":
        raise WorkflowError(409, "document_published", "已发布试卷只读，请先整卷退回校验台")
    if document.revision != expected_revision:
        raise WorkflowError(409, "revision_conflict", "版本冲突，请重新读取后重试",
                          current_revision=document.revision)
    
    # 读取文件内容
    content = await file.read()
    await file.close()
    
    if len(content) > 50 * 1024 * 1024:
        raise WorkflowError(413, "file_too_large", "文件大小超过 50MB 限制")

    filename = file.filename or ""
    # 存到临时文件给后台任务用
    tmpdir = os.environ.get("ROBUSTOR_TMP_DIR", tempfile.gettempdir())
    os.makedirs(tmpdir, exist_ok=True)
    tmp_path = os.path.join(tmpdir, f"sa_{document_id}_{os.getpid()}_{len(content)}.bin")
    with open(tmp_path, "wb") as f:
        f.write(content)

    # 创建 Job 记录
    job = Job(
        document_id=document_id,
        job_kind="map_standard",
        stage="recognize",
        status="queued",
        progress=0.0,
        work_unit_type="page",
        work_units_total=1,
        detail_json=json.dumps({
            "phase": "queued",
            "source_name": filename,
            "filename": filename,
            "size_bytes": len(content),
            "admin_id": admin.id,
            "subject": document.subject,
            "document_source": document.source_name,
        }, ensure_ascii=False),
    )
    session.add(job)
    session.commit()
    job_id = job.id
    session.close()

    # 后台任务（fire-and-forget）
    async def _run_background():
        result_data: dict | None = None
        try:
            logger.info(f"map_standard {job_id} start: {filename} ({len(content)} bytes)")

            # --- 1. 提取图片 ---
            def extract_images() -> list[bytes]:
                if filename.lower().endswith(".pdf"):
                    pdf = pdfium.PdfDocument(content)
                    pages = []
                    for page_index in range(len(pdf)):
                        page = pdf[page_index]
                        bitmap = page.render(scale=2)
                        pil_image = bitmap.to_pil()
                        buf = BytesIO()
                        pil_image.save(buf, format="PNG")
                        pages.append(buf.getvalue())
                    return pages
                else:
                    img = Image.open(BytesIO(content))
                    img.verify()
                    img = Image.open(BytesIO(content))
                    buf = BytesIO()
                    img.save(buf, format="PNG")
                    return [buf.getvalue()]
            
            try:
                images = await run_in_threadpool(extract_images)
            except Exception as exc:
                raise WorkflowError(422, "file_parse_failed", f"文件解析失败: {exc}")

            if not images:
                raise WorkflowError(422, "no_pages", "未能从文件中提取任何页面")

            # 更新 Job 进度
            with SessionLocal() as s:
                j = s.get(Job, job_id)
                if j:
                    j.status = "running"
                    j.stage = "recognize"
                    j.progress = 10.0
                    j.detail_json = json.dumps({"phase": "recognizing", "pages": len(images)}, ensure_ascii=False)
                    s.commit()

            # --- 2. VLM 识别答案（每一页） ---
            def recognize_page(image_data: bytes) -> list[dict]:
                with SessionLocal() as vlm_session:
                    vlm = ExamVLM(vlm_session, usage_session=vlm_session, document_id=document_id)
                    return recognize_standard_answers(image_data, lambda: vlm)

            all_answers: list[dict] = []
            errors: list[str] = []
            for idx, image_data in enumerate(images):
                try:
                    page_answers = await run_in_threadpool(recognize_page, image_data)
                    all_answers.extend(page_answers)
                except Exception as exc:
                    errors.append(f"第 {idx + 1} 页: {exc}")
                # 更新进度
                with SessionLocal() as s:
                    j = s.get(Job, job_id)
                    if j:
                        j.progress = 10.0 + (idx + 1) / len(images) * 70.0
                        j.detail_json = json.dumps({"phase": "recognizing", "page": idx + 1, "pages": len(images), "found": len(all_answers)}, ensure_ascii=False)
                        s.commit()

            if not all_answers:
                detail = "未能识别到任何答案"
                if errors:
                    detail += f"（{'; '.join(errors)}）"
                raise WorkflowError(422, "no_answers", detail)

            # --- 3. 应用到题目 ---
            with SessionLocal() as apply_session:
                ensure_draft(apply_session, document_id, expected_revision=expected_revision)
                apply_session.commit()
                result = await run_in_threadpool(apply_standard_answers, apply_session, document_id, all_answers, admin.id)

            # 完成
            with SessionLocal() as s:
                j = s.get(Job, job_id)
                if j:
                    j.status = "succeeded"
                    j.progress = 100.0
                    j.finished_at = datetime.now(timezone.utc)
                    j.detail_json = json.dumps({
                        "phase": "done",
                        "total_recognized": result.total_recognized,
                        "total_matched": result.total_matched,
                        "total_locked": result.total_locked,
                        "unmatched_count": len(result.unmatched_answers),
                        "errors": result.errors,
                    }, ensure_ascii=False)
                    s.commit()

            result_data = {
                "job_id": job_id,
                "status": "succeeded",
                "total_recognized": result.total_recognized,
                "total_matched": result.total_matched,
                "total_locked": result.total_locked,
                "unmatched_count": len(result.unmatched_answers),
                "errors": result.errors,
            }
            logger.info(f"map_standard {job_id} done: matched={result.total_matched}/{result.total_recognized}")

        except WorkflowError as e:
            with SessionLocal() as s:
                j = s.get(Job, job_id)
                if j:
                    j.status = "failed"
                    j.error = f"{e.code}: {e.detail}"
                    j.finished_at = datetime.now(timezone.utc)
                    s.commit()
            logger.warning(f"map_standard {job_id} failed: {e.code} {e.detail}")
        except Exception as exc:
            logger.exception(f"map_standard {job_id} crashed")
            with SessionLocal() as s:
                j = s.get(Job, job_id)
                if j:
                    j.status = "failed"
                    j.error = f"{type(exc).__name__}: {exc}"
                    j.finished_at = datetime.now(timezone.utc)
                    s.commit()
        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    # 启动后台任务（不等待）
    asyncio.create_task(_run_background())

    # 立即返回，用 queued 状态占位
    return StandardAnswerResultOut(
        total_recognized=0,
        total_matched=0,
        total_locked=0,
        matches=[],
        unmatched_count=0,
        errors=[],
    )

