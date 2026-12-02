"""价格时序存储：记录每次变化，支持历史查询和趋势分析。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, Index, Integer, JSON, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..models import Base, new_id, utcnow


class PriceHistory(Base):
    """Token 价格时序表：每次价格变化记录一条，不覆盖历史。

    同一 (platform, model, currency) 组合的最新一条为当前生效价格。
    effective_at 是该价格开始生效的时间（通常是官方公布生效时间）。
    captured_at 是系统抓取/录入该价格的时间。
    """

    __tablename__ = "price_history"
    __table_args__ = (
        Index("ix_price_history_lookup", "platform", "model", "currency", "effective_at"),
        Index("ix_price_history_captured", "captured_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)

    # 平台标识（如 tencent, aliyun, volcengine, baidu, openai, anthropic, deepseek）
    platform: Mapped[str] = mapped_column(String(64), index=True)
    # 平台显示名称
    platform_name: Mapped[str] = mapped_column(String(128), default="")
    # 模型标识（如 hunyuan-pro, qwen-max, doubao-pro-32k, ernie-4.0）
    model: Mapped[str] = mapped_column(String(128), index=True)
    # 模型显示名称
    model_name: Mapped[str] = mapped_column(String(255), default="")
    # 币种（CNY, USD）
    currency: Mapped[str] = mapped_column(String(3), index=True)

    # 每百万 token 价格
    input_per_million: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    output_per_million: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    cached_input_per_million: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    reasoning_output_per_million: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)

    # 计费策略
    billing_policy: Mapped[dict] = mapped_column(JSON, default=dict)

    # 价格生效时间（官方公布的生效日期）
    effective_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    # 系统抓取/录入时间
    captured_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)

    # 来源信息
    source_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source_type: Mapped[str] = mapped_column(String(32), default="manual")  # manual, api, scrape
    raw_data: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # 原始抓取数据

    # 备注
    notes: Mapped[str] = mapped_column(Text, default="")

    # 记录元数据
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True)


def get_price_at(
    session, platform: str, model: str, currency: str, at: datetime | None = None
) -> PriceHistory | None:
    """查询指定时间点的有效价格。at=None 返回最新价格。"""
    query = session.query(PriceHistory).filter(
        PriceHistory.platform == platform,
        PriceHistory.model == model,
        PriceHistory.currency == currency,
    )
    if at is not None:
        query = query.filter(PriceHistory.effective_at <= at)
    return query.order_by(PriceHistory.effective_at.desc(), PriceHistory.captured_at.desc()).first()


def get_price_series(
    session, platform: str, model: str, currency: str, start: datetime, end: datetime
) -> list[PriceHistory]:
    """查询时间范围内的价格变化序列。"""
    return (
        session.query(PriceHistory)
        .filter(
            PriceHistory.platform == platform,
            PriceHistory.model == model,
            PriceHistory.currency == currency,
            PriceHistory.effective_at >= start,
            PriceHistory.effective_at <= end,
        )
        .order_by(PriceHistory.effective_at.asc())
        .all()
    )


def record_price(
    session,
    *,
    platform: str,
    platform_name: str,
    model: str,
    model_name: str,
    currency: str,
    input_per_million: Decimal | None,
    output_per_million: Decimal | None,
    cached_input_per_million: Decimal | None = None,
    reasoning_output_per_million: Decimal | None = None,
    billing_policy: dict | None = None,
    effective_at: datetime | None = None,
    source_url: str | None = None,
    source_type: str = "manual",
    raw_data: dict | None = None,
    notes: str = "",
    created_by: str | None = None,
) -> PriceHistory:
    """记录一条价格快照。"""
    now = utcnow()
    record = PriceHistory(
        platform=platform,
        platform_name=platform_name,
        model=model,
        model_name=model_name,
        currency=currency,
        input_per_million=input_per_million,
        output_per_million=output_per_million,
        cached_input_per_million=cached_input_per_million,
        reasoning_output_per_million=reasoning_output_per_million,
        billing_policy=billing_policy or {"cached_input": "unknown", "reasoning_output": "unknown"},
        effective_at=effective_at or now,
        captured_at=now,
        source_url=source_url,
        source_type=source_type,
        raw_data=raw_data,
        notes=notes,
        created_by=created_by,
    )
    session.add(record)
    return record
