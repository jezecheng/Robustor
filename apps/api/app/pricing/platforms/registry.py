"""平台适配器注册表。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Callable, Protocol


@dataclass
class PriceInfo:
    """标准化的价格信息。"""

    platform: str
    platform_name: str
    model: str
    model_name: str
    currency: str  # CNY, USD
    input_per_million: Decimal | None
    output_per_million: Decimal | None
    cached_input_per_million: Decimal | None = None
    reasoning_output_per_million: Decimal | None = None
    billing_policy: dict = field(default_factory=lambda: {"cached_input": "unknown", "reasoning_output": "unknown"})
    effective_at: datetime | None = None
    source_url: str | None = None
    raw_data: dict | None = None
    notes: str = ""


class PlatformAdapter(Protocol):
    """平台价格适配器协议。"""

    platform: str
    platform_name: str

    async def fetch_prices(self) -> list[PriceInfo]:
        """抓取该平台所有模型的最新价格。"""
        ...


PLATFORM_ADAPTERS: dict[str, PlatformAdapter] = {}


def register_adapter(adapter: PlatformAdapter) -> PlatformAdapter:
    """注册平台适配器。"""
    PLATFORM_ADAPTERS[adapter.platform] = adapter
    return adapter
