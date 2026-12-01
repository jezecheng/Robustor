#!/usr/bin/env python3
"""清理废弃代码。

在确认无问题后运行此脚本删除废弃文件。

废弃模块的引用情况（2024-01 统计）：

pipeline/ 目录：
- ai_probe.py：引用 chat_endpoint（可迁移到独立工具模块）
- jobs.py：引用 STAGE_ORDER, run_pipeline（旧流水线，仅兼容旧任务使用）
- exam/vlm.py：引用 chat_endpoint, parse_json_object（可迁移到独立工具模块）

exam/selective_queue.py：
- routes/exam.py：多处引用（旧流程兼容层，Feature Flag 控制）

清理步骤：
1. 确保 USE_NEW_INGEST=true 已运行一段时间无问题
2. 移除 routes/exam.py 中的 Feature Flag 分支
3. 迁移 chat_endpoint/parse_json_object 到独立工具模块
4. 运行此脚本删除废弃文件
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

# 定位项目根目录
SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
API_APP_DIR = PROJECT_ROOT / "apps" / "api" / "app"

# 废弃路径列表
# 注释掉的项表示暂时保留（有活跃引用或旧任务仍在使用）
DEPRECATED_PATHS = [
    # 旧流水线模块 - 仍被 jobs.py/ai_probe.py/exam/vlm.py 引用
    # API_APP_DIR / "pipeline",

    # 旧 selective 队列 - 仍被 routes/exam.py 引用（Feature Flag 兼容层）
    # API_APP_DIR / "exam" / "selective_queue.py",
]

# 可安全删除的路径（无引用或已确认可删除）
SAFE_TO_DELETE = [
    # 在此添加已确认可删除的文件/目录
]


def check_references(path: Path) -> list[str]:
    """检查指定路径是否还有引用。返回引用该路径的文件列表。"""
    import subprocess

    if not path.exists():
        return []

    # 获取模块名（用于 grep）
    if path.is_dir():
        module_name = path.name
    else:
        module_name = path.stem

    # 在 app 目录中搜索引用
    result = subprocess.run(
        ["grep", "-r", "-l", module_name, str(API_APP_DIR)],
        capture_output=True,
        text=True,
    )

    refs = []
    for line in result.stdout.strip().split("\n"):
        if not line:
            continue
        # 排除 __pycache__ 和自身
        if "__pycache__" in line:
            continue
        ref_path = Path(line)
        if ref_path == path or (path.is_dir() and ref_path.is_relative_to(path)):
            continue
        refs.append(line)

    return refs


def delete_path(path: Path, dry_run: bool = True) -> bool:
    """删除指定路径。dry_run=True 时只打印不执行。"""
    if not path.exists():
        print(f"⚠️  不存在: {path}")
        return False

    # 检查引用
    refs = check_references(path)
    if refs:
        print(f"❌ 有引用: {path}")
        for ref in refs[:5]:  # 最多显示 5 个
            print(f"   - {ref}")
        if len(refs) > 5:
            print(f"   ... 还有 {len(refs) - 5} 个引用")
        return False

    if dry_run:
        print(f"🔍 可删除: {path}")
        return True

    if path.is_dir():
        shutil.rmtree(path)
        print(f"✅ 已删除目录: {path}")
    else:
        path.unlink()
        print(f"✅ 已删除文件: {path}")
    return True


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="清理废弃代码")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="实际执行删除（默认只检查不删除）",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="强制删除（即使有引用也删除）",
    )
    parser.add_argument(
        "--check-all",
        action="store_true",
        help="检查所有废弃路径（包括注释掉的）",
    )
    args = parser.parse_args()

    dry_run = not args.execute
    if dry_run:
        print("🔍 检查模式（使用 --execute 实际删除）\n")
    else:
        print("⚠️  执行删除模式\n")

    # 检查所有废弃路径
    paths_to_check = SAFE_TO_DELETE.copy()
    if args.check_all:
        paths_to_check.extend([
            API_APP_DIR / "pipeline",
            API_APP_DIR / "exam" / "selective_queue.py",
        ])

    if not paths_to_check:
        print("ℹ️  没有待处理的废弃路径")
        print("\n提示：在 SAFE_TO_DELETE 列表中添加确认可删除的路径")
        print("      或使用 --check-all 检查所有废弃模块的引用情况")
        return 0

    success_count = 0
    fail_count = 0

    for path in paths_to_check:
        if args.force:
            if not dry_run:
                if path.exists():
                    if path.is_dir():
                        shutil.rmtree(path)
                    else:
                        path.unlink()
                    print(f"✅ 强制删除: {path}")
                    success_count += 1
            else:
                print(f"🔍 将强制删除: {path}")
                success_count += 1
        else:
            if delete_path(path, dry_run=dry_run):
                success_count += 1
            else:
                fail_count += 1

    print(f"\n📊 结果: {success_count} 可删除, {fail_count} 有引用")

    if dry_run and success_count > 0:
        print("\n使用 --execute 执行实际删除")

    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
