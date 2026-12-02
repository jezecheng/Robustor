"""各平台价格适配器。

每个平台一个模块，提供 fetch_prices() 函数返回标准化的价格列表。
大部分平台无官方 API，需要解析官网公开页面或维护静态配置。
"""

from .registry import PLATFORM_ADAPTERS, PriceInfo, register_adapter

__all__ = ["PLATFORM_ADAPTERS", "PriceInfo", "register_adapter"]
