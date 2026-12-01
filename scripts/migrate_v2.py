#!/usr/bin/env python3
"""v2 数据库迁移脚本：统一导入流水线所需的 schema 变更。

功能：
1. 检测并添加新字段（幂等）
2. 为旧数据填充默认值

新增字段：
- Document.import_mode: "full" | "wrong" | "legacy"，默认 "legacy"
- Problem.analysis_queued_at: 用于任务恢复去重
- Job.payload_path: 统一指向 data/jobs/<id>/

用法：
    python scripts/migrate_v2.py [--dry-run]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 添加项目路径
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "apps" / "api"))

from sqlalchemy import text

from app.db import SessionLocal, engine


def check_column_exists(conn, table: str, column: str) -> bool:
    """检查表中是否存在指定列"""
    result = conn.execute(text(f"PRAGMA table_info({table})"))
    columns = {row[1] for row in result}
    return column in columns


def migrate_document_import_mode(conn, dry_run: bool) -> int:
    """Document 表添加 import_mode 字段"""
    if check_column_exists(conn, "document", "import_mode"):
        print("  [跳过] document.import_mode 已存在")
        return 0

    if dry_run:
        print("  [DRY-RUN] 将添加 document.import_mode VARCHAR(16) DEFAULT 'legacy'")
        return 1

    conn.execute(text("ALTER TABLE document ADD COLUMN import_mode VARCHAR(16) DEFAULT 'legacy'"))
    print("  [完成] 添加 document.import_mode，默认值 'legacy'")
    return 1


def migrate_problem_analysis_queued_at(conn, dry_run: bool) -> int:
    """Problem 表添加 analysis_queued_at 字段"""
    if check_column_exists(conn, "problem", "analysis_queued_at"):
        print("  [跳过] problem.analysis_queued_at 已存在")
        return 0

    if dry_run:
        print("  [DRY-RUN] 将添加 problem.analysis_queued_at DATETIME")
        return 1

    conn.execute(text("ALTER TABLE problem ADD COLUMN analysis_queued_at DATETIME"))
    print("  [完成] 添加 problem.analysis_queued_at")
    return 1


def migrate_job_payload_path(conn, dry_run: bool) -> int:
    """Job 表添加 payload_path 字段"""
    if check_column_exists(conn, "job", "payload_path"):
        print("  [跳过] job.payload_path 已存在")
        return 0

    if dry_run:
        print("  [DRY-RUN] 将添加 job.payload_path VARCHAR(512) DEFAULT ''")
        return 1

    conn.execute(text("ALTER TABLE job ADD COLUMN payload_path VARCHAR(512) DEFAULT ''"))
    print("  [完成] 添加 job.payload_path，默认值 ''")
    return 1


def backfill_job_payload_path(conn, dry_run: bool) -> int:
    """为旧 Job 记录填充 payload_path（根据 job_id 推断）"""
    result = conn.execute(
        text("SELECT COUNT(*) FROM job WHERE payload_path IS NULL OR payload_path = ''")
    )
    count = result.scalar() or 0

    if count == 0:
        print("  [跳过] 所有 job.payload_path 已填充")
        return 0

    if dry_run:
        print(f"  [DRY-RUN] 将更新 {count} 条 job 记录的 payload_path")
        return count

    # 为旧记录填充 payload_path = data/jobs/<id>/
    conn.execute(
        text(
            "UPDATE job SET payload_path = 'data/jobs/' || id || '/' "
            "WHERE payload_path IS NULL OR payload_path = ''"
        )
    )
    print(f"  [完成] 更新 {count} 条 job 记录的 payload_path")
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description="v2 数据库迁移脚本")
    parser.add_argument("--dry-run", action="store_true", help="仅显示将要执行的操作，不实际修改数据库")
    args = parser.parse_args()

    print("=" * 60)
    print("Robustor v2 数据库迁移")
    print("=" * 60)

    if args.dry_run:
        print("[模式] DRY-RUN - 不会修改数据库\n")
    else:
        print("[模式] 实际执行\n")

    changes = 0

    with engine.begin() as conn:
        print("[1/4] Document.import_mode")
        changes += migrate_document_import_mode(conn, args.dry_run)

        print("[2/4] Problem.analysis_queued_at")
        changes += migrate_problem_analysis_queued_at(conn, args.dry_run)

        print("[3/4] Job.payload_path")
        changes += migrate_job_payload_path(conn, args.dry_run)

        print("[4/4] 回填 Job.payload_path")
        changes += backfill_job_payload_path(conn, args.dry_run)

    print("\n" + "=" * 60)
    if args.dry_run:
        print(f"DRY-RUN 完成：将有 {changes} 处变更")
    else:
        print(f"迁移完成：共 {changes} 处变更")
    print("=" * 60)

    return 0


if __name__ == "__main__":
    sys.exit(main())
