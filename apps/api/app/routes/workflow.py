"""Admin-only workbench API. Saving/confirming/generating never publishes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import Document, Problem, User
from ..schemas import (
    AnalysisPatchIn, ConfirmContentIn, ContentPatchIn, DocumentArchiveOut, DocumentPatchIn,
    ExpectedRevisionIn, GenerateIn, GenerateOut, LocksIn, ProblemImageIn, ProblemMergeIn,
    ProblemPartsAddIn, ProblemPartsOut, ProblemReorderIn, ProblemSplitIn, ProblemSplitOut,
    PublishIn, WithdrawIn, WorkflowDocumentListOut, WorkflowDocumentOut, WorkflowImageOut,
    WorkflowProblemListOut, WorkflowProblemOut,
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


# ========== 标准答案上传 ==========

from ..schemas import StandardAnswerMatchOut, StandardAnswerResultOut, StandardAnswerUploadIn
from ..workflow.standard_answers import apply_standard_answers, recognize_standard_answers


@router.post("/documents/{document_id}/standard-answers", response_model=StandardAnswerResultOut)
async def upload_standard_answers(
    document_id: str,
    file: UploadFile = File(...),
    expected_revision: int = Query(..., ge=1),
    admin: User = Depends(require_admin),
    session: Session = Depends(get_session),
):
    """上传标准答案文件（PDF/图片），识别答案并匹配到题目。
    
    匹配成功的答案会自动写入对应题目并锁定 answer 字段。
    后续 AI 生成会跳过已锁定的答案，只生成解析等其他内容。
    """
    from io import BytesIO
    from PIL import Image
    import pypdfium2 as pdfium
    from starlette.concurrency import run_in_threadpool
    from ..db import SessionLocal
    from ..exam.vlm import ExamVLM
    from ..workflow.guards import ensure_draft
    
    # 验证文档（只读检查，不持有锁）
    with SessionLocal() as check_session:
        document = check_session.get(Document, document_id)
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
    
    if len(content) > 50 * 1024 * 1024:  # 50MB 限制
        raise WorkflowError(413, "file_too_large", "文件大小超过 50MB 限制")
    
    # 判断文件类型并提取图片
    filename = file.filename or ""
    images: list[bytes] = []
    
    if filename.lower().endswith(".pdf"):
        # PDF 转图片
        try:
            pdf = pdfium.PdfDocument(content)
            for page_index in range(len(pdf)):
                page = pdf[page_index]
                bitmap = page.render(scale=2)  # 2x 分辨率
                pil_image = bitmap.to_pil()
                buf = BytesIO()
                pil_image.save(buf, format="PNG")
                images.append(buf.getvalue())
        except Exception as exc:
            raise WorkflowError(422, "pdf_parse_failed", f"PDF 解析失败: {exc}")
    else:
        # 图片文件
        try:
            img = Image.open(BytesIO(content))
            img.verify()
            # 重新打开以获取实际数据
            img = Image.open(BytesIO(content))
            buf = BytesIO()
            img.save(buf, format="PNG")
            images.append(buf.getvalue())
        except Exception as exc:
            raise WorkflowError(422, "image_parse_failed", f"图片解析失败: {exc}")
    
    if not images:
        raise WorkflowError(422, "no_pages", "未能从文件中提取任何页面")
    
    # VLM 识别函数（使用独立 session）
    def recognize_page(image_data: bytes) -> list[dict]:
        with SessionLocal() as vlm_session:
            vlm = ExamVLM(vlm_session, usage_session=vlm_session, document_id=document_id)
            return recognize_standard_answers(image_data, lambda: vlm)
    
    # 识别所有页面的答案（在线程池中执行）
    all_answers: list[dict] = []
    recognition_errors: list[str] = []
    for idx, image_data in enumerate(images):
        try:
            page_answers = await run_in_threadpool(recognize_page, image_data)
            all_answers.extend(page_answers)
        except Exception as exc:
            # 记录单页失败，不影响其他页
            recognition_errors.append(f"第 {idx + 1} 页识别失败: {exc}")
    
    if not all_answers:
        error_detail = "未能从文件中识别到任何答案"
        if recognition_errors:
            error_detail += f"。识别错误: {'; '.join(recognition_errors)}"
        raise WorkflowError(422, "no_answers_recognized", error_detail)
    
    # 应用答案到题目（使用独立 session 进行写操作）
    with SessionLocal() as apply_session:
        # 重新验证文档并锁定
        from ..workflow.guards import ensure_draft
        document = ensure_draft(apply_session, document_id, expected_revision=expected_revision)
        result = apply_standard_answers(apply_session, document_id, all_answers, admin.id)
        apply_session.commit()
    
    return StandardAnswerResultOut(
        total_recognized=result.total_recognized,
        total_matched=result.total_matched,
        total_locked=result.total_locked,
        matches=[
            StandardAnswerMatchOut(
                problem_id=m.problem_id,
                problem_number=m.problem_number,
                matched=m.matched,
                answer=m.answer,
                source_number=m.source_number,
                locked=m.locked,
                error=m.error,
            )
            for m in result.matches
        ],
        unmatched_count=len(result.unmatched_answers),
        errors=result.errors,
    )

