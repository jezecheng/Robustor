"""Clean 阶段：去手写。

调用 exam/cleaner.py 移除扫描图像中的手写内容，保留印刷文字和图形。
使用保守策略：只擦除彩色笔迹（蓝色/红色），避免误删印刷图形。
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from .base import StageContext, StageResult, ok_result
from ..checkpoints import read_checkpoint, write_checkpoint
from ..payload import atomic_bytes, data_path


def _clean_page_data(page_data: bytes) -> tuple[bytes, dict[str, int]]:
    """清理单页图片的手写内容。
    
    Args:
        page_data: PNG 格式的页面图片数据
        
    Returns:
        (cleaned_data, stats_dict)
    """
    import cv2
    
    from ...exam.cleaner import clean_page
    from ..payload import DATA_DIR

    # 写入临时文件
    work_dir = DATA_DIR / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".png", dir=work_dir, delete=False) as tmp:
        tmp.write(page_data)
        tmp_path = tmp.name

    try:
        # 调用 cleaner 清理（不传 regions，使用纯算法检测）
        cleaned_image, clean_stats = clean_page(tmp_path, regions=None, protect_boxes=None)
        
        # 编码为 PNG
        _, cleaned_bytes = cv2.imencode(".png", cleaned_image)
        return cleaned_bytes.tobytes(), clean_stats.as_dict()
    finally:
        Path(tmp_path).unlink(missing_ok=True)


class CleanStage:
    """去手写阶段。"""
    name = "clean"

    def run(self, ctx: StageContext) -> StageResult:
        """执行去手写处理。
        
        遍历 ctx.meta["page_images"]，对每页进行手写清理，
        原 data/image_path 不变；清理图单独保存并供提取使用。
        """
        ctx.reporter("去除手写内容...", "info")
        ctx.check_cancelled()

        page_images: list[dict[str, Any]] = ctx.meta.get("page_images", [])
        if not page_images:
            ctx.reporter("没有页面需要清理", "info")
            return ok_result(pages_cleaned=0, ink_removed=0)

        clean_stats_list: list[dict[str, Any]] = []
        total_removed = 0
        total_filled = 0
        pages_cleaned = 0
        warnings: list[str] = []

        for idx, page_info in enumerate(page_images, start=1):
            ctx.check_cancelled()
            page_data = page_info.get("data")
            if not page_data:
                continue

            file_name = page_info.get("file_name", "")
            page_index = page_info.get("page_index", idx)
            ctx.reporter(f"清理第 {idx}/{len(page_images)} 页：{file_name} p{page_index}", "info")

            try:
                checkpoint = read_checkpoint(ctx.job_id, f"clean-{idx}")
                relative = checkpoint.get("cleaned_image_path")
                if relative and data_path(relative).is_file():
                    cleaned_data = data_path(relative).read_bytes()
                    stats = checkpoint.get("stats") or {}
                else:
                    cleaned_data, stats = _clean_page_data(page_data)
                    original_path = page_info.get("image_path") or f"jobs/{ctx.job_id}/pages/p{idx}.png"
                    relative = str(Path(original_path).parent / "cleaned" / Path(original_path).name)
                    atomic_bytes(data_path(relative), cleaned_data)
                    write_checkpoint(ctx.job_id, f"clean-{idx}", {"cleaned_image_path": relative, "stats": stats})
                
                # 更新页面数据
                page_info["cleaned_data"] = cleaned_data
                page_info["cleaned_image_path"] = relative
                page_info["original_data"] = page_data
                
                # 记录统计
                clean_stats_list.append({
                    "page": idx,
                    "file_name": file_name,
                    "page_index": page_index,
                    **stats,
                })
                
                total_removed += stats.get("removed", 0)
                total_filled += stats.get("filled", 0)
                pages_cleaned += 1
                
                if stats.get("filled", 0) > 0:
                    ctx.reporter(
                        f"第 {idx} 页清理完成：擦除 {stats.get('filled', 0)} 处彩色笔迹",
                        "info"
                    )
            except Exception as exc:
                # 清理失败不阻塞流程，使用原图继续
                warnings.append(f"第 {idx} 页清理失败：{exc}")
                ctx.reporter(f"第 {idx} 页清理失败，使用原图：{exc}", "warn")
                clean_stats_list.append({
                    "page": idx,
                    "file_name": file_name,
                    "page_index": page_index,
                    "error": str(exc),
                })

        # 保存统计信息
        ctx.meta["clean_stats"] = clean_stats_list

        ctx.reporter(
            f"去手写完成：{pages_cleaned} 页，共擦除 {total_filled} 处彩色笔迹",
            "info"
        )

        result = ok_result(
            pages_cleaned=pages_cleaned,
            ink_removed=total_removed,
            ink_filled=total_filled,
        )
        if warnings:
            return StageResult(ok=True, warnings=warnings, stats=result.stats)
        return result
