"""Extract 阶段：VLM 提取。

使用视觉语言模型从图像中提取题目结构和内容。
调用 exam/vlm.py 的 ExamVLM，使用学科对应的 prompt profile。

并发策略：
- 所有学科统一并发提取所有页面
- 提取完成后按顺序合并，根据语义判断跨页续题
- 跨页判定基于题号、section、内容特征，不依赖提取时的上下文
- **全局去重合并**：最后再按 (section, number) 做一次全局归并，
  即使 VLM 没写 (续下页) 标记，同一题号跨页出现也会被强制合并。
"""

from __future__ import annotations

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from .base import StageContext, StageResult, ok_result, fail_result
from ..checkpoints import read_checkpoint, write_checkpoint
from ..control import StageAborted
from ..payload import update_meta
from ..structure import extraction_identity
from ..execution import WorkerExecution, capture_request, captured_fields
from ..continuation import continuation_flags, join_fragments

# 并发提取的最大线程数（可通过环境变量配置）
MAX_EXTRACT_WORKERS = int(os.environ.get("RB_EXTRACT_WORKERS", "4"))

# --------------------------------------------------------------------- 题号 / section 归一化

# 汉字数字 → 阿拉伯数字映射
_HAN_DIGITS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}

# 匹配汉字/数字题号前缀："一、" "1、" "1." "(1)" "①" 等
_NUMBER_PREFIX_RE = re.compile(r"^\s*[（(]?\s*([\d一二三四五六七八九十]+)\s*[）)]?[.、．\]\)\s]*")

# 匹配汉字前缀（"一、填空题" → "填空题"）和章节前缀（"第三章 声现象" → "声现象"）
_SECTION_HAN_PREFIX_RE = re.compile(r"^(?:[一二三四五六七八九十]+[、.．]\s*|第[一二三四五六七八九十\d]+[章单元节]\s*)")

# 纯题型名称白名单：遇到这些值说明 section 是空的（物理不需要）
_SECTION_TYPE_NAMES = frozenset([
    "选择题", "单选题", "多选题", "单项选择题", "多项选择题",
    "填空题", "填空",
    "实验题", "实验探究题", "实验与探究", "探究题",
    "计算题", "计算与解答", "解答题",
    "作图题", "画图题",
    "综合题", "综合应用题", "应用题", "提高题", "拓展题", "选做题",
    "简答题", "论述题", "证明题", "分析题",
    "阅读题", "阅读与理解", "对话题", "短文题", "完形填空",
    "单项选择", "多项选择",
])


def _normalize_number(raw: str) -> str:
    """把 number 归一化为纯阿拉伯数字。

    处理情况：
      "1"         → "1"
      "(1)"       → "1"
      "一"        → "1"
      "一、1"      → "1"          # 大题前缀 + 实际题号
      "2 (3)"      → "2"          # 只取第一个编号
      "第3题"      → "3"
      "A"         → "A"           # 保留字母（选做题等）
    """
    s = (raw or "").strip()
    # 匹配第一个数字串（阿拉伯数字优先）
    m = re.search(r"(\d+)", s)
    if m:
        return m.group(1)
    # 汉字数字
    m = re.search(r"[一二三四五六七八九十]+", s)
    if m:
        token = m.group(0)
        if token == "十":
            return "10"
        if len(token) == 1 and token in _HAN_DIGITS:
            return str(_HAN_DIGITS[token])
        # "十一""十二"等复合汉字
        try:
            from ._han_num import han_to_int
            return str(han_to_int(token))
        except Exception:
            return token
    return s or raw


def _normalize_section(section: str) -> str:
    """清理 section 中的汉字前缀和题型分类。

    "一、选择题"      → ""   （纯题型分类，清空）
    "二、填空题"      → ""
    "第三章 运动学"    → "运动学"
    "化学·选择题"     → ""
    "1. 声现象"       → "声现象"
    """
    s = (section or "").strip()
    if not s:
        return ""
    # 去掉汉字前缀
    s = _SECTION_HAN_PREFIX_RE.sub("", s)
    # 去掉阿拉伯数字前缀："1. 声现象" → "声现象"
    s = re.sub(r"^\s*\d+[、.．]\s*", "", s)
    # 如果剩下的是纯题型名称，清空
    stripped = re.sub(r"\s+", "", s)
    if stripped and stripped in _SECTION_TYPE_NAMES:
        return ""
    return s.strip()


