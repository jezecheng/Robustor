"""价格同步服务：定时抓取各平台价格并更新数据库。"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..models import AiPricing
from .history import PriceHistory, record_price
from .platforms import PLATFORM_ADAPTERS, PriceInfo

logger = logging.getLogger(__name__)


def _prices_equal(a: PriceInfo, b: PriceHistory | AiPricing | None) -> bool:
    """比较两个价格是否相等（忽略时间戳和元数据）。"""
    if b is None:
        return False
    return (
        a.input_per_million == b.input_per_million
        and a.output_per_million == b.output_per_million
        and a.cached_input_per_million == b.cached_input_per_million
        and a.reasoning_output_per_million == getattr(b, "reasoning_output_per_million", None)
        and a.billing_policy == (b.billing_policy or {})
    )


def _record_to_history(session: Session, price: PriceInfo, source_type: str = "sync") -> PriceHistory:
    """将价格信息写入历史表。"""
    return record_price(
        session,
        platform=price.platform,
        platform_name=price.platform_name,
        model=price.model,
        model_name=price.model_name,
        currency=price.currency,
        input_per_million=price.input_per_million,
        output_per_million=price.output_per_million,
        cached_input_per_million=price.cached_input_per_million,
        reasoning_output_per_million=price.reasoning_output_per_million,
        billing_policy=price.billing_policy,
        effective_at=price.effective_at,
        source_url=price.source_url,
        source_type=source_type,
        raw_data=price.raw_data,
        notes=price.notes,
        created_by="system:price_sync",
    )


def _update_active_pricing(session: Session, price: PriceInfo, provider_id: str | None = None) -> AiPricing | None:
    """更新当前生效的 AiPricing 配置。

    provider_id: 如果指定，更新已绑定 provider 的配置；否则按 platform+model 匹配全局配置。
    """
    # 查找现有配置
    query = session.query(AiPricing).filter(
        AiPricing.model == price.model,
        AiPricing.currency == price.currency,
        AiPricing.is_active.is_(True),
    )
    if provider_id:
        query = query.filter(AiPricing.provider_id == provider_id)
    else:
        # 全局配置：provider_id 为 None，provider_name 匹配平台名
        query = query.filter(
            AiPricing.provider_id.is_(None),
            AiPricing.provider_name == price.platform_name,
        )

    existing = query.first()

    if _prices_equal(price, existing):
        return None  # 价格未变化

    if existing:
        # 更新现有配置
        existing.input_per_million = price.input_per_million
        existing.output_per_million = price.output_per_million
        existing.cached_input_per_million = price.cached_input_per_million
        existing.reasoning_output_per_million = price.reasoning_output_per_million
        existing.billing_policy = price.billing_policy
        existing.revision += 1
        return existing
    else:
        # 不自动创建 AiPricing，只在管理员手动绑定 provider 时创建
        return None


async def sync_platform_prices(platform: str, session: Session | None = None) -> dict[str, Any]:
    """同步指定平台的价格。

    Returns:
        {"platform": str, "fetched": int, "updated": int, "errors": list}
    """
    adapter = PLATFORM_ADAPTERS.get(platform)
    if adapter is None:
        return {"platform": platform, "fetched": 0, "updated": 0, "errors": [f"未知平台: {platform}"]}

    result = {"platform": platform, "fetched": 0, "updated": 0, "errors": []}

    try:
        prices = await adapter.fetch_prices()
        result["fetched"] = len(prices)
    except Exception as exc:
        logger.exception(f"抓取 {platform} 价格失败")
        result["errors"].append(str(exc))
        return result

    own_session = session is None
    db = session or SessionLocal()
    try:
        for price in prices:
            try:
                # 查询最近一条相同配置的历史记录
                latest = (
                    db.query(PriceHistory)
                    .filter(
                        PriceHistory.platform == price.platform,
                        PriceHistory.model == price.model,
                        PriceHistory.currency == price.currency,
                    )
                    .order_by(PriceHistory.captured_at.desc())
                    .first()
                )

                if not _prices_equal(price, latest):
                    # 价格有变化，记录历史
                    _record_to_history(db, price, source_type="sync")
                    # 尝试更新 AiPricing（如果存在匹配配置）
                    _update_active_pricing(db, price)
                    result["updated"] += 1

            except Exception as exc:
                logger.exception(f"处理 {platform}/{price.model} 价格失败")
                result["errors"].append(f"{price.model}: {exc}")

        db.commit()
    except Exception as exc:
        db.rollback()
        result["errors"].append(f"数据库提交失败: {exc}")
    finally:
        if own_session:
            db.close()

    return result


async def sync_all_prices(platforms: list[str] | None = None) -> list[dict[str, Any]]:
    """同步所有（或指定）平台的价格。

    Args:
        platforms: 要同步的平台列表。None 表示同步所有已注册平台。

    Returns:
        各平台同步结果列表
    """
    # 导入所有平台适配器
    from .platforms import aliyun, anthropic, baidu, deepseek, openai, tencent, volcengine

    target_platforms = platforms or list(PLATFORM_ADAPTERS.keys())
    tasks = [sync_platform_prices(p) for p in target_platforms]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    output = []
    for platform, result in zip(target_platforms, results):
        if isinstance(result, Exception):
            output.append({"platform": platform, "fetched": 0, "updated": 0, "errors": [str(result)]})
        else:
            output.append(result)

    return output


def sync_prices_blocking(platforms: list[str] | None = None) -> list[dict[str, Any]]:
    """同步函数的阻塞版本，用于定时任务。"""
    return asyncio.run(sync_all_prices(platforms))
