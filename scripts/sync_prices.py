#!/usr/bin/env python3
"""价格同步定时脚本。

用法：
    # 同步所有平台
    python scripts/sync_prices.py

    # 只同步指定平台
    python scripts/sync_prices.py --platforms tencent aliyun deepseek

    # 作为 cron 任务（每天 8 点同步）
    0 8 * * * cd /opt/robustor && python scripts/sync_prices.py >> /var/log/robustor/price_sync.log 2>&1

推荐 cron 配置：
    # 每天早上 8 点同步（官方价格调整通常提前公告）
    0 8 * * * cd /opt/robustor && python scripts/sync_prices.py

    # 或者每 6 小时同步一次
    0 */6 * * * cd /opt/robustor && python scripts/sync_prices.py
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path

# 添加项目路径
sys.path.insert(0, str(Path(__file__).parent.parent / "apps" / "api"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


def main():
    parser = argparse.ArgumentParser(description="同步 AI Token 价格")
    parser.add_argument(
        "--platforms",
        nargs="+",
        help="要同步的平台列表（默认全部）",
        default=None,
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只抓取不写入数据库",
    )
    parser.add_argument(
        "--list-platforms",
        action="store_true",
        help="列出所有已注册的平台",
    )
    args = parser.parse_args()

    # 初始化数据库
    from app.db import init_db

    init_db()

    # 导入价格模块
    from app.pricing.platforms import PLATFORM_ADAPTERS
    from app.pricing.sync import sync_prices_blocking

    # 导入所有平台适配器
    from app.pricing.platforms import aliyun, anthropic, baidu, deepseek, openai, tencent, volcengine

    if args.list_platforms:
        print("已注册的价格平台：")
        for adapter in PLATFORM_ADAPTERS.values():
            print(f"  - {adapter.platform}: {adapter.platform_name}")
        return 0

    start_time = datetime.now()
    logger.info(f"开始同步价格，平台: {args.platforms or '全部'}")

    if args.dry_run:
        import asyncio

        async def dry_run():
            for platform, adapter in PLATFORM_ADAPTERS.items():
                if args.platforms and platform not in args.platforms:
                    continue
                try:
                    prices = await adapter.fetch_prices()
                    logger.info(f"{platform}: 获取 {len(prices)} 个模型价格")
                    for p in prices[:3]:  # 只显示前 3 个
                        logger.info(f"  - {p.model}: {p.input_per_million}/{p.output_per_million} {p.currency}/M")
                    if len(prices) > 3:
                        logger.info(f"  ... 还有 {len(prices) - 3} 个模型")
                except Exception as exc:
                    logger.error(f"{platform}: 抓取失败 - {exc}")

        asyncio.run(dry_run())
        return 0

    results = sync_prices_blocking(args.platforms)

    # 汇总结果
    total_fetched = sum(r["fetched"] for r in results)
    total_updated = sum(r["updated"] for r in results)
    total_errors = sum(len(r["errors"]) for r in results)

    for result in results:
        if result["errors"]:
            logger.warning(f"{result['platform']}: 获取 {result['fetched']}，更新 {result['updated']}，错误 {len(result['errors'])}")
            for error in result["errors"]:
                logger.error(f"  - {error}")
        else:
            logger.info(f"{result['platform']}: 获取 {result['fetched']}，更新 {result['updated']}")

    elapsed = (datetime.now() - start_time).total_seconds()
    logger.info(f"同步完成：共获取 {total_fetched} 条，更新 {total_updated} 条，错误 {total_errors} 条，耗时 {elapsed:.1f}s")

    return 1 if total_errors > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
