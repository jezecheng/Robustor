"""Feature Flags 管理。

提供运行时 Feature Flag 检查，支持：
- 环境变量配置
- 运行时动态切换（通过 API）
- 默认值和回退逻辑
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any

_FLAGS: dict[str, bool] = {}
_LOCK = threading.Lock()

# 默认值
_DEFAULTS = {
    "USE_NEW_INGEST": True,  # 使用新导入流程
    "ENABLE_ANALYSIS_RECOVERY": True,  # 启用分析任务恢复
}

logger = logging.getLogger(__name__)


def _init_flags() -> None:
    """从环境变量初始化 flags"""
    with _LOCK:
        for key, default in _DEFAULTS.items():
            env_val = os.getenv(key, "").lower()
            if env_val in ("true", "1", "yes"):
                _FLAGS[key] = True
            elif env_val in ("false", "0", "no"):
                _FLAGS[key] = False
            else:
                _FLAGS[key] = default
        logger.info(f"Feature flags 初始化完成: {_FLAGS}")


def is_enabled(flag: str) -> bool:
    """检查 flag 是否启用"""
    if not _FLAGS:
        _init_flags()
    return _FLAGS.get(flag, _DEFAULTS.get(flag, False))


def set_flag(flag: str, value: bool) -> None:
    """运行时设置 flag（仅当前进程有效）"""
    with _LOCK:
        old_value = _FLAGS.get(flag)
        _FLAGS[flag] = value
        logger.info(f"Feature flag '{flag}' 切换: {old_value} -> {value}")


def get_all_flags() -> dict[str, bool]:
    """获取所有 flags 状态"""
    if not _FLAGS:
        _init_flags()
    return dict(_FLAGS)


def reset_flags() -> None:
    """重置所有 flags 到默认/环境变量状态（主要用于测试）"""
    with _LOCK:
        _FLAGS.clear()
    _init_flags()


# 便捷函数
def use_new_ingest() -> bool:
    """是否使用新导入流程"""
    return is_enabled("USE_NEW_INGEST")


def enable_analysis_recovery() -> bool:
    """是否启用分析任务恢复"""
    return is_enabled("ENABLE_ANALYSIS_RECOVERY")
