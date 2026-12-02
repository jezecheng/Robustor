"""DeepSeek 价格适配器。

官方价格页：https://platform.deepseek.com/api-docs/pricing/
DeepSeek 价格透明且有缓存折扣，支持 cached_input 策略。
"""

from __future__ import annotations

from decimal import Decimal

from .registry import PriceInfo, register_adapter

# DeepSeek 价格（2024-12 官网数据，单位：元/百万 token）
# https://platform.deepseek.com/api-docs/pricing/
DEEPSEEK_PRICES = {
    # DeepSeek-V3
    "deepseek-chat": {
        "input": 1.0,
        "output": 2.0,
        "cached_input": 0.1,  # 缓存命中 90% 折扣
        "display_name": "DeepSeek-V3",
    },
    # DeepSeek-R1（推理模型）
    "deepseek-reasoner": {
        "input": 4.0,
        "output": 16.0,
        "cached_input": 1.0,  # 缓存命中
        "display_name": "DeepSeek-R1",
        "notes": "推理模型，reasoning_tokens 计入 completion",
    },
}

SOURCE_URL = "https://platform.deepseek.com/api-docs/pricing/"


class DeepSeekAdapter:
    platform = "deepseek"
    platform_name = "DeepSeek"

    async def fetch_prices(self) -> list[PriceInfo]:
        """返回 DeepSeek 所有模型价格。"""
        prices = []
        for model, config in DEEPSEEK_PRICES.items():
            # DeepSeek 官网直接给出 元/百万token，无需转换
            input_per_million = Decimal(str(config["input"]))
            output_per_million = Decimal(str(config["output"]))
            cached_input_per_million = Decimal(str(config.get("cached_input", 0)))
            # DeepSeek 的缓存折扣是 separate 计费模式
            billing_policy = {"cached_input": "separate", "reasoning_output": "included"}
            prices.append(
                PriceInfo(
                    platform=self.platform,
                    platform_name=self.platform_name,
                    model=model,
                    model_name=config["display_name"],
                    currency="CNY",
                    input_per_million=input_per_million,
                    output_per_million=output_per_million,
                    cached_input_per_million=cached_input_per_million,
                    billing_policy=billing_policy,
                    source_url=SOURCE_URL,
                    notes=config.get("notes", "静态配置，需定期人工校验官网"),
                )
            )
        return prices


register_adapter(DeepSeekAdapter())
