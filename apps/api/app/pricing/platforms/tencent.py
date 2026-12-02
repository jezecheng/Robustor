"""腾讯混元价格适配器。

官方价格页：https://cloud.tencent.com/document/product/1729/97731
无官方 API，使用静态配置 + 定期人工校验。
"""

from __future__ import annotations

from decimal import Decimal

from .registry import PriceInfo, register_adapter

# 腾讯混元价格（2024-12 官网数据，单位：元/千 token）
# https://cloud.tencent.com/document/product/1729/97731
TENCENT_PRICES = {
    # 模型名: (输入价格, 输出价格, 显示名)，单位：元/千token
    "hunyuan-pro": (0.03, 0.10, "混元 Pro"),
    "hunyuan-standard": (0.0045, 0.005, "混元 Standard"),
    "hunyuan-lite": (0.0, 0.0, "混元 Lite（免费）"),
    "hunyuan-standard-256k": (0.015, 0.06, "混元 Standard 256K"),
    "hunyuan-turbo": (0.015, 0.05, "混元 Turbo"),
    "hunyuan-turbo-latest": (0.015, 0.05, "混元 Turbo Latest"),
    "hunyuan-large": (0.004, 0.012, "混元 Large"),
    "hunyuan-large-longcontext": (0.006, 0.018, "混元 Large 长文本"),
    # 视觉模型
    "hunyuan-vision": (0.018, 0.018, "混元 Vision"),
    # 代码模型
    "hunyuan-code": (0.004, 0.008, "混元 Code"),
    # 角色扮演
    "hunyuan-role": (0.004, 0.008, "混元 Role"),
    # 功能调用
    "hunyuan-functioncall": (0.004, 0.008, "混元 FunctionCall"),
    # 翻译
    "hunyuan-translation": (0.015, 0.015, "混元 Translation"),
    "hunyuan-translation-lite": (0.002, 0.002, "混元 Translation Lite"),
}

SOURCE_URL = "https://cloud.tencent.com/document/product/1729/97731"


class TencentAdapter:
    platform = "tencent"
    platform_name = "腾讯混元"

    async def fetch_prices(self) -> list[PriceInfo]:
        """返回腾讯混元所有模型价格。"""
        prices = []
        for model, (input_price, output_price, display_name) in TENCENT_PRICES.items():
            # 转换：元/千token → 元/百万token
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


register_adapter(TencentAdapter())
