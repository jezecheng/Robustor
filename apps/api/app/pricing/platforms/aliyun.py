"""阿里云百炼价格适配器。

官方价格页：https://help.aliyun.com/zh/model-studio/billing-for-model-studio
无官方 API，使用静态配置 + 定期人工校验。
"""

from __future__ import annotations

from decimal import Decimal

from .registry import PriceInfo, register_adapter

# 阿里云百炼/通义千问价格（2024-12 官网数据，单位：元/千 token）
# https://help.aliyun.com/zh/model-studio/billing-for-model-studio
ALIYUN_PRICES = {
    # 通义千问系列
    "qwen-max": (0.02, 0.06, "通义千问 Max"),
    "qwen-max-latest": (0.02, 0.06, "通义千问 Max Latest"),
    "qwen-max-longcontext": (0.02, 0.06, "通义千问 Max 长文本"),
    "qwen-plus": (0.0008, 0.002, "通义千问 Plus"),
    "qwen-plus-latest": (0.0008, 0.002, "通义千问 Plus Latest"),
    "qwen-turbo": (0.0003, 0.0006, "通义千问 Turbo"),
    "qwen-turbo-latest": (0.0003, 0.0006, "通义千问 Turbo Latest"),
    "qwen-long": (0.0005, 0.002, "通义千问 Long"),
    # Qwen2.5 系列
    "qwen2.5-72b-instruct": (0.004, 0.012, "Qwen2.5-72B"),
    "qwen2.5-32b-instruct": (0.0035, 0.007, "Qwen2.5-32B"),
    "qwen2.5-14b-instruct": (0.002, 0.006, "Qwen2.5-14B"),
    "qwen2.5-7b-instruct": (0.001, 0.002, "Qwen2.5-7B"),
    "qwen2.5-3b-instruct": (0.0003, 0.0006, "Qwen2.5-3B"),
    "qwen2.5-1.5b-instruct": (0.0001, 0.0002, "Qwen2.5-1.5B"),
    "qwen2.5-0.5b-instruct": (0.0001, 0.0002, "Qwen2.5-0.5B"),
    # 视觉模型
    "qwen-vl-max": (0.02, 0.02, "通义千问 VL Max"),
    "qwen-vl-plus": (0.008, 0.008, "通义千问 VL Plus"),
    "qwen2-vl-72b-instruct": (0.02, 0.02, "Qwen2-VL-72B"),
    "qwen2-vl-7b-instruct": (0.002, 0.002, "Qwen2-VL-7B"),
    "qwen2-vl-2b-instruct": (0.00063, 0.00063, "Qwen2-VL-2B"),
    # 代码模型
    "qwen2.5-coder-32b-instruct": (0.0035, 0.007, "Qwen2.5-Coder-32B"),
    "qwen2.5-coder-14b-instruct": (0.002, 0.006, "Qwen2.5-Coder-14B"),
    "qwen2.5-coder-7b-instruct": (0.001, 0.002, "Qwen2.5-Coder-7B"),
    # 数学模型
    "qwen2.5-math-72b-instruct": (0.004, 0.012, "Qwen2.5-Math-72B"),
    "qwen2.5-math-7b-instruct": (0.001, 0.002, "Qwen2.5-Math-7B"),
    "qwen2.5-math-1.5b-instruct": (0.0001, 0.0002, "Qwen2.5-Math-1.5B"),
}

SOURCE_URL = "https://help.aliyun.com/zh/model-studio/billing-for-model-studio"


class AliyunAdapter:
    platform = "aliyun"
    platform_name = "阿里云百炼"

    async def fetch_prices(self) -> list[PriceInfo]:
        """返回阿里云百炼所有模型价格。"""
        prices = []
        for model, (input_price, output_price, display_name) in ALIYUN_PRICES.items():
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


register_adapter(AliyunAdapter())
