"""s3 墨迹角色归一化。

不再根据颜色区分学生笔迹、批改标记或订正；仅保留版面识别器提供的角色，
缺失时根据 block_type 设置一个稳定的默认角色。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import Page, Region
from .base import StageContext, StageResult, ok_result

DEFAULT_ROLE = {
    "stem": "print",
    "figure": "print",
    "answer": "answer",
    "mark": "mark",
    "correction": "correction",
    "noise": "ignore",
}

class InkStage:
    name = "ink"

    def run(self, ctx: StageContext) -> StageResult:
        page = ctx.session.get(Page, ctx.page_id)
        if page is None:
            return StageResult(ok=False, warnings=["page not found"], stats={})

        regions = ctx.session.query(Region).filter(Region.page_id == page.id).all()
        assigned = kept = 0
        for region in regions:
            if not region.ink_role:
                region.ink_role = DEFAULT_ROLE.get(region.block_type, "ignore")
                assigned += 1
            else:
                kept += 1

        ctx.session.commit()

        counts: dict[str, int] = {}
        for region in regions:
            key = region.ink_role or "unknown"
            counts[key] = counts.get(key, 0) + 1
        return ok_result(
            regions=len(regions),
            assigned=assigned,
            kept=kept,
            roles=counts,
            classification="block_type",
        )


STAGE = InkStage()
