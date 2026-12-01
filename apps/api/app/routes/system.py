"""系统管理 API。

提供 Feature Flags 管理和系统信息查询。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..feature_flags import get_all_flags, is_enabled, set_flag
from .auth import require_admin

router = APIRouter(prefix="/system", tags=["system"])


class SetFlagRequest(BaseModel):
    enabled: bool


class SetFlagResponse(BaseModel):
    flag: str
    enabled: bool
    all_flags: dict[str, bool]


@router.get("/feature-flags")
def get_feature_flags() -> dict[str, bool]:
    """获取所有 feature flags 状态"""
    return get_all_flags()


@router.get("/feature-flags/{flag}")
def get_feature_flag(flag: str) -> dict:
    """获取单个 feature flag 状态"""
    all_flags = get_all_flags()
    if flag not in all_flags:
        raise HTTPException(404, f"Feature flag '{flag}' 不存在")
    return {"flag": flag, "enabled": all_flags[flag]}


@router.post("/feature-flags/{flag}", response_model=SetFlagResponse)
def update_feature_flag(
    flag: str,
    request: SetFlagRequest,
    _admin=Depends(require_admin),
) -> SetFlagResponse:
    """设置 feature flag（仅当前进程有效，需要管理员权限）"""
    all_flags = get_all_flags()
    if flag not in all_flags:
        raise HTTPException(404, f"Feature flag '{flag}' 不存在")
    
    set_flag(flag, request.enabled)
    return SetFlagResponse(
        flag=flag,
        enabled=request.enabled,
        all_flags=get_all_flags(),
    )


@router.get("/info")
def get_system_info() -> dict:
    """获取系统信息"""
    from .. import config
    
    return {
        "version": "2.0.0",
        "feature_flags": get_all_flags(),
        "config": {
            "data_dir": str(config.DATA_DIR),
            "db_path": str(config.DB_PATH),
            "layout_provider": config.LAYOUT_PROVIDER,
            "ocr_provider": config.OCR_PROVIDER,
            "max_edge": config.MAX_EDGE,
            "app_port": config.APP_PORT,
        },
    }
