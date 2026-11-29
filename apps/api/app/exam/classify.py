"""上传文件角色识别：判断每个文件是「试卷」还是「答题卡」。

用户把试卷和答题卡混在一起上传，由模型看首页扫描图给出类型；
识别失败（或模型返回非法类型）时按文件名兜底，保证任务能继续。
"""

from __future__ import annotations

import io
import logging
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image

from .importer import render_pdf_pages

logger = logging.getLogger(__name__)

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}

PREVIEW_SCALE = 1.4
PREVIEW_MAX_EDGE = 1400
CLASSIFY_TIMEOUT = 120.0

_ANSWER_HINTS = ("答题卡", "答题纸", "答题卷", "答卷", "作答", "answer", "scantron", "sheet")
_PAPER_HINTS = ("试卷", "试题", "原卷", "题目", "paper", "exam", "test")


def _guess_from_name(name: str) -> str:
    lowered = name.lower()
    if any(hint in lowered for hint in _ANSWER_HINTS):
        return "answer"
    if any(hint in lowered for hint in _PAPER_HINTS):
        return "paper"
    return "paper"


def _preview_image(name: str, data: bytes) -> bytes:
    """取文件首页做一张小图，避免把整份扫描件都传给模型。"""
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf":
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(data)
            tmp_name = tmp.name
        try:
            pages = render_pdf_pages(Path(tmp_name), scale=PREVIEW_SCALE, max_pages=1)
        finally:
            Path(tmp_name).unlink(missing_ok=True)
        if not pages:
            raise ValueError("PDF 没有可渲染的页面")
        raw = pages[0]
    else:
        raw = data

    image = Image.open(io.BytesIO(raw)).convert("RGB")
    longest = max(image.size)
    if longest > PREVIEW_MAX_EDGE:
        ratio = PREVIEW_MAX_EDGE / longest
        image = image.resize((max(1, int(image.width * ratio)), max(1, int(image.height * ratio))))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def classify_file(vlm: Any, profile: dict[str, Any], name: str, data: bytes) -> dict[str, Any]:
    """返回 {kind: paper|answer, confidence: float, reason: str, source: ai|name}。"""
    fallback = _guess_from_name(name)
    try:
        preview = _preview_image(name, data)
        payload = vlm.complete_json(
            profile["file_classify_system"],
            profile["file_classify_user"].substitute(file_name=name),
            scene="exam_file_classify",
            images=[("image/jpeg", preview)],
            timeout=CLASSIFY_TIMEOUT,
        )
    except Exception as exc:  # noqa: BLE001 - 单文件识别失败不影响整体任务
        logger.warning("classify failed for %s: %s", name, exc)
        return {
            "kind": fallback,
            "confidence": 0.0,
            "reason": f"识别失败，按文件名判断（{type(exc).__name__}）",
            "source": "name",
        }

    kind = str(payload.get("kind") or "").strip().lower()
    # 观察项优先：答题卡特征（涂卡格/考号格/得分栏）最可靠，其次才看是否有完整题干。
    bubble = payload.get("bubble_grid")
    printed = payload.get("printed_questions")
    answered = payload.get("answer_areas") or payload.get("answer_layout") or payload.get(
        "handwriting"
    )
    if bubble is True:
        kind = "answer"
    elif printed is True:
        kind = "paper"
    elif printed is False and answered:
        kind = "answer"
    if kind not in ("paper", "answer"):
        kind = fallback
        source = "name"
    else:
        source = "ai"
    try:
        confidence = float(payload.get("confidence") or 0)
    except (TypeError, ValueError):
        confidence = 0.0
    return {
        "kind": kind,
        "confidence": max(0.0, min(1.0, confidence)),
        "reason": str(payload.get("reason") or "").strip(),
        "source": source,
    }


def render_file_pages(name: str, data: bytes, *, scale: float) -> list[bytes]:
    """按角色倍率把文件渲染成页图片：试卷 2.2，答题卡 3.4（保留手写细节）。"""
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf":
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(data)
            tmp_name = tmp.name
        try:
            return render_pdf_pages(Path(tmp_name), scale=scale)
        finally:
            Path(tmp_name).unlink(missing_ok=True)
    return [data]
