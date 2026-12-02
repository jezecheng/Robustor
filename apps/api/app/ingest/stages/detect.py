"""Detect 阶段：科目识别。

自动识别文档的学科类型（math/physics/english）。
优先使用文件名强信号，然后使用 VLM 分析首页内容。
"""

from __future__ import annotations

from typing import Any

from .base import StageContext, StageResult, ok_result, fail_result
from ..control import StageAborted
from ..execution import capture_request, captured_fields
from ..checkpoints import read_checkpoint, write_checkpoint

# 文件名中的学科提示词
_FILENAME_SUBJECT_HINTS: tuple[tuple[str, str], ...] = (
    ("英语", "english"),
    ("english", "english"),
    ("物理", "physics"),
    ("physics", "physics"),
    ("数学", "math"),
    ("math", "math"),
)


def _subject_from_source_name(name: str) -> str:
    """从文件名里抓科目强信号（如"英语10月月考.pdf"）。"""
    text = (name or "").lower()
    for key, subject in _FILENAME_SUBJECT_HINTS:
        if key in text:
            return subject
    return ""


def _detect_subject_from_pages(
    ctx: StageContext,
    pages: list[dict[str, Any]],
    source_name: str,
) -> tuple[str, float, str]:
    """使用 VLM 识别科目。
    
    Returns:
        (subject, confidence, reason)
    """
    from ...exam.prompts import (
        SUBJECT_PROFILES,
        detect_subject_system,
        detect_subject_user,
        get_profile,
        unsupported_subject_message,
    )
    from ...exam.vlm import ExamVLM

    # 1. 文件名命中直接判定
    hint = _subject_from_source_name(source_name)
    if hint in SUBJECT_PROFILES:
        label = get_profile(hint)["label"]
        return hint, 1.0, f"根据文件名识别为：{label}"

    if not pages:
        return "math", 0.5, "无页面可识别，默认使用数学"

    # 2. VLM 识别前 3 页
    vlm = None

    errors: list[str] = []
    for idx, page in enumerate(pages[:3]):
        page_data = page.get("data")
        if not page_data:
            continue

        try:
            cached = read_checkpoint(ctx.job_id, f"detect-{idx + 1}")
            if cached.get("status") == "succeeded":
                payload = cached["payload"]
            else:
                if vlm is None:
                    vlm = ExamVLM(ctx.session, usage_session=ctx.session, job_id=ctx.job_id,
                                  document_id=ctx.document_id, run_id=ctx.meta.get("run_id"),
                                  operation_id=ctx.meta.get("operation_id"))
                with capture_request(ctx) as attempts:
                    payload = vlm.complete_json(
                        detect_subject_system(), detect_subject_user(), scene="subject_detect",
                        images=[("image/png", page_data)],
                    )
                write_checkpoint(ctx.job_id, f"detect-{idx + 1}", {"status": "succeeded", "payload": payload,
                                 "run_id": ctx.meta.get("run_id"), **captured_fields(attempts)})
            ctx.check_cancelled()
        except StageAborted:
            raise
        except Exception as e:
            ctx.check_cancelled()
            errors.append(f"第{idx + 1}页识别失败({e})")
            continue

        if not isinstance(payload, dict):
            errors.append(f"第{idx + 1}页识别结果异常")
            continue

        subject = str(payload.get("subject") or "").strip().lower()
        if subject in SUBJECT_PROFILES:
            label = get_profile(subject)["label"]
            return subject, 0.95, f"VLM 识别为：{label}"
        
        if subject:
            # 明确识别出暂未接入的科目时拒绝
            raise ValueError(unsupported_subject_message(subject))

    detail = "；".join(errors) if errors else "模型未返回明确科目"
    return "math", 0.5, f"{detail}，默认使用数学"


class DetectStage:
    """科目识别阶段。"""
    name = "detect"

    def run(self, ctx: StageContext) -> StageResult:
        """执行科目识别。
        
        如果 meta 中已指定 subject，跳过识别；
        否则使用文件名或 VLM 分析首页内容识别科目。
        结果保存到 ctx.meta["subject"]。
        """
        # 如果已指定科目，直接使用
        subject = ctx.meta.get("subject")
        if subject:
            ctx.reporter(f"已指定科目：{subject}", "info")
            ctx.meta["subject"] = subject
            return ok_result(subject=subject, detected=False, confidence=1.0, reason="用户指定")

        ctx.check_cancelled()
        ctx.reporter("正在识别科目...", "info")

        # 获取渲染后的页面
        page_images = ctx.meta.get("page_images", [])
        
        # 获取源文件名（用于文件名识别）
        source_name = ""
        if ctx.files:
            source_name = ctx.files[0].get("name", "")

        try:
            subject, confidence, reason = _detect_subject_from_pages(ctx, page_images, source_name)
            ctx.meta["subject"] = subject
            ctx.reporter(f"识别科目：{subject}（{reason}）", "info")
            return ok_result(
                subject=subject,
                detected=True,
                confidence=confidence,
                reason=reason,
            )
        except ValueError as exc:
            # 不支持的科目
            return fail_result(str(exc), subject="", detected=True, confidence=0.0)
        except StageAborted:
            raise
        except Exception as exc:
            # 识别失败，使用默认值
            ctx.meta["subject"] = "math"
            ctx.reporter(f"科目识别失败，使用默认值 math：{exc}", "warn")
            return ok_result(
                subject="math",
                detected=True,
                confidence=0.3,
                reason=f"识别失败（{exc}），使用默认值",
            )
