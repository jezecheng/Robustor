"""百度千帆价格适配器。

官方价格页：https://cloud.baidu.com/doc/WENXINWORKSHOP/s/hlrk4akp7
无官方 API，使用静态配置 + 定期人工校验。
"""

from __future__ import annotations

from decimal import Decimal

from .registry import PriceInfo, register_adapter

# 百度千帆/文心一言价格（2024-12 官网数据，单位：元/千 token）
# https://cloud.baidu.com/doc/WENXINWORKSHOP/s/hlrk4akp7
BAIDU_PRICES = {
    # ERNIE 系列
    "ernie-4.0-8k": (0.03, 0.09, "ERNIE 4.0 8K"),
    "ernie-4.0-turbo-8k": (0.02, 0.06, "ERNIE 4.0 Turbo 8K"),
    "ernie-4.0-turbo-128k": (0.02, 0.06, "ERNIE 4.0 Turbo 128K"),
    "ernie-3.5-8k": (0.0008, 0.002, "ERNIE 3.5 8K"),
    "ernie-3.5-128k": (0.0008, 0.002, "ERNIE 3.5 128K"),
    "ernie-speed-8k": (0.0001, 0.0001, "ERNIE Speed 8K（免费）"),
    "ernie-speed-128k": (0.0001, 0.0001, "ERNIE Speed 128K（免费）"),
    "ernie-speed-pro-128k": (0.0003, 0.0006, "ERNIE Speed Pro 128K"),
    "ernie-lite-8k": (0.0001, 0.0001, "ERNIE Lite 8K（免费）"),
    "ernie-lite-pro-128k": (0.0002, 0.0004, "ERNIE Lite Pro 128K"),
    "ernie-tiny-8k": (0.0001, 0.0001, "ERNIE Tiny 8K（免费）"),
    # 角色扮演
    "ernie-character-8k": (0.004, 0.008, "ERNIE 角色扮演"),
    "ernie-character-fiction-8k": (0.004, 0.008, "ERNIE 小说续写"),
    # 功能调用
    "ernie-func-8k": (0.004, 0.008, "ERNIE Functions"),
}

SOURCE_URL = "https://cloud.baidu.com/doc/WENXINWORKSHOP/s/hlrk4akp7"


class BaiduAdapter:
    platform = "baidu"
    platform_name = "百度千帆"

    async def fetch_prices(self) -> list[PriceInfo]:
        """返回百度千帆所有模型价格。"""
        prices = []
        for model, (input_price, output_price, display_name) in BAIDU_PRICES.items():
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


register_adapter(BaiduAdapter())
