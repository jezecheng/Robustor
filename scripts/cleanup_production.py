#!/usr/bin/env python3
"""生产环境业务数据清理脚本。

清理范围：
- AI 调用记录（ai_usage_log, ai_operation）
- 任务相关（job, job_run, job_log）
- 试卷/试题（document, problem, page, region, solution, mark, problem_image, problem_tag）
- 答案相关（answer_recognition, answer_evidence, answer_verification）
- 审计日志（audit_event）
- 复习记录（review, user_wrong_problem）

保留范围：
- 用户账号（user）
- AI Provider 配置（ai_provider, ai_config, ai_key）
- AI 价格配置（ai_pricing, price_history）
- 墨迹方案（ink_profile）
- 知识图谱（tag, tag_edge）- 仅保留 taxonomy 导入的，清理 AI 生成的
- 加密密钥（data/secret.key）
- 迁移版本（migration_version）

用法：
    # 预览模式（只显示将清理的数据量，不执行）
    python scripts/cleanup_production.py --preview

    # 执行清理（需要确认）
    python scripts/cleanup_production.py --execute

    # 强制执行（跳过确认，用于自动化）
    python scripts/cleanup_production.py --execute --force

安全措施：
1. 默认只预览，不执行
2. 执行前自动备份数据库
3. 清理后验证核心配置完整性
4. 使用标记文件防止重复执行
"""

from __future__ import annotations

import argparse
import logging
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

