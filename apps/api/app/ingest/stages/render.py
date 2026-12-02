"""Render 阶段：PDF → PNG。

将上传的 PDF/图片文件渲染为 PNG 页面图像，保存到 data/media/pages/{document_id}/。
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from PIL import Image

from .base import StageContext, StageResult, ok_result, fail_result
from ..checkpoints import read_checkpoint, write_checkpoint
from ..payload import atomic_bytes, data_path

# 支持的图片格式
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}

# PDF 渲染倍率
PDF_RENDER_SCALE = 2.2


def _render_pdf_pages(pdf_path: str | Path | bytes, *, scale: float = PDF_RENDER_SCALE, max_pages: int | None = None) -> list[bytes]:
    """将 PDF 文件渲染为 PNG 页面图片列表。"""
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise RuntimeError("缺少 pypdfium2，请先执行：pip install pypdfium2") from exc

    pdf = pdfium.PdfDocument(pdf_path if isinstance(pdf_path, bytes) else str(pdf_path))
    pages: list[bytes] = []
    try:
        total = len(pdf) if max_pages is None else min(len(pdf), max_pages)
        for i in range(total):
            bitmap = pdf[i].render(scale=scale)
            image = bitmap.to_pil().convert("RGB")
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            pages.append(buffer.getvalue())
    finally:
        pdf.close()
    return pages


def _render_image(data: bytes) -> bytes:
    """将图片文件统一转换为 PNG 格式。"""
    image = Image.open(io.BytesIO(data)).convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _render_file(name: str, data: bytes, *, scale: float = PDF_RENDER_SCALE) -> list[bytes]:
    """根据文件类型渲染为页面图片列表。"""
    suffix = Path(name).suffix.lower()
    
    if suffix == ".pdf":
        return _render_pdf_pages(data, scale=scale)
    
    if suffix in IMAGE_SUFFIXES:
        return [_render_image(data)]
    
    raise ValueError(f"不支持的文件格式：{suffix}")


class RenderStage:
    """PDF/图片渲染阶段。"""
    name = "render"

    def run(self, ctx: StageContext) -> StageResult:
        """执行渲染。
        
        将所有文件渲染为 PNG 页面图片，存入 ctx.meta["page_images"]。
        每个元素格式：{"file_index": int, "page_index": int, "data": bytes}
        """
        ctx.reporter("渲染文件为图片...", "info")
        ctx.check_cancelled()

        all_pages: list[dict[str, Any]] = []
        file_count = 0
        errors: list[str] = []

        for file_idx, file_info in enumerate(ctx.files):
            file_name = file_info.get("name", f"file_{file_idx}")
            file_data = file_info.get("data")
            
            if not file_data:
                errors.append(f"文件 {file_name} 无数据")
                continue

            ctx.check_cancelled()
            ctx.reporter(f"渲染文件：{file_name}", "info")

            try:
                cached = read_checkpoint(ctx.job_id, f"render-{file_idx}")
                cached_pages = cached.get("pages") or []
                if cached_pages and all(data_path(entry["image_path"]).is_file() for entry in cached_pages):
                    for entry in cached_pages:
                        all_pages.append({**entry, "data": data_path(entry["image_path"]).read_bytes()})
                    file_count += 1
                    ctx.reporter(f"复用文件 {file_name} 的 {len(cached_pages)} 页原图", "info")
                    continue
                pages = _render_file(file_name, file_data)
                entries = []
                for page_idx, page_data in enumerate(pages, start=1):
                    global_index = len(all_pages) + 1
                    document_id = ctx.document_id or ctx.meta.get("document_id")
                    relative = (
                        f"sources/documents/{document_id}/pages/p{global_index}.png"
                        if document_id else
                        f"jobs/{ctx.job_id}/pages/p{global_index}.png"
                    )
                    atomic_bytes(data_path(relative), page_data)
                    entry = {
                        "file_index": file_idx,
                        "file_name": file_name,
                        "page_index": page_idx,
                        "global_index": global_index,
                        "image_path": relative,
                    }
                    entries.append(entry)
                    all_pages.append({**entry, "data": page_data})
                write_checkpoint(ctx.job_id, f"render-{file_idx}", {"pages": entries})
                file_count += 1
                ctx.reporter(f"文件 {file_name} 渲染完成：{len(pages)} 页", "info")
            except Exception as exc:
                errors.append(f"文件 {file_name} 渲染失败：{exc}")
                ctx.reporter(f"文件 {file_name} 渲染失败：{exc}", "warn")

        if not all_pages:
            return fail_result("没有成功渲染任何页面", file_count=0, page_count=0, errors=errors)

        # 保存到 meta 供后续阶段使用
        ctx.meta["page_images"] = all_pages
        ctx.reporter(f"渲染完成：{file_count} 个文件，共 {len(all_pages)} 页", "info")

        result = ok_result(
            file_count=file_count,
            page_count=len(all_pages),
        )
        if errors:
            return StageResult(ok=True, warnings=errors, stats=result.stats)
        return result
