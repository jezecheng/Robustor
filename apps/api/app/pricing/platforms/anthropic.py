"""Anthropic (Claude) 价格适配器。

官方价格页：https://www.anthropic.com/pricing
使用 USD 计价。
"""

from __future__ import annotations

from decimal import Decimal

from .registry import PriceInfo, register_adapter

# Anthropic Claude 价格（2024-12 官网数据，单位：USD/百万 token）
# https://www.anthropic.com/pricing
ANTHROPIC_PRICES = {
    # Claude 3.5 系列
    "claude-3-5-sonnet-20241022": {
        "input": 3.00,
        "output": 15.00,
        "cached_input": 0.30,  # 90% 折扣
        "display_name": "Claude 3.5 Sonnet",
    },
    "claude-3-5-haiku-20241022": {
        "input": 0.80,
        "output": 4.00,
        "cached_input": 0.08,
        "display_name": "Claude 3.5 Haiku",
    },
    # Claude 3 系列
    "claude-3-opus-20240229": {
        "input": 15.00,
        "output": 75.00,
        "cached_input": 1.50,
        "display_name": "Claude 3 Opus",
    },
    "claude-3-sonnet-20240229": {
        "input": 3.00,
        "output": 15.00,
        "cached_input": 0.30,
        "display_name": "Claude 3 Sonnet",
    },
    "claude-3-haiku-20240307": {
        "input": 0.25,
        "output": 1.25,
        "cached_input": 0.03,
        "display_name": "Claude 3 Haiku",
    },
    # Claude 4 系列（2025 新模型）
    "claude-sonnet-4-20250514": {
        "input": 3.00,
        "output": 15.00,
        "cached_input": 0.30,
        "display_name": "Claude Sonnet 4",
    },
    "claude-opus-4-20250514": {
        "input": 15.00,
        "output": 75.00,
        "cached_input": 1.50,
        "display_name": "Claude Opus 4",
    },
}

SOURCE_URL = "https://www.anthropic.com/pricing"


class AnthropicAdapter:
    platform = "anthropic"
    platform_name = "Anthropic"

    async def fetch_prices(self) -> list[PriceInfo]:
        """返回 Anthropic Claude 所有模型价格。"""
        prices = []
        for model, config in ANTHROPIC_PRICES.items():
            input_per_million = Decimal(str(config["input"]))
            output_per_million = Decimal(str(config["output"]))
            cached_input_per_million = Decimal(str(config.get("cached_input", 0))) if "cached_input" in config else None

            billing_policy = {
                "cached_input": "separate" if "cached_input" in config else "unknown",
                "reasoning_output": "included",  # Claude 目前无 reasoning token
            }

            prices.append(
                PriceInfo(
                    platform=self.platform,
                    platform_name=self.platform_name,
                    model=model,
                    model_name=config["display_name"],
                    currency="USD",
                    input_per_million=input_per_million,
                    output_per_million=output_per_million,
                    cached_input_per_million=cached_input_per_million,
                    billing_policy=billing_policy,
                    source_url=SOURCE_URL,
                    notes="静态配置，需定期人工校验官网",
                )
            )
        return prices


register_adapter(AnthropicAdapter())