# 添加项目路径
SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(PROJECT_ROOT / "apps" / "api"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

# 清理完成标记文件
CLEANUP_MARKER = "cleanup_completed.marker"


def get_counts(session) -> dict[str, int]:
    """获取各表的记录数。"""
    from app.models import (
        AiOperation, AiPricing, AiProvider, AiUsageLog, AnswerEvidence,
        AnswerRecognition, AnswerVerification, AuditEvent, Document, InkProfile,
        Job, JobLog, JobRun, Mark, Page, Problem, ProblemImage, ProblemTag,
        Region, Review, Solution, Tag, TagEdge, User, UserWrongProblem,
    )

    tables = [
        ("user", User),
        ("ai_provider", AiProvider),
        ("ai_pricing", AiPricing),
        ("ink_profile", InkProfile),
        ("tag", Tag),
        ("tag_edge", TagEdge),
        ("document", Document),
        ("problem", Problem),
        ("page", Page),
        ("region", Region),
        ("solution", Solution),
        ("mark", Mark),
        ("problem_image", ProblemImage),
        ("problem_tag", ProblemTag),
        ("job", Job),
        ("job_run", JobRun),
        ("job_log", JobLog),
        ("ai_usage_log", AiUsageLog),
        ("ai_operation", AiOperation),
        ("answer_recognition", AnswerRecognition),
        ("answer_evidence", AnswerEvidence),
        ("answer_verification", AnswerVerification),
        ("audit_event", AuditEvent),
        ("review", Review),
        ("user_wrong_problem", UserWrongProblem),
    ]

    counts = {}
    for name, model in tables:
        try:
            counts[name] = session.query(model).count()
        except Exception as e:
            counts[name] = f"error: {e}"
    return counts


def backup_database(data_dir: Path) -> Path | None:
    """备份数据库文件。"""
    db_path = data_dir / "app.db"
    if not db_path.exists():
        logger.warning("数据库文件不存在，跳过备份")
        return None

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_dir = data_dir / "backups"
    backup_dir.mkdir(exist_ok=True)
    backup_path = backup_dir / f"app.db.backup_{timestamp}"

    # 复制主数据库文件
    shutil.copy2(db_path, backup_path)
    logger.info(f"数据库已备份到: {backup_path}")

    # 复制 WAL 文件（如果存在）
    for suffix in ("-wal", "-shm"):
        wal_path = data_dir / f"app.db{suffix}"
        if wal_path.exists():
            shutil.copy2(wal_path, backup_dir / f"app.db.backup_{timestamp}{suffix}")

    return backup_path


def cleanup_files(data_dir: Path, preview: bool = True) -> dict[str, int]:
    """清理媒体文件目录。"""
    # 要清理的目录
    dirs_to_clean = [
        data_dir / "media" / "pages",      # 页面图片
        data_dir / "media" / "crops",      # 裁剪图片
        data_dir / "media" / "uploads",    # 上传文件
        data_dir / "media" / "answers",    # 答题卡
        data_dir / "media" / "preview",    # 预览
        data_dir / "media" / "exam_jobs",  # 旧任务
        data_dir / "media" / "selective_jobs",  # 选择性任务
        data_dir / "private" / "originals",  # 原始文件
        data_dir / "private" / "answers",    # 答案证据
        data_dir / "debug",                  # 调试文件
        data_dir / "debug" / "ai-requests",  # AI 请求调试
        data_dir / "jobs",                   # 任务载荷
        data_dir / "sources",                # V3 源文件
        data_dir / "work",                   # 工作目录
    ]

    stats = {"directories": 0, "files": 0, "bytes": 0}

    for dir_path in dirs_to_clean:
        if not dir_path.exists():
            continue

        for root, dirs, files in os.walk(dir_path):
            for name in files:
                file_path = Path(root) / name
                stats["files"] += 1
                stats["bytes"] += file_path.stat().st_size

        stats["directories"] += 1

        if not preview:
            try:
                shutil.rmtree(dir_path)
                dir_path.mkdir(parents=True, exist_ok=True)
                logger.info(f"已清理目录: {dir_path}")
            except Exception as e:
                logger.error(f"清理目录失败 {dir_path}: {e}")

    return stats


def cleanup_database(session, preview: bool = True) -> dict[str, int]:
    """清理数据库表。"""
    from sqlalchemy import text

    from app.models import (
        AiOperation, AiUsageLog, AnswerEvidence, AnswerRecognition,
        AnswerVerification, AuditEvent, Document, Job, JobLog, JobRun,
        Mark, Page, Problem, ProblemImage, ProblemTag, Region, Review,
        Solution, Tag, UserWrongProblem,
    )

    # 清理顺序（考虑外键依赖）
    tables_to_clean = [
        # 先清理依赖表
        ("user_wrong_problem", UserWrongProblem, None),
        ("review", Review, None),
        ("audit_event", AuditEvent, None),
        ("job_log", JobLog, None),
        ("job_run", JobRun, None),
        ("answer_verification", AnswerVerification, None),
        ("answer_evidence", AnswerEvidence, None),
        ("answer_recognition", AnswerRecognition, None),
        ("ai_usage_log", AiUsageLog, None),
        ("ai_operation", AiOperation, None),
        ("problem_tag", ProblemTag, None),
        ("mark", Mark, None),
        ("solution", Solution, None),
        ("problem_image", ProblemImage, None),
        ("region", Region, None),
        ("page", Page, None),
        ("job", Job, None),
        ("problem", Problem, None),
        ("document", Document, None),
        # Tag 只清理非 taxonomy 导入的（external_id 为空的用户/AI 生成标签）
        ("tag (user/ai)", Tag, Tag.external_id.is_(None)),
    ]

    deleted = {}

    for name, model, condition in tables_to_clean:
        try:
            query = session.query(model)
            if condition is not None:
                query = query.filter(condition)
            count = query.count()
            deleted[name] = count

            if not preview and count > 0:
                if condition is not None:
                    query.delete(synchronize_session=False)
                else:
                    session.execute(text(f"DELETE FROM {model.__tablename__}"))
                logger.info(f"已清理 {name}: {count} 条记录")

        except Exception as e:
            deleted[name] = f"error: {e}"
            logger.error(f"清理 {name} 失败: {e}")

    if not preview:
        session.commit()
        # 重置自增 ID（SQLite）
        try:
            session.execute(text("DELETE FROM sqlite_sequence WHERE name NOT IN ('user', 'ai_provider', 'ai_pricing', 'ai_key', 'ai_config', 'ink_profile', 'tag', 'tag_edge', 'migration_version', 'price_history')"))
            session.commit()
        except Exception:
            pass

    return deleted


def verify_preserved(session) -> dict[str, bool]:
    """验证保留的数据完整性。"""
    from app.models import AiPricing, AiProvider, InkProfile, Tag, TagEdge, User

    checks = {}

    # 检查管理员账户
    admin = session.query(User).filter(User.username == "admin").first()
    checks["admin_user"] = admin is not None

    # 检查 AI Provider 配置
    providers = session.query(AiProvider).count()
    checks["ai_providers"] = providers >= 0  # 可以为 0

    # 检查墨迹方案
    profiles = session.query(InkProfile).count()
    checks["ink_profiles"] = profiles > 0

    # 检查知识图谱
    taxonomy_tags = session.query(Tag).filter(Tag.external_id.isnot(None)).count()
    checks["taxonomy_tags"] = taxonomy_tags > 0

    edges = session.query(TagEdge).count()
    checks["tag_edges"] = edges >= 0

    return checks


def main():
    parser = argparse.ArgumentParser(description="生产环境业务数据清理")
    parser.add_argument("--preview", action="store_true", help="预览模式，只显示将清理的数据量")
    parser.add_argument("--execute", action="store_true", help="执行清理")
    parser.add_argument("--force", action="store_true", help="跳过确认提示")
    parser.add_argument("--skip-backup", action="store_true", help="跳过数据库备份（不推荐）")
    args = parser.parse_args()

    if not args.preview and not args.execute:
        print("请指定 --preview 或 --execute")
        print("  --preview  预览将清理的数据量")
        print("  --execute  执行清理（会先备份）")
        return 1

    # 初始化
    from app.config import DATA_DIR
    from app.db import SessionLocal, init_db

    init_db()

    # 检查清理标记
    marker_path = DATA_DIR / CLEANUP_MARKER
    if marker_path.exists() and args.execute:
        marker_time = marker_path.read_text().strip()
        logger.warning(f"清理已于 {marker_time} 执行过，跳过")
        logger.info("如需重新清理，请先删除标记文件: " + str(marker_path))
        return 0

    with SessionLocal() as session:
        # 显示当前数据量
        logger.info("=" * 60)
        logger.info("当前数据统计")
        logger.info("=" * 60)
        counts = get_counts(session)
        for name, count in counts.items():
            logger.info(f"  {name}: {count}")

        # 预览文件清理
        logger.info("")
        logger.info("=" * 60)
        logger.info("将清理的文件")
        logger.info("=" * 60)
        file_stats = cleanup_files(DATA_DIR, preview=True)
        logger.info(f"  目录数: {file_stats['directories']}")
        logger.info(f"  文件数: {file_stats['files']}")
        logger.info(f"  总大小: {file_stats['bytes'] / 1024 / 1024:.2f} MB")

        # 预览数据库清理
        logger.info("")
        logger.info("=" * 60)
        logger.info("将清理的数据库记录")
        logger.info("=" * 60)
        db_deleted = cleanup_database(session, preview=True)
        for name, count in db_deleted.items():
            if count and count != 0:
                logger.info(f"  {name}: {count}")
        session.rollback()

        if args.preview:
            logger.info("")
            logger.info("以上为预览，未执行清理。使用 --execute 执行清理。")
            return 0

        # 确认执行
        if not args.force:
            logger.info("")
            logger.warning("⚠️  即将执行清理，此操作不可逆！")
            confirm = input("输入 'YES' 确认执行: ")
            if confirm != "YES":
                logger.info("已取消")
                return 0

        # 备份数据库
        if not args.skip_backup:
            logger.info("")
            logger.info("=" * 60)
            logger.info("备份数据库")
            logger.info("=" * 60)
            backup_path = backup_database(DATA_DIR)
            if backup_path:
                logger.info(f"备份完成: {backup_path}")

        # 执行文件清理
        logger.info("")
        logger.info("=" * 60)
        logger.info("清理文件")
        logger.info("=" * 60)
        cleanup_files(DATA_DIR, preview=False)

        # 执行数据库清理
        logger.info("")
        logger.info("=" * 60)
        logger.info("清理数据库")
        logger.info("=" * 60)
        cleanup_database(session, preview=False)

        # 验证保留数据
        logger.info("")
        logger.info("=" * 60)
        logger.info("验证保留数据")
        logger.info("=" * 60)
        checks = verify_preserved(session)
        all_ok = True
        for name, ok in checks.items():
            status = "✓" if ok else "✗"
            logger.info(f"  {status} {name}")
            if not ok:
                all_ok = False

        if not all_ok:
            logger.error("部分验证失败，请检查！")

        # 写入清理标记
        marker_path.write_text(datetime.now().isoformat())
        logger.info("")
        logger.info(f"清理完成，标记文件: {marker_path}")

        # 显示清理后的数据量
        logger.info("")
        logger.info("=" * 60)
        logger.info("清理后数据统计")
        logger.info("=" * 60)
        counts_after = get_counts(session)
        for name, count in counts_after.items():
            logger.info(f"  {name}: {count}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
