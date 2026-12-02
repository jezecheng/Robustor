"""Extract 阶段：VLM 提取。

使用视觉语言模型从图像中提取题目结构和内容。
调用 exam/vlm.py 的 ExamVLM，使用学科对应的 prompt profile。
"""

from __future__ import annotations

import json
from typing import Any

from .base import StageContext, StageResult, ok_result, fail_result
from ..checkpoints import read_checkpoint, write_checkpoint
from ..control import StageAborted
from ..payload import update_meta
from ..structure import extraction_identity
from ..execution import WorkerExecution, capture_request, captured_fields
from ..continuation import continuation_flags, join_fragments


def _extract_problems_from_page(
    vlm: Any,
    profile: dict[str, Any],
    page_data: bytes,
    page_index: int,
    page_count: int,
    previous_context: str = "[]",
) -> dict[str, Any]:
    """使用 VLM 从单页提取题目。
    
    Returns:
        VLM 返回的原始 payload，包含 problems 列表等
    """
    template = profile["extract_user"]
    variables = {"page_no": page_index, "page_count": page_count}
    if profile.get("key") == "english":
        variables["previous_context"] = previous_context
    return vlm.complete_json(
        profile["extract_system"],
        template.substitute(**variables),
        scene="exam_extract",
        images=[("image/png", page_data)],
    )


