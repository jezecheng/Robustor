"""Apply extracted source slots to the existing draft without replacing edits."""

from __future__ import annotations

from typing import Any

from .base import StageContext, StageResult, ok_result, fail_result


class DraftStage:
    """创建文档和题目阶段。"""
    name = "draft"

    def run(self, ctx: StageContext) -> StageResult:
        """执行数据库记录创建。
        
        根据 ctx.meta 中的提取结果创建：
        - Document 记录
        - Page 记录（保存页面图片）
        - Problem 记录（状态为 pending）
        
        更新 Job.document_id 关联。
        """
        import io
        from PIL import Image
        from ...models import Document, Job, Page, Problem, new_id
        from ..payload import atomic_bytes, data_path, save_source, update_meta
        from ..structure import content_stem, extracted_content, extraction_identity
        from ..transactions import serialize_writes
        from ...workflow import ensure_draft
        from ..execution import WorkerExecution, assert_run_current

        ctx.reporter("创建数据库记录...", "info")
        ctx.check_cancelled()

        # 获取上下文数据
        subject = ctx.meta.get("subject", "math")
        page_images: list[dict[str, Any]] = ctx.meta.get("page_images", [])
        extracted_pages: list[dict[str, Any]] = ctx.meta.get("extracted_pages", [])

        if not page_images:
            return fail_result("没有页面数据", document_created=False, problems_created=0)

        # 获取源文件名
        source_name = ""
        if ctx.files:
            source_name = ctx.files[0].get("name", "unknown")

        serialize_writes(ctx.session)
        document_id = ctx.document_id or ctx.meta.get("document_id")
        document = ctx.session.get(Document, document_id, populate_existing=True) if document_id else None
        created_document = document is None
        if document is None:
            document = Document(
                id=document_id or new_id(), subject=subject, source_name=source_name,
                page_count=len(page_images), publication_status="draft",
                import_mode=ctx.meta.get("mode") or "full",
                source_ingest_job_id=ctx.meta.get("source_job_id") or ctx.job_id,
            )
            ctx.session.add(document)
        else:
            document = ensure_draft(ctx.session, document.id)
        document_id = document.id
        document.page_count = max(document.page_count or 0, len(page_images))
        if not document.subject:
            document.subject = subject
        if not document.source_ingest_job_id:
            document.source_ingest_job_id = ctx.meta.get("source_job_id") or ctx.job_id
        if not document.original_file_path and len(ctx.files) == 1:
            document.original_file_path = save_source(document_id, source_name, ctx.files[0]["data"])

        # 更新 Job 关联
        job = ctx.session.get(Job, ctx.job_id)
        if job:
            job.document_id = document_id
            ctx.session.add(job)

        # 更新 meta 中的 document_id
        ctx.meta["document_id"] = document_id

        # 创建 Page 记录并保存图片
        pages_created = 0
        pages_existing = {page.idx: page for page in ctx.session.query(Page).filter(Page.document_id == document_id).populate_existing().all()}

        for page_info in page_images:
            ctx.check_cancelled()
            global_index = int(page_info.get("global_index") or page_info.get("page_index") or len(pages_existing) + 1)
            page_data = page_info.get("original_data") or page_info.get("data")
            if not page_data:
                continue

            page = pages_existing.get(global_index)
            if page is None:
                rel = page_info.get("image_path") or f"sources/documents/{document_id}/pages/p{global_index}.png"
                if not data_path(rel).exists():
                    atomic_bytes(data_path(rel), page_data)
                with Image.open(io.BytesIO(page_data)) as image:
                    width, height = image.size
                page = Page(id=new_id(), document_id=document_id, idx=global_index, image_path=rel,
                            width=width, height=height, rotation=0.0, status="ready")
                ctx.session.add(page)
                pages_existing[global_index] = page
                pages_created += 1
            # Original image_path and Page.id are immutable on retries.
            if not page.cleaned_image_path and page_info.get("cleaned_image_path"):
                page.cleaned_image_path = page_info["cleaned_image_path"]

        # 创建 Problem 记录
        problems_created = 0
        problem_records: list[dict[str, Any]] = []
        all_existing = ctx.session.query(Problem).filter(Problem.document_id == document_id).populate_existing().all()
        existing = {problem.source_key: problem for problem in all_existing if problem.source_key}
        next_order = max((problem.order_index for problem in all_existing), default=-1) + 1
        candidates = list(ctx.meta.get("draft_candidates") or [])

        for page_data in extracted_pages:
            page_index = page_data.get("global_index", 0)
            problems = page_data.get("problems", [])

            for slot, prob in enumerate(problems, start=1):
                ctx.check_cancelled()
                number = prob.get("number", "")
                section = prob.get("section", "")
                source_key, stable_id = extraction_identity(document_id, document.source_ingest_job_id, int(page_index or 1), slot)
                source_key = prob.get("source_key") or source_key
                stable_id = prob.get("problem_id") or stable_id
                content = extracted_content({**prob, "subject": subject}, source_key, int(page_index or 1))
                problem = existing.get(source_key)
                if problem is None:
                    stem = content_stem(content)
                    problem = Problem(
                        id=stable_id, document_id=document_id, subject=document.subject,
                        section=section, number=number, source_key=source_key,
                        order_index=next_order, stem_latex=stem, stem_text=stem,
                        content_json=content, status="draft", confirmed_content_revision=None,
                    )
                    next_order += 1
                    ctx.session.add(problem)
                    existing[source_key] = problem
                    problems_created += 1
                elif problem.content_json != content:
                    # Re-extraction/continuation is a candidate, never authority
                    # to delete a source slot or overwrite teacher changes.
                    candidate = {"problem_id": problem.id, "source_key": source_key, "content": content,
                                 "reason": "existing_source_preserved", "content_revision": problem.content_revision}
                    if candidate not in candidates:
                        candidates.append(candidate)
                prob["problem_id"], prob["source_key"] = problem.id, source_key

                problem_records.append({
                    "id": problem.id,
                    "problem_id": problem.id,
                    "source_key": source_key,
                    "expected_revision": problem.revision or 1,
                    "content_revision": problem.content_revision or 1,
                    "number": problem.number,
                    "section": problem.section,
                    "page_index": page_index,
                })

        # 保存创建的题目信息到 meta
        ctx.meta["problem_records"] = problem_records
        ctx.meta["draft_candidates"] = candidates

        # 提交事务
        ctx.check_cancelled()
        if isinstance(ctx.reporter, WorkerExecution):
            ctx.session.flush()
            assert_run_current(ctx.session, ctx.job_id, ctx.reporter.run_id)
        ctx.session.commit()
        update_meta(ctx.job_id, {"document_id": document_id, "problem_records": problem_records, "draft_candidates": candidates})

        ctx.reporter(
            f"记录创建完成：1 个文档，{pages_created} 页，{problems_created} 道题目",
            "info"
        )

        return ok_result(
            document_created=created_document,
            document_id=document_id,
            problems_created=problems_created,
            pages_created=pages_created,
            problems_retained=len(problem_records) - problems_created,
            candidate_count=len(candidates),
        )
