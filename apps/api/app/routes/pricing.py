"""价格管理 API：历史查询、同步触发。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..db import get_session
from ..pricing.history import PriceHistory, get_price_at, get_price_series
from ..pricing.platforms import PLATFORM_ADAPTERS
from ..pricing.sync import sync_all_prices, sync_platform_prices
from ..schemas import APIModel, ORMModel, PaginatedOut
from .auth import require_admin

router = APIRouter(tags=["pricing"])


class PriceHistoryOut(ORMModel):
    id: str
    platform: str
    platform_name: str
    model: str
    model_name: str
    currency: str
    input_per_million: str | None
    output_per_million: str | None
    cached_input_per_million: str | None
    reasoning_output_per_million: str | None
    billing_policy: dict
    effective_at: datetime
    captured_at: datetime
    source_url: str | None
    source_type: str
    notes: str


class PriceHistoryListOut(PaginatedOut[PriceHistoryOut]):
    pass


class PlatformInfo(BaseModel):
    platform: str
    platform_name: str
    model_count: int


class SyncResultOut(BaseModel):
    platform: str
    fetched: int
    updated: int
    errors: list[str]


# 管理员接口
@router.get("/pricing/platforms", response_model=list[PlatformInfo], dependencies=[Depends(require_admin)])
def list_platforms():
    """列出所有已注册的价格平台。"""
    # 延迟导入以注册所有适配器
    from ..pricing.platforms import aliyun, anthropic, baidu, deepseek, openai, tencent, volcengine

    return [
        PlatformInfo(
            platform=adapter.platform,
            platform_name=adapter.platform_name,
            model_count=0,  # 实际数量需要查询
        )
        for adapter in PLATFORM_ADAPTERS.values()
    ]


@router.get("/pricing/history", response_model=PriceHistoryListOut, dependencies=[Depends(require_admin)])
def list_price_history(
    platform: str | None = None,
    model: str | None = None,
    currency: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    session: Session = Depends(get_session),
):
    """查询价格变化历史。"""
    query = session.query(PriceHistory)
    if platform:
        query = query.filter(PriceHistory.platform == platform)
    if model:
        query = query.filter(PriceHistory.model == model)
    if currency:
        query = query.filter(PriceHistory.currency == currency.upper())
    if start:
        query = query.filter(PriceHistory.effective_at >= start)
    if end:
        query = query.filter(PriceHistory.effective_at <= end)

    total = query.count()
    rows = (
        query.order_by(PriceHistory.effective_at.desc(), PriceHistory.captured_at.desc())
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )

    return {"items": rows, "total": total, "page": page, "size": size}


@router.post("/pricing/sync", response_model=list[SyncResultOut], dependencies=[Depends(require_admin)])
async def trigger_sync(platforms: list[str] | None = None):
    """手动触发价格同步。

    Args:
        platforms: 要同步的平台列表。None 表示同步所有平台。
    """
    results = await sync_all_prices(platforms)
    return results


@router.get("/pricing/current/{platform}/{model}", response_model=PriceHistoryOut | None, dependencies=[Depends(require_admin)])
def get_current_price(
    platform: str,
    model: str,
    currency: str = "CNY",
    at: datetime | None = None,
    session: Session = Depends(get_session),
):
    """查询指定模型的当前（或历史时间点）价格。"""
    price = get_price_at(session, platform, model, currency.upper(), at)
    if price is None:
        raise HTTPException(404, detail={"code": "price_not_found", "detail": f"未找到 {platform}/{model} 的价格记录"})
    return price


@router.get("/pricing/series/{platform}/{model}", response_model=list[PriceHistoryOut], dependencies=[Depends(require_admin)])
def get_price_series_api(
    platform: str,
    model: str,
    currency: str = "CNY",
    start: datetime = Query(...),
    end: datetime = Query(...),
    session: Session = Depends(get_session),
):
    """查询指定模型在时间范围内的价格变化序列。"""
    return get_price_series(session, platform, model, currency.upper(), start, end)
