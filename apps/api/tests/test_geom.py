"""版面检测几何验收：对 fixtures/demo 三页直接跑 OpenCV provider。

断言：
1. 三页合计 ≥5 个 region，检测包含题干块；
2. 每个 bbox 四值都在 [0,1]，w/h > 0，x+w<=1、y+h<=1，confidence ∈ [0,1]；
3. 墨迹角色只按 block_type 映射，不再根据颜色判断。
"""

from __future__ import annotations

from collections import Counter

import pytest

from app.config import DEBUG_DIR, FIXTURE_DEMO_DIR
from app.pipeline.providers.opencv import OpenCvLayoutProvider
from app.pipeline.s3_ink import DEFAULT_ROLE

PAGES = (1, 2, 3)


@pytest.fixture(scope="module")
def detected() -> dict[int, tuple[object, list[dict]]]:
    provider = OpenCvLayoutProvider()
    assert provider.name == "opencv"
    result: dict[int, tuple[object, list[dict]]] = {}
    for idx in PAGES:
        path = FIXTURE_DEMO_DIR / f"p{idx}.jpg"
        if not path.exists():
            pytest.skip(f"demo 样例图缺失（非 V3 变更，需本地提供二进制资产）: {path}")
        result[idx] = (None, provider.detect(path.read_bytes(), idx, {}))
    return result


def test_layout_block_type_coverage(detected):
    blocks = [region for _image, regions in detected.values() for region in regions]
    types = Counter(region["block_type"] for region in blocks)
    print("\nblock_type 分布:", dict(types))
    for idx, (_image, regions) in detected.items():
        print(f"  p{idx}:", Counter(r["block_type"] for r in regions))

    assert len(blocks) >= 5
    assert "stem" in types


def test_bbox_normalized_and_confident(detected):
    for idx, (_image, regions) in detected.items():
        assert regions, f"page {idx} should produce regions"
        for region in regions:
            box = [float(v) for v in region["bbox"]]
            assert len(box) == 4
            x, y, w, h = box
            assert all(0.0 <= v <= 1.0 for v in box), f"bbox out of range: {box}"
            assert w > 0 and h > 0, f"degenerate bbox: {box}"
            assert x + w <= 1.0 + 1e-6, f"x+w>1: {box}"
            assert y + h <= 1.0 + 1e-6, f"y+h>1: {box}"
            assert 0.0 <= float(region["confidence"]) <= 1.0
            assert int(region["page_start"]) == idx
            assert int(region["page_end"]) == idx


def test_ink_roles_follow_layout_type_not_color(detected):
    types = {region["block_type"] for _image, regions in detected.values() for region in regions}
    assert types <= {"stem", "figure", "answer"}
    assert DEFAULT_ROLE == {
        "stem": "print",
        "figure": "print",
        "answer": "answer",
        "mark": "mark",
        "correction": "correction",
        "noise": "ignore",
    }


def test_debug_overlays_written(detected):
    for idx in detected:
        assert (DEBUG_DIR / f"p{idx}_overlay.png").exists(), "缺少 overlay 调试图"
