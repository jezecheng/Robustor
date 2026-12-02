"""OpenAI 价格适配器。

官方价格页：https://openai.com/api/pricing/
使用 USD 计价，需汇率转换或单独记录。
"""

from __future__ import annotations

from decimal import Decimal

from .registry import PriceInfo, register_adapter

# OpenAI 价格（2024-12 官网数据，单位：USD/百万 token）
# https://openai.com/api/pricing/
OPENAI_PRICES = {
    # GPT-4o 系列
    "gpt-4o": {
        "input": 2.50,
        "output": 10.00,
        "cached_input": 1.25,  # 50% 折扣
        "display_name": "GPT-4o",
    },
    "gpt-4o-mini": {
        "input": 0.15,
        "output": 0.60,
        "cached_input": 0.075,
        "display_name": "GPT-4o mini",
    },
    "gpt-4o-audio-preview": {
        "input": 2.50,
        "output": 10.00,
        "display_name": "GPT-4o Audio Preview",
    },
    # GPT-4 Turbo
    "gpt-4-turbo": {
        "input": 10.00,
        "output": 30.00,
        "display_name": "GPT-4 Turbo",
    },
    "gpt-4-turbo-preview": {
        "input": 10.00,
        "output": 30.00,
        "display_name": "GPT-4 Turbo Preview",
    },
    # GPT-4
    "gpt-4": {
        "input": 30.00,
        "output": 60.00,
        "display_name": "GPT-4",
    },
    "gpt-4-32k": {
        "input": 60.00,
        "output": 120.00,
        "display_name": "GPT-4 32K",
    },
    # GPT-3.5 Turbo
    "gpt-3.5-turbo": {
        "input": 0.50,
        "output": 1.50,
        "display_name": "GPT-3.5 Turbo",
    },
    "gpt-3.5-turbo-16k": {
        "input": 3.00,
        "output": 4.00,
        "display_name": "GPT-3.5 Turbo 16K",
    },
    # o1 系列（推理模型）
    "o1": {
        "input": 15.00,
        "output": 60.00,
        "cached_input": 7.50,
        "display_name": "o1",
        "reasoning_separate": True,
    },
    "o1-mini": {
        "input": 3.00,
        "output": 12.00,
        "cached_input": 1.50,
        "display_name": "o1-mini",
        "reasoning_separate": True,
    },
    "o1-preview": {
        "input": 15.00,
        "output": 60.00,
        "cached_input": 7.50,
        "display_name": "o1-preview",
        "reasoning_separate": True,
    },
    # o3-mini（2025 新模型）
    "o3-mini": {
        "input": 1.10,
        "output": 4.40,
        "cached_input": 0.55,
        "display_name": "o3-mini",
        "reasoning_separate": True,
    },
}

SOURCE_URL = "https://openai.com/api/pricing/"


class OpenAIAdapter:
    platform = "openai"
    platform_name = "OpenAI"

    async def fetch_prices(self) -> list[PriceInfo]:
        """返回 OpenAI 所有模型价格。"""
        prices = []
        for model, config in OPENAI_PRICES.items():
            input_per_million = Decimal(str(config["input"]))
            output_per_million = Decimal(str(config["output"]))
            cached_input_per_million = Decimal(str(config.get("cached_input", 0))) if "cached_input" in config else None

            # 确定计费策略
            billing_policy = {
                "cached_input": "separate" if "cached_input" in config else "unknown",
                "reasoning_output": "separate" if config.get("reasoning_separate") else "included",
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


register_adapter(OpenAIAdapter())