# --------------------------------------------------------------------- 全局去重合并

def _flatten_problems(extracted_pages: list[dict[str, Any]]) -> list[tuple[int, int, dict[str, Any]]]:
    """把 extracted_pages 所有页的题目拍平成 (page_index, slot, problem) 列表。"""
    result: list[tuple[int, int, dict[str, Any]]] = []
    for page in extracted_pages:
        pi = page.get("global_index", 0)
        for slot, prob in enumerate(page.get("problems", []), start=1):
            result.append((pi, slot, prob))
    return result


def _global_dedupe_and_merge(
    extracted_pages: list[dict[str, Any]],
    ctx: StageContext,
) -> list[dict[str, Any]]:
    """全局去重合并：把同一 (section, number) 的题目（无论是否有续页标记）强制合并。

    规则：
      - 按归一化后的 section 和 number 分组
      - 同组按 (page_index, slot) 排序后 join_fragments
      - 第一页保留合并后的完整结果；后续页中同号题目标记为 _merged_away
      - 如果只有一道题，原样不动
    """
    flat = _flatten_problems(extracted_pages)
    if not flat:
        return extracted_pages

    # 分组：用归一化后的 (section, number) 作为 key
    groups: dict[tuple[str, str], list[tuple[int, int, dict[str, Any]]]] = {}
    for pi, slot, prob in flat:
        section_n = _normalize_section(str(prob.get("section") or ""))
        number_n = _normalize_number(str(prob.get("number") or ""))
        if not number_n:
            continue
        key = (section_n, number_n)
        groups.setdefault(key, []).append((pi, slot, prob))

    merged_count = 0
    # 对每组做去重合并
    for key, items in groups.items():
        if len(items) < 2:
            continue
        # 按 (page_index, slot) 排序
        items.sort(key=lambda x: (x[0], x[1]))
        ctx.reporter(
            f"跨页合并：section={key[0] or '(空)'} number={key[1]} 共 {len(items)} 份", "info"
        )
        # 第一份作为 base，后续依次 join
        base = items[0][2]
        for _, _, extra in items[1:]:
            base = join_fragments(base, extra, page=extra.get("page_index") or items[0][0])
            merged_count += 1
            # 标记后续的为已合并，稍后从各自 page.problems 中移除
            extra["_merged_away"] = True
        # 把合并后的 base 写回第一个
        items[0][2].update(base)
        items[0][2]["_merged_source_count"] = len(items)

    # 重写 extracted_pages：从每页 problems 里移除被合并掉的
    for page in extracted_pages:
        before = len(page.get("problems", []))
        page["problems"] = [p for p in page.get("problems", []) if not p.get("_merged_away")]
        after = len(page["problems"])
        if before != after:
            ctx.reporter(f"第 {page.get('global_index')} 页：移除 {before - after} 条重复题目", "info")

    if merged_count:
        ctx.reporter(f"全局去重合并完成：共合并 {merged_count} 处跨页/重复题目", "info")

    return extracted_pages


def _extract_problems_from_page(
    vlm: Any,
    profile: dict[str, Any],
    page_data: bytes,
    page_index: int,
    page_count: int,
) -> dict[str, Any]:
    """使用 VLM 从单页提取题目。
    
    注意：不再传递 previous_context，每页独立提取。
    跨页续题在后处理阶段根据语义判断。
    
    Returns:
        VLM 返回的原始 payload，包含 problems 列表等
    """
    template = profile["extract_user"]
    variables = {"page_no": page_index, "page_count": page_count}
    # 英语的 previous_context 传空，让每页独立提取
    if profile.get("key") == "english":
        variables["previous_context"] = "[]"
    return vlm.complete_json(
        profile["extract_system"],
        template.substitute(**variables),
        scene="exam_extract",
        images=[("image/png", page_data)],
    )


