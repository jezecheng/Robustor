"""试卷去手写：保守策略，只擦除彩色笔迹。

问题：数学试卷包含大量几何图形（线段、虚线、顶点标注），这些元素与手写笔迹
在形态上难以区分。激进的算法会误删图形，影响题目理解。

保守策略：
1. 只擦除明确的彩色笔迹（蓝色/红色作答、批改）
2. 不处理黑色内容，避免误删印刷图形
3. 如果传入了 handwriting_regions，则只在指定区域内擦除

这样可能会保留部分手写内容，但不会破坏题目图形，用户可以在截图时避开手写区域。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np


@dataclass
class CleanStats:
    total: int = 0
    removed: int = 0
    skipped: int = 0
    filled: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "total": self.total,
            "removed": self.removed,
            "skipped": self.skipped,
            "filled": self.filled,
        }


def clean_page(
    image_path: str | Path,
    regions: list[dict[str, Any]] | None = None,
    protect_boxes: list[list[float]] | None = None,
) -> tuple[np.ndarray, CleanStats]:
    """清理页面手写痕迹（保守策略：只擦除彩色笔迹）
    
    Args:
        image_path: 原始图片路径
        regions: VLM 检测到的手写区域（暂不使用，保留接口）
        protect_boxes: 需要保护的区域（暂不使用，保留接口）
    
    Returns:
        (cleaned_image, stats)
    """
    image = cv2.imread(str(image_path))
    if image is None:
        raise ValueError(f"无法读取页面图片：{image_path}")
    
    height, width = image.shape[:2]
    
    # 只检测和擦除彩色笔迹（蓝色/红色）
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    
    # 蓝色笔迹：H 在 90-130 范围
    blue_mask = (
        (hsv[:, :, 0] >= 90) & (hsv[:, :, 0] <= 130) &  # 蓝色色相
        (hsv[:, :, 1] > 50) &  # 足够饱和
        (hsv[:, :, 2] > 30) & (hsv[:, :, 2] < 240)  # 不是纯黑或纯白
    ).astype(np.uint8) * 255
    
    # 红色笔迹：H 在 0-15 或 160-180 范围
    red_mask = (
        ((hsv[:, :, 0] <= 15) | (hsv[:, :, 0] >= 160)) &  # 红色色相
        (hsv[:, :, 1] > 50) &  # 足够饱和
        (hsv[:, :, 2] > 30) & (hsv[:, :, 2] < 240)  # 不是纯黑或纯白
    ).astype(np.uint8) * 255
    
    # 合并彩色笔迹 mask
    mask = np.maximum(blue_mask, red_mask)
    
    stats = CleanStats(total=len(regions or []))
    
    # 统计（如果提供了 regions）
    for region in regions or []:
        bbox = region.get("bbox") if isinstance(region, dict) else None
        if not isinstance(bbox, list) or len(bbox) != 4:
            continue
        x, y, w, h = (float(v) for v in bbox)
        x1 = int(max(0.0, x) * width)
        y1 = int(max(0.0, y) * height)
        x2 = int(min(1.0, x + w) * width)
        y2 = int(min(1.0, y + h) * height)
        if int(mask[y1:y2, x1:x2].sum()) > 0:
            stats.removed += 1
        else:
            stats.skipped += 1
    
    # 只有检测到彩色笔迹才进行修复
    colored_pixels = int(mask.sum())
    if colored_pixels > 1000:  # 至少有一定量的彩色像素才处理
        # 膨胀 mask 以覆盖笔迹边缘
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        mask = cv2.dilate(mask, kernel, iterations=1)
        # 用周围颜色填充
        image = cv2.inpaint(image, mask, 3, cv2.INPAINT_TELEA)
        stats.filled = colored_pixels // 255
    
    return image, stats


def save_clean_page(
    image_path: str | Path,
    output_path: str | Path,
    regions: list[dict[str, Any]] | None = None,
    protect_boxes: list[list[float]] | None = None,
) -> CleanStats:
    cleaned, stats = clean_page(image_path, regions, protect_boxes)
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(output_path), cleaned, [int(cv2.IMWRITE_JPEG_QUALITY), 90])
    return stats
