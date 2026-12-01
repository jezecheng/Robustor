#!/usr/bin/env python3
"""快速验证 ingest 流程。

用法：
    cd apps/api && source .venv/bin/activate
    python ../../scripts/verify_ingest.py

或者直接：
    cd Robustor && python scripts/verify_ingest.py
"""

import sys
from pathlib import Path

# 添加项目路径
api_path = Path(__file__).parent.parent / "apps" / "api"
sys.path.insert(0, str(api_path))


def main():
    print("=== Ingest 模块验证 ===\n")

    # 1. 验证导入
    print("[1/4] 验证模块导入...")
    try:
        from app.ingest import enqueue, cancel_job
        from app.ingest.payload import save_payload, read_payload
        from app.ingest.stages import STAGE_ORDER, STAGES
        from app.feature_flags import use_new_ingest, get_all_flags

        print("✓ 所有模块导入成功")
    except ImportError as e:
        print(f"✗ 导入失败: {e}")
        return 1

    # 2. 验证 stages
    print("\n[2/4] 验证 stages...")
    print(f"  Stage 顺序: {STAGE_ORDER}")
    for name in STAGE_ORDER:
        if name in STAGES:
            print(f"  ✓ {name}")
        else:
            print(f"  ✗ {name} 未注册")
            return 1

    # 3. 验证 feature flags
    print("\n[3/4] 验证 feature flags...")
    flags = get_all_flags()
    print(f"  当前 flags: {flags}")
    print(f"  use_new_ingest(): {use_new_ingest()}")

    # 4. 验证数据库模型
    print("\n[4/4] 验证数据库模型...")
    try:
        from app.models import Document, Problem, Job

        has_import_mode = hasattr(Document, "import_mode")
        has_analysis_queued_at = hasattr(Problem, "analysis_queued_at")
        has_payload_path = hasattr(Job, "payload_path")

        print(f"  Document.import_mode: {has_import_mode}")
        print(f"  Problem.analysis_queued_at: {has_analysis_queued_at}")
        print(f"  Job.payload_path: {has_payload_path}")

        if not has_import_mode:
            print("  ⚠ Document.import_mode 未定义（可选）")
        if not has_analysis_queued_at:
            print("  ⚠ Problem.analysis_queued_at 未定义（可选）")
        if not has_payload_path:
            print("  ⚠ Job.payload_path 未定义（可选）")
    except ImportError as e:
        print(f"  ⚠ 模型导入失败: {e}")

    print("\n=== 验证完成 ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