def _extract_single_page(
    ctx: StageContext,
    idx: int,
    page_info: dict[str, Any],
    profile: dict[str, Any],
    total_pages: int,
    vlm_factory: Any,
) -> dict[str, Any]:
    """提取单页的题目（可在线程中执行）。
    
    Returns:
        {
            "global_index": int,
            "page_index": int,
            "file_name": str,
            "payload": dict | None,
            "problems_raw": list,  # 原始题目列表，待后续处理
            "error": str | None,
            "reused": bool,
        }
    """
    page_data = page_info.get("cleaned_data") or page_info.get("data")
    file_name = page_info.get("file_name", "")
    page_index = page_info.get("page_index", idx)
    
    result = {
        "global_index": idx,
        "page_index": page_index,
        "file_name": file_name,
        "payload": None,
        "problems_raw": [],
        "error": None,
        "reused": False,
    }
    
    if not page_data:
        result["error"] = "页面数据为空"
        return result
    
    try:
        # 检查缓存
        cached = read_checkpoint(ctx.job_id, f"extract-{idx}")
        if cached.get("status") == "succeeded" and isinstance(cached.get("payload"), dict):
            result["payload"] = cached["payload"]
            result["reused"] = True
        else:
            # 创建 VLM 实例并调用
            vlm = vlm_factory()
            with capture_request(ctx) as attempts:
                result["payload"] = _extract_problems_from_page(
                    vlm, profile, page_data, idx, total_pages
                )
            # 保存检查点
            write_checkpoint(ctx.job_id, f"extract-{idx}", {
                "status": "succeeded", "payload": result["payload"],
                "operation_id": ctx.meta.get("operation_id"),
                "run_id": ctx.meta.get("run_id"),
                **captured_fields(attempts),
            })
        
        # 解析 problems 列表
        payload = result["payload"]
        if isinstance(payload, dict):
            if isinstance(payload.get("problems"), list):
                result["problems_raw"] = payload["problems"]
            else:
                # 兜底：在 payload 的任意 dict 值里找第一个 list
                for value in payload.values():
                    if isinstance(value, list):
                        result["problems_raw"] = value
                        break
                        
    except StageAborted:
        raise
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {str(exc)[:100]}"
        # 不覆盖已成功的缓存
        if read_checkpoint(ctx.job_id, f"extract-{idx}").get("status") != "succeeded":
            write_checkpoint(ctx.job_id, f"extract-{idx}", {"status": "failed", "error_code": type(exc).__name__})
    
    return result


