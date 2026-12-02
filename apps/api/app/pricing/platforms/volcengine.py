"""火山引擎（字节豆包）价格适配器。

官方价格页：https://www.volcengine.com/docs/82379/1099320
无官方 API，使用静态配置 + 定期人工校验。
"""

from __future__ import annotations

from decimal import Decimal

from .registry import PriceInfo, register_adapter

# 火山引擎豆包价格（2024-12 官网数据，单位：元/千 token）
# https://www.volcengine.com/docs/82379/1099320
VOLCENGINE_PRICES = {
    # 豆包系列
    "doubao-pro-4k": (0.0008, 0.002, "豆包 Pro 4k"),
    "doubao-pro-32k": (0.0008, 0.002, "豆包 Pro 32k"),
    "doubao-pro-128k": (0.005, 0.009, "豆包 Pro 128k"),
    "doubao-pro-256k": (0.005, 0.009, "豆包 Pro 256k"),
    "doubao-lite-4k": (0.0003, 0.0006, "豆包 Lite 4k"),
    "doubao-lite-32k": (0.0003, 0.0006, "豆包 Lite 32k"),
    "doubao-lite-128k": (0.0008, 0.001, "豆包 Lite 128k"),
    # 字符型
    "doubao-character-pro-32k": (0.002, 0.004, "豆包角色扮演 Pro"),
    "doubao-character-pro-128k": (0.006, 0.012, "豆包角色扮演 Pro 128k"),
    # 视觉模型
    "doubao-vision-pro-32k": (0.003, 0.009, "豆包视觉理解 Pro"),
    "doubao-vision-lite-32k": (0.001, 0.002, "豆包视觉理解 Lite"),
    # 1.5 Pro 系列（新模型）
    "doubao-1.5-pro-4k": (0.0004, 0.00175, "豆包 1.5 Pro 4k"),
    "doubao-1.5-pro-32k": (0.0004, 0.00175, "豆包 1.5 Pro 32k"),
    "doubao-1.5-pro-128k": (0.004, 0.00875, "豆包 1.5 Pro 128k"),
    "doubao-1.5-pro-256k": (0.004, 0.00875, "豆包 1.5 Pro 256k"),
    # 视觉增强
    "doubao-1.5-vision-pro-32k": (0.0024, 0.009, "豆包 1.5 视觉 Pro"),
}

SOURCE_URL = "https://www.volcengine.com/docs/82379/1099320"


class VolcengineAdapter:
    platform = "volcengine"
    platform_name = "火山引擎"

    async def fetch_prices(self) -> list[PriceInfo]:
        """返回火山引擎所有模型价格。"""
        prices = []
        for model, (input_price, output_price, display_name) in VOLCENGINE_PRICES.items():
            input_per_million = Decimal(str(input_price)) * 1000
            output_per_million = Decimal(str(output_price)) * 1000
            prices.append(
                PriceInfo(
                    platform=self.platform,
                    platform_name=self.platform_name,
                    model=model,
                    model_name=display_name,
                    currency="CNY",
                    input_per_million=input_per_million,
                    output_per_million=output_per_million,
                    billing_policy={"cached_input": "unknown", "reasoning_output": "unknown"},
                    source_url=SOURCE_URL,
                    notes="静态配置，需定期人工校验官网",
                )
            )
        return prices


register_adapter(VolcengineAdapter())