class ExtractStage:
    """VLM 提取阶段。"""
    name = "extract"

    def run(self, ctx: StageContext) -> StageResult:
        """执行 VLM 提取。
        
        遍历 ctx.meta["page_images"]，对每页调用 VLM 提取题目结构。
        提取结果保存到 ctx.meta["extracted_pages"]，格式：
        [
            {
                "page_index": int,
                "file_name": str,
                "payload": dict,  # VLM 原始返回
                "problems": list[dict],  # 提取的题目列表
            },
            ...
        ]
        """
        from ...exam.prompts import get_profile
        from ...exam.vlm import ExamVLM

        ctx.reporter("VLM 提取题目结构...", "info")
        ctx.check_cancelled()

        # 获取学科配置
        subject = ctx.meta.get("subject", "math")
        try:
            profile = get_profile(subject)
        except ValueError as exc:
            return fail_result(str(exc), problems_found=0, pages_processed=0)

        # 获取页面图片
        page_images: list[dict[str, Any]] = ctx.meta.get("page_images", [])
        if not page_images:
            ctx.reporter("没有页面需要提取", "info")
            return ok_result(problems_found=0, pages_processed=0)

        # Instantiate only for uncached units: successful responses must be
        # reusable even if the current provider/key is no longer available.
        vlm = None

        extracted_pages: list[dict[str, Any]] = []
        total_problems = 0
        pages_processed = 0
        warnings: list[str] = []
        continuing: dict[tuple[str, str, str], dict[str, Any]] = {}
        continuing_sources: dict[tuple[str, str, str], tuple[str, str]] = {}
        pages_reused = 0
        pages_failed = 0

        for idx, page_info in enumerate(page_images, start=1):
            ctx.check_cancelled()
            page_data = page_info.get("cleaned_data") or page_info.get("data")
            if not page_data:
                continue

            file_name = page_info.get("file_name", "")
            page_index = page_info.get("page_index", idx)
            ctx.reporter(
                f"提取第 {idx}/{len(page_images)} 页：{file_name} p{page_index}",
                "info"
            )

            try:
                previous_context = json.dumps(
                    list(continuing.values()), ensure_ascii=False
                )
                cached = read_checkpoint(ctx.job_id, f"extract-{idx}")
                if cached.get("status") == "succeeded" and isinstance(cached.get("payload"), dict):
                    payload = cached["payload"]
                    pages_reused += 1
                    ctx.reporter(f"复用第 {idx} 页已保存的成功响应，不再次调用模型", "info")
                else:
                    if vlm is None:
                        vlm = ExamVLM(ctx.session, usage_session=ctx.session, job_id=ctx.job_id,
                                      document_id=ctx.document_id, run_id=ctx.meta.get("run_id"),
                                      operation_id=ctx.meta.get("operation_id"))
                    with capture_request(ctx) as attempts:
                        payload = _extract_problems_from_page(
                            vlm, profile, page_data, idx, len(page_images), previous_context
                        )
                    # Persist before any later cancellation/application step.
                    write_checkpoint(ctx.job_id, f"extract-{idx}", {
                        "status": "succeeded", "payload": payload,
                        "operation_id": ctx.meta.get("operation_id"),
                        "run_id": ctx.meta.get("run_id"),
                        **captured_fields(attempts),
                    })
                ctx.check_cancelled()

                # ---- 容错：尽可能从 payload 里挖出 problems 列表 ----
                problems_raw_list: list[Any] | None = None

                # 正常情况
                if isinstance(payload, dict) and isinstance(payload.get("problems"), list):
                    problems_raw_list = payload["problems"]

                # 兜底：在 payload 的任意 dict 值里找第一个 list（常见包装）
                if problems_raw_list is None and isinstance(payload, dict):
                    for value in payload.values():
                        if isinstance(value, list):
                            problems_raw_list = value
                            ctx.reporter(
                                f"第 {idx} 页 problems 不在 payload.problems，"
                                f"改用了嵌套 list，共 {len(problems_raw_list)} 条",
                                "warn",
                            )
                            break

                if problems_raw_list is None:
                    problems_raw_list = []

                ctx.reporter(
                    f"第 {idx} 页 VLM 返回 problems 原始条数：{len(problems_raw_list)}",
                    "info",
                )

                # 解析题目
                problems: list[dict[str, Any]] = []
                skipped_no_number = 0
                for slot, raw in enumerate(problems_raw_list, start=1):
                    if not isinstance(raw, dict):
                        skipped_no_number += 1
                        continue
                    number = str(raw.get("number") or "").strip()
                    if not number:
                        skipped_no_number += 1
                        continue

                    stem = str(raw.get("stem") or raw.get("stem_latex") or "")
                    section = str(raw.get("section") or "")
                    letter = str(raw.get("letter") or "").strip() or None
                    has_figure = bool(raw.get("has_figure"))
                    figure_desc = raw.get("figure_desc")
                    source_key, problem_id = extraction_identity(
                        ctx.document_id or str(ctx.meta.get("document_id") or ctx.job_id),
                        str(ctx.meta.get("source_job_id") or ctx.job_id), idx, slot,
                    )
                    continues, continued = continuation_flags(raw)
                    normalized = {**raw,
                        "source_key": source_key,
                        "problem_id": problem_id,
                        "number": number,
                        "section": section,
                        "letter": letter,
                        "title": str(raw.get("title") or "").strip() or None,
                        "stem": stem,
                        "options": raw.get("options") or [],
                        "sub_questions": [
                            question for question in (raw.get("parts") or raw.get("sub_questions") or [])
                            if isinstance(question, dict)
                        ],
                        "has_figure": has_figure,
                        "figure_desc": figure_desc,
                        "continues": continues,
                        "continued": continued,
                        "raw": raw,  # 保留原始数据
                    }

                    group_key = (section, letter or "", number)
                    previous_group = continuing.get(group_key)
                    if normalized["continued"] and previous_group:
                        if group_key in continuing_sources:
                            normalized["source_key"], normalized["problem_id"] = continuing_sources[group_key]
                        for earlier_page in extracted_pages:
                            earlier = next(
                                (
                                    item for item in earlier_page.get("problems", [])
                                    if item.get("source_key") == normalized["source_key"]
                                ),
                                None,
                            )
                            if earlier is not None:
                                normalized = join_fragments(earlier, normalized, page=idx)
                                earlier.update(normalized)
                                break
                    else:
                        problems.append(normalized)

                    if normalized["continues"]:
                        # English still receives the original extracted shape, not
                        # canonical IDs or a modified Prompt/template parameter.
                        context = dict(raw)
                        context["stem"] = normalized["stem"]
                        context["sub_questions"] = normalized["sub_questions"]
                        continuing[group_key] = context
                        continuing_sources[group_key] = (normalized["source_key"], normalized["problem_id"])
                    else:
                        continuing.pop(group_key, None)
                        continuing_sources.pop(group_key, None)

                extracted_pages.append({
                    "global_index": idx,
                    "page_index": page_index,
                    "file_name": file_name,
                    "payload": payload,
                    "problems": problems,
                })

                total_problems = sum(
                    len(page.get("problems", [])) for page in extracted_pages
                )
                pages_processed += 1
                ctx.reporter(
                    f"第 {idx} 页提取完成：{len(problems)} 道题目"
                    + (f"（跳过 {skipped_no_number} 条无 number 记录）"
                       if skipped_no_number else ""),
                    "info"
                )

            except StageAborted:
                raise
            except Exception as exc:
                ctx.check_cancelled()  # An audit/cancel guard is not a failed page retry.
                pages_failed += 1
                warnings.append(f"第 {idx} 页提取失败，可单独重试此页")
                ctx.reporter(f"第 {idx} 页提取失败，可单独重试；成功页面和原文件已保留", "warn")
                # Never replace a persisted successful provider response with a
                # later local application failure.
                if read_checkpoint(ctx.job_id, f"extract-{idx}").get("status") != "succeeded":
                    write_checkpoint(ctx.job_id, f"extract-{idx}", {"status": "failed", "error_code": type(exc).__name__})
                extracted_pages.append({
                    "global_index": idx,
                    "page_index": page_index,
                    "file_name": file_name,
                    "error": "本页提取失败，可单独重试",
                    "problems": [],
                })
            if isinstance(ctx.reporter, WorkerExecution):
                ctx.reporter.progress(total_units=len(page_images), succeeded_units=pages_processed - pages_reused,
                                      failed_units=pages_failed, skipped_units=pages_reused, unit_type="page")
            update_meta(ctx.job_id, {"extracted_pages": extracted_pages, "total_problems": total_problems})

        # 保存提取结果
        ctx.meta["extracted_pages"] = extracted_pages
        ctx.meta["total_problems"] = total_problems

        ctx.reporter(
            f"VLM 提取完成：{pages_processed} 页，共 {total_problems} 道题目",
            "info"
        )

        result = ok_result(
            problems_found=total_problems,
            pages_processed=pages_processed,
            pages_reused=pages_reused,
            pages_failed=pages_failed,
            pages_total=len(page_images),
        )
        if warnings:
            return StageResult(ok=True, warnings=warnings, stats=result.stats)
        return result
