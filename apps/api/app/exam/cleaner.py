"""试卷去手写：基于版面行结构的手写擦除。

思路：印刷正文是高度一致、成行排列的字形；手写（作答字母、批改圈叉、划线、草稿）
通常是明显更高、更大或孤立的笔画。因此：
1. 把页面上的连通域按基线聚成“文本行”；
2. 行内只擦除明显高于该行字高中位数的连通域（手写答案/批改符号），保护印刷字；
3. 行外孤立的大的笔画（勾叉、草稿残笔）也擦除；
4. 图形区域整体保护，避免擦掉图形线条；
5. 最后按 HSV 饱和度兜底擦除蓝/红笔迹（黑白扫描不会命中）。

视觉模型给出的 handwriting_regions 只用于统计与证据展示，不直接决定像素擦除范围。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

INK_THRESHOLD = 180
ROW_TOLERANCE = 12  # 归一化前的像素：同一文本行的基线容差
MIN_ROW_SIZE = 4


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


@dataclass
class _Comp:
    index: int
    x: int
    y: int
    w: int
    h: int
    area: int

    @property
    def cy(self) -> int:
        return self.y + self.h // 2

    @property
    def cx(self) -> int:
        return self.x + self.w // 2


def _components(gray: np.ndarray) -> tuple[list[_Comp], np.ndarray]:
    ink = ((gray < INK_THRESHOLD).astype(np.uint8)) * 255
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink, 8)
    comps: list[_Comp] = []
    for i in range(1, count):
        area = int(stats[i, cv2.CC_STAT_AREA])
        h = int(stats[i, cv2.CC_STAT_HEIGHT])
        w = int(stats[i, cv2.CC_STAT_WIDTH])
        if area < 12 or h < 6:
            continue
        comps.append(
            _Comp(
                index=i,
                x=int(stats[i, cv2.CC_STAT_LEFT]),
                y=int(stats[i, cv2.CC_STAT_TOP]),
                w=w,
                h=h,
                area=area,
            )
        )
    return comps, labels


def _rows(comps: list[_Comp]) -> list[list[_Comp]]:
    rows: list[list[_Comp]] = []
    for comp in sorted(comps, key=lambda c: c.cy):
        if rows:
            baseline = float(np.median([c.cy for c in rows[-1]]))
            if abs(comp.cy - baseline) < ROW_TOLERANCE:
                rows[-1].append(comp)
                continue
        rows.append([comp])
    return rows


def _inside_boxes(comp: _Comp, boxes: list[list[float]], width: int, height: int) -> bool:
    if not boxes:
        return False
    x, y = comp.x / width, comp.y / height
    w, h = comp.w / width, comp.h / height
    return any(x < bx + bw and x + w > bx and y < by + bh and y + h > by for bx, by, bw, bh in boxes)


def clean_page(
    image_path: str | Path,
    regions: list[dict[str, Any]] | None = None,
    protect_boxes: list[list[float]] | None = None,
) -> tuple[np.ndarray, CleanStats]:
    image = cv2.imread(str(image_path))
    if image is None:
        raise ValueError(f"无法读取页面图片：{image_path}")
    height, width = image.shape[:2]
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    comps, labels = _components(gray)
    rows = _rows(comps)
    row_size = {comp.index: len(row) for row in rows for comp in row}
    protect = protect_boxes or []

    mask = np.zeros_like(gray)

    # 行内：字高明显超过该行印刷字中位数的连通域，判定为手写并擦除。
    for row in rows:
        if len(row) < MIN_ROW_SIZE:
            continue
        median = float(np.median([c.h for c in row]))
        threshold = max(1.55 * median, 24.0)
        for comp in row:
            if _inside_boxes(comp, protect, width, height):
                continue
            if comp.h >= threshold:
                mask[labels == comp.index] = 255

    # 行外：孤立的大笔画（勾、叉、草稿残笔），排除图形区与页脚页码。
    for comp in comps:
        if row_size.get(comp.index, 0) >= MIN_ROW_SIZE:
            continue
        if comp.y / height > 0.975 or _inside_boxes(comp, protect, width, height):
            continue
        if comp.h >= 26 and comp.area >= 60:
            mask[labels == comp.index] = 255

    # 彩色笔迹兜底（蓝色/红色作答）。
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    colored = (
        (hsv[:, :, 1] > 85) & (hsv[:, :, 2] > 40) & (hsv[:, :, 2] < 245)
    ).astype(np.uint8) * 255
    if int(colored.sum()) > 0:
        mask = np.maximum(mask, colored)

    stats = CleanStats(total=len(regions or []))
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

    if int(mask.sum()) > 0:
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        mask = cv2.dilate(mask, kernel, iterations=2)
        image = cv2.inpaint(image, mask, 3, cv2.INPAINT_TELEA)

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
