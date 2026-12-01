"""Draft 阶段：创建 Document/Problem。

根据提取结果创建数据库记录：
- Document: 文档记录
- Page: 页面记录
- Problem: 题目记录（状态为 pending）
- 更新 Job 关联
"""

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
        from ...models import Document, Job, Page, Problem
        from ...storage import Storage
        from ..structure import flatten_problem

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

        storage = Storage()

        # 创建 Document
        document = Document(
            subject=subject,
            source_name=source_name,
            page_count=len(page_images),
            import_mode="full",
        )
        ctx.session.add(document)
        ctx.session.flush()
        document_id = document.id
        ctx.reporter(f"创建文档：{document_id}（{source_name}）", "info")

        # 更新 Job 关联
        job = ctx.session.get(Job, ctx.job_id)
        if job:
            job.document_id = document_id
            ctx.session.add(job)

        # 更新 meta 中的 document_id
        ctx.meta["document_id"] = document_id

        # 创建 Page 记录并保存图片
        pages_created = 0
        page_id_map: dict[int, str] = {}  # global_index -> page_id

        for page_info in page_images:
            ctx.check_cancelled()
            global_index = page_info.get("page_index", pages_created + 1)
            page_data = page_info.get("data")
            if not page_data:
                continue

            # 保存页面图片
            rel, width, height = storage.save_page(document_id, global_index, page_data)

            # 创建 Page 记录
            page = Page(
                document_id=document_id,
                idx=global_index,
                image_path=rel,
                width=width,
                height=height,
                rotation=0.0,
                status="ready",
            )
            ctx.session.add(page)
            ctx.session.flush()
            page_id_map[global_index] = page.id
            pages_created += 1

        ctx.reporter(f"创建页面记录：{pages_created} 页", "info")

        # 创建 Problem 记录
        problems_created = 0
        seen_numbers: set[tuple[str, str, str]] = set()
        problem_records: list[dict[str, Any]] = []

        for page_data in extracted_pages:
            page_index = page_data.get("global_index", 0)
            problems = page_data.get("problems", [])

            for prob in problems:
                number = prob.get("number", "")
                section = prob.get("section", "")
                letter = prob.get("letter") or ""
                stem = flatten_problem(prob) if subject == "english" else prob.get("stem", "")

                # 跨页续题在 extract 阶段已合并；以大题/字母组/题号去重。
                problem_key = (section, letter, number)
                if problem_key in seen_numbers:
                    continue
                seen_numbers.add(problem_key)

                problem = Problem(
                    document_id=document_id,
                    subject=subject,
                    section=section,
                    number=number,
                    stem_latex=stem,
                    stem_text=stem,
                    status="pending",  # 待审核状态
                )
                ctx.session.add(problem)
                ctx.session.flush()
                problems_created += 1

                problem_records.append({
                    "id": problem.id,
                    "number": number,
                    "section": section,
                    "page_index": page_index,
                })

        # 保存创建的题目信息到 meta
        ctx.meta["problem_records"] = problem_records

        # 提交事务
        ctx.session.commit()

        ctx.reporter(
            f"记录创建完成：1 个文档，{pages_created} 页，{problems_created} 道题目",
            "info"
        )

        return ok_result(
            document_created=True,
            document_id=document_id,
            problems_created=problems_created,
            pages_created=pages_created,
        )