class ExtractStage:
    """VLM 提取阶段。"""
    name = "extract"

    def run(self, ctx: StageContext) -> StageResult:
        """执行 VLM 提取。
        
        所有学科统一并发提取，提取完成后按顺序合并处理跨页续题。
        跨页判定基于语义特征（题号、section、continues/continued 标记、内容特征）。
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

        # VLM 工厂函数（延迟创建，每个线程独立实例）
        def vlm_factory():
            return ExamVLM(ctx.session, usage_session=ctx.session, job_id=ctx.job_id,
                          document_id=ctx.document_id, run_id=ctx.meta.get("run_id"),
                          operation_id=ctx.meta.get("operation_id"))

        # 统一使用并发提取
        worker_count = min(MAX_EXTRACT_WORKERS, len(page_images))
        ctx.reporter(f"使用 {worker_count} 线程并发提取 {len(page_images)} 页", "info")
        raw_results = self._extract_concurrent(ctx, page_images, profile, vlm_factory)

        # 按顺序处理提取结果，合并跨页题目
        return self._process_results(ctx, raw_results, page_images)

    def _extract_concurrent(
        self,
        ctx: StageContext,
        page_images: list[dict[str, Any]],
        profile: dict[str, Any],
        vlm_factory: Any,
    ) -> list[dict[str, Any]]:
        """并发提取所有页面。"""
        results: list[dict[str, Any] | None] = [None] * len(page_images)
        
        def extract_page(idx: int, page_info: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            # 每个线程内检查取消
            ctx.check_cancelled()
            result = _extract_single_page(
                ctx, idx, page_info, profile, len(page_images), vlm_factory
            )
            return idx, result
        
        worker_count = min(MAX_EXTRACT_WORKERS, len(page_images))
        
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            # 提交所有任务
            futures = {
                executor.submit(extract_page, idx, page_info): idx
                for idx, page_info in enumerate(page_images, start=1)
            }
            
            # 收集结果
            for future in as_completed(futures):
                ctx.check_cancelled()
                try:
                    idx, result = future.result()
                    results[idx - 1] = result
                    
                    # 报告单页完成
                    status = "复用缓存" if result["reused"] else ("失败" if result["error"] else "完成")
                    ctx.reporter(f"第 {idx}/{len(page_images)} 页提取{status}", "info")
                    
                    # 报告整体进度
                    if isinstance(ctx.reporter, WorkerExecution):
                        succeeded = sum(1 for r in results if r and not r["error"] and not r["reused"])
                        failed = sum(1 for r in results if r and r["error"])
                        reused = sum(1 for r in results if r and r["reused"])
                        ctx.reporter.progress(total_units=len(page_images), succeeded_units=succeeded,
                                              failed_units=failed, skipped_units=reused, unit_type="page")
                except StageAborted:
                    # 取消所有未完成的任务
                    for f in futures:
                        f.cancel()
                    raise
                except Exception as exc:
                    idx = futures[future]
                    results[idx - 1] = {
                        "global_index": idx,
                        "page_index": page_images[idx - 1].get("page_index", idx),
                        "file_name": page_images[idx - 1].get("file_name", ""),
                        "payload": None,
                        "problems_raw": [],
                        "error": f"{type(exc).__name__}: {str(exc)[:100]}",
                        "reused": False,
                    }
        
        return [r for r in results if r is not None]

    def _process_results(
        self,
        ctx: StageContext,
        raw_results: list[dict[str, Any]],
        page_images: list[dict[str, Any]],
    ) -> StageResult:
        """处理提取结果，构建最终的 extracted_pages。"""
        extracted_pages: list[dict[str, Any]] = []
        total_problems = 0
        pages_processed = 0
        pages_reused = 0
        pages_failed = 0
        warnings: list[str] = []
        
        # 用于跨页题目合并的状态
        continuing: dict[tuple[str, str, str], dict[str, Any]] = {}
        continuing_sources: dict[tuple[str, str, str], tuple[str, str]] = {}
        
        # 按页面顺序处理（确保跨页合并正确）
        for result in sorted(raw_results, key=lambda r: r["global_index"]):
            idx = result["global_index"]
            
            if result["error"]:
                pages_failed += 1
                warnings.append(f"第 {idx} 页提取失败，可单独重试此页")
                ctx.reporter(f"第 {idx} 页提取失败：{result['error']}", "warn")
                extracted_pages.append({
                    "global_index": idx,
                    "page_index": result["page_index"],
                    "file_name": result["file_name"],
                    "error": "本页提取失败，可单独重试",
                    "problems": [],
                })
                continue
            
            if result["reused"]:
                pages_reused += 1
                ctx.reporter(f"复用第 {idx} 页已保存的成功响应，不再次调用模型", "info")
            
            pages_processed += 1
            
            # 解析题目
            problems: list[dict[str, Any]] = []
            skipped_no_number = 0
            
            for slot, raw in enumerate(result["problems_raw"], start=1):
                if not isinstance(raw, dict):
                    skipped_no_number += 1
                    continue
                number_raw = str(raw.get("number") or "").strip()
                if not number_raw:
                    skipped_no_number += 1
                    continue
                # 归一化：题号只保留阿拉伯数字；section 清理汉字前缀和题型分类
                number = _normalize_number(number_raw)
                section = _normalize_section(str(raw.get("section") or ""))

                stem = str(raw.get("stem") or raw.get("stem_latex") or "")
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
                    "raw": raw,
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
                "page_index": result["page_index"],
                "file_name": result["file_name"],
                "payload": result["payload"],
                "problems": problems,
            })

            total_problems = sum(len(page.get("problems", [])) for page in extracted_pages)
            
            ctx.reporter(
                f"第 {idx} 页提取完成：{len(problems)} 道题目"
                + (f"（跳过 {skipped_no_number} 条无 number 记录）" if skipped_no_number else ""),
                "info"
            )
            
            update_meta(ctx.job_id, {"extracted_pages": extracted_pages, "total_problems": total_problems})

        # ===== 全局去重合并 =====
        # 前面已按页做了基于 continuation flag 的初步合并；
        # 现在再按归一化的 (section, number) 强制归并，即使 VLM 没写续页标记也能跨页合并。
        ctx.reporter("执行全局去重合并（按题号归一化）...", "info")
        extracted_pages = _global_dedupe_and_merge(extracted_pages, ctx)
        total_problems = sum(len(page.get("problems", [])) for page in extracted_pages)

        # 保存最终结果
        ctx.meta["extracted_pages"] = extracted_pages
        ctx.meta["total_problems"] = total_problems

        ctx.reporter(
            f"VLM 提取完成：{pages_processed} 页（复用 {pages_reused}），共 {total_problems} 道题目",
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
