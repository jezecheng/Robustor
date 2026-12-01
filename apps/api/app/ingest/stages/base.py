"""Stage 基类和协议定义。

提供：
- StageContext  阶段执行上下文
- StageResult   阶段执行结果
- Stage         阶段协议（Protocol）
- ok_result()   构造成功结果
- fail_result() 构造失败结果
"""

from __future__ import annotations

from typing import Any, Callable, NamedTuple, Protocol

from sqlalchemy.orm import Session


class StageContext(NamedTuple):
    """阶段执行上下文。"""
    job_id: str
    document_id: str | None
    session: Session
    meta: dict[str, Any]
    files: list[dict[str, Any]]
    reporter: Callable[[str, str], None]  # (message, level) -> None
    check_cancelled: Callable[[], None]


class StageResult(NamedTuple):
    """阶段执行结果。"""
    ok: bool
    warnings: list[str]
    stats: dict[str, Any]


class Stage(Protocol):
    """阶段协议。"""
    name: str

    def run(self, ctx: StageContext) -> StageResult:
        """执行阶段处理。
        
        Args:
            ctx: 阶段执行上下文
            
        Returns:
            阶段执行结果
            
        Raises:
            CancelledException: 如果任务被取消
        """
        ...


def ok_result(**stats: Any) -> StageResult:
    """构造成功结果。"""
    return StageResult(ok=True, warnings=[], stats=stats)


def fail_result(message: str, **stats: Any) -> StageResult:
    """构造失败结果。"""
    return StageResult(ok=False, warnings=[message], stats=stats)
