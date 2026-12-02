"""AI Token 价格管理：时序存储与多平台同步。

AiPricing: 当前生效配置（管理员手工或同步写入）
PriceHistory: 时序快照（每次变化一条，支持历史查询）

价格同步流程：
1. 定时任务调用 sync_all_prices()
2. 各平台适配器抓取/解析最新价格
3. 与当前配置比较，有变化则写入 PriceHistory 并更新 AiPricing
4. AiUsageLog.pricing_snapshot 在请求时从 AiPricing 快照，不受后续更新影响
"""

from .history import PriceHistory
from .sync import sync_all_prices

__all__ = ["PriceHistory", "sync_all_prices"]
