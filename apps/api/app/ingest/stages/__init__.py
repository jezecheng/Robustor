"""阶段模块：定义处理流水线的各个阶段。

阶段顺序：
1. render   PDF → PNG
2. detect   科目识别
3. clean    去手写
4. extract  VLM 提取
5. draft    创建 Document/Problem
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from sqlalchemy.orm import Session

from .base import Stage, StageContext, StageResult
from .clean import CleanStage
from .detect import DetectStage
from .draft import DraftStage
from .extract import ExtractStage
from .render import RenderStage
from ..payload import update_meta
from ..execution import WorkerExecution

if TYPE_CHECKING:
    from ...models import Job

# 阶段顺序
STAGE_ORDER: list[str] = ["render", "detect", "clean", "extract", "draft"]

# 阶段实例映射
STAGES: dict[str, Stage] = {
    "render": RenderStage(),
    "detect": DetectStage(),
    "clean": CleanStage(),
    "extract": ExtractStage(),
    "draft": DraftStage(),
}


def run_stages(
    *,
    session: Session,
    job: "Job",
    meta: dict[str, Any],
    files: list[dict[str, Any]],
    reporter: Callable[[str, str], None],
    check_cancelled: Callable[[], None],
) -> dict[str, Any]:
    """运行所有阶段。
    
    Args:
        session: 数据库会话
        job: 任务对象
        meta: 任务元数据
        files: 文件列表
        reporter: 进度报告回调
        check_cancelled: 取消检查回调
        
    Returns:
        包含各阶段结果的字典
    """
    results: dict[str, Any] = {
        "stages": {},
        "files": meta.get("files", []),
    }

    # 创建上下文
    ctx = StageContext(
        job_id=job.id,
        document_id=job.document_id,
        session=session,
        meta=meta,
        files=files,
        reporter=reporter,
        check_cancelled=check_cancelled,
    )

    for name in STAGE_ORDER:
        # 检查取消
        check_cancelled()
        if isinstance(reporter, WorkerExecution):
            total = len(meta["page_images"]) if "page_images" in meta else None
            reporter.stage(name, total_units=total, unit_type="page")

        # 运行阶段
        reporter(f"阶段：{name}", "info")
        stage = STAGES[name]
        result = stage.run(ctx)

        if not result.ok:
            raise RuntimeError(f"阶段 {name} 失败：{'; '.join(result.warnings)}")

        # 保存阶段结果
        results["stages"][name] = {
            "ok": result.ok,
            "warnings": result.warnings,
            "stats": result.stats,
        }

        update_meta(job.id, {"stage_results": results["stages"], "subject": meta.get("subject")})
        # Only the extraction target pages are counted, never each page visiting
        # render + detect + clean + extract a second time.
        if isinstance(reporter, WorkerExecution) and name == "render":
            reporter.progress(total_units=len(meta.get("page_images") or []), unit_type="page")
        ctx = ctx._replace(document_id=job.document_id or meta.get("document_id"))

    return results


__all__ = [
    "STAGE_ORDER",
    "STAGES",
    "Stage",
    "StageContext",
    "StageResult",
    "run_stages",
    # 各阶段
    "RenderStage",
    "DetectStage",
    "CleanStage",
    "ExtractStage",
    "DraftStage",
]
