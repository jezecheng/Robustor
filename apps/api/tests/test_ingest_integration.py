"""Ingest 集成测试：验证新旧流程和代理。

需要运行服务：
    cd apps/api && source .venv/bin/activate && uvicorn app.main:app --port 8888

运行测试：
    pytest tests/test_ingest_integration.py -v -s
"""

import pytest
import httpx
import time
from pathlib import Path

API_BASE = "http://localhost:8888/api"
FIXTURE_DIR = Path(__file__).parent.parent / "app" / "fixtures" / "demo"


@pytest.fixture
def http_client():
    """HTTP 客户端，用于集成测试（需要运行服务）"""
    return httpx.Client(base_url=API_BASE, timeout=30.0)


@pytest.fixture
def test_image():
    """返回测试图片路径"""
    img_path = FIXTURE_DIR / "p1.jpg"
    if not img_path.exists():
        pytest.skip(f"测试图片不存在: {img_path}")
    return img_path


def is_server_running():
    """检查服务是否运行"""
    try:
        resp = httpx.get(f"{API_BASE}/exam/ingest/jobs?limit=1", timeout=2.0)
        return resp.status_code == 200
    except Exception:
        return False


class TestNewIngestAPI:
    """测试新 /exam/ingest API"""

    @pytest.fixture(autouse=True)
    def skip_if_no_server(self):
        if not is_server_running():
            pytest.skip("服务未运行，跳过集成测试")

    def test_create_ingest_job(self, http_client, test_image):
        """上传文件创建任务"""
        with open(test_image, "rb") as f:
            resp = http_client.post(
                "/exam/ingest",
                files={"file": ("test.jpg", f, "image/jpeg")},
                data={"mode": "full"},
            )
        assert resp.status_code == 200
        data = resp.json()
        assert "job_id" in data
        assert data["status"] == "queued"
        return data["job_id"]

    def test_get_job_detail(self, http_client, test_image):
        """获取任务详情"""
        # 先创建任务
        with open(test_image, "rb") as f:
            resp = http_client.post(
                "/exam/ingest",
                files={"file": ("test.jpg", f, "image/jpeg")},
                data={"mode": "full"},
            )
        job_id = resp.json()["job_id"]

        # 获取详情
        resp = http_client.get(f"/exam/ingest/jobs/{job_id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == job_id
        assert "status" in data

    def test_job_list(self, http_client):
        """获取任务列表"""
        resp = http_client.get("/exam/ingest/jobs?limit=5")
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)

    def test_cancel_job(self, http_client, test_image):
        """取消任务"""
        # 先创建任务
        with open(test_image, "rb") as f:
            resp = http_client.post(
                "/exam/ingest",
                files={"file": ("test.jpg", f, "image/jpeg")},
                data={"mode": "full"},
            )
        job_id = resp.json()["job_id"]

        # 取消任务
        resp = http_client.post(f"/exam/ingest/jobs/{job_id}/cancel")
        assert resp.status_code == 200


class TestOldExtractAPI:
    """测试旧 /exam/extract API（通过代理）"""

    @pytest.fixture(autouse=True)
    def skip_if_no_server(self):
        if not is_server_running():
            pytest.skip("服务未运行，跳过集成测试")

    def test_extract_problems(self, http_client, test_image):
        """旧 API 上传文件"""
        with open(test_image, "rb") as f:
            resp = http_client.post(
                "/exam/extract",
                files={"file": ("test.jpg", f, "image/jpeg")},
                data={"subject": ""},
            )
        assert resp.status_code == 200
        data = resp.json()
        assert "job_id" in data
        assert data["status"] == "queued"


class TestFeatureFlags:
    """测试 Feature Flag"""

    @pytest.fixture(autouse=True)
    def skip_if_no_server(self):
        if not is_server_running():
            pytest.skip("服务未运行，跳过集成测试")

    def test_get_flags(self, http_client):
        """获取 feature flags"""
        resp = http_client.get("/feature-flags")
        if resp.status_code == 404:
            pytest.skip("Feature flags API 未实现")
        assert resp.status_code == 200
        data = resp.json()
        assert "USE_NEW_INGEST" in data

    def test_set_flag(self, http_client):
        """设置 feature flag"""
        resp = http_client.post("/feature-flags/USE_NEW_INGEST?enabled=true")
        if resp.status_code == 404:
            pytest.skip("Feature flags API 未实现")
        assert resp.status_code == 200


class TestEndToEnd:
    """端到端流程测试"""

    @pytest.fixture(autouse=True)
    def skip_if_no_server(self):
        if not is_server_running():
            pytest.skip("服务未运行，跳过集成测试")

    def test_full_flow(self, http_client, test_image):
        """完整流程：上传 → 等待 → 预览 → 确认"""
        # 1. 上传
        with open(test_image, "rb") as f:
            resp = http_client.post(
                "/exam/ingest",
                files={"file": ("test.jpg", f, "image/jpeg")},
                data={"mode": "full"},
            )
        assert resp.status_code == 200
        job_id = resp.json()["job_id"]

        # 2. 等待完成（最多 60 秒）
        status = "queued"
        for _ in range(30):
            resp = http_client.get(f"/exam/ingest/jobs/{job_id}")
            status = resp.json()["status"]
            if status in ("review", "done", "failed"):
                break
            time.sleep(2)

        # 3. 检查结果
        if status == "failed":
            pytest.fail(f"任务失败: {resp.json().get('error')}")

        # 4. 如果是 review 状态，获取预览
        if status == "review":
            resp = http_client.get(f"/exam/ingest/jobs/{job_id}/preview")
            assert resp.status_code == 200
            preview = resp.json()
            assert "problems" in preview


# ====================
# 单元测试（不依赖服务）
# ====================


class TestIngestModules:
    """测试 ingest 模块导入"""

    def test_import_enqueue(self):
        """导入 enqueue 模块"""
        from app.ingest import enqueue, cancel_job

        assert callable(enqueue)
        assert callable(cancel_job)

    def test_import_payload(self):
        """导入 payload 模块"""
        from app.ingest.payload import save_payload, read_payload

        assert callable(save_payload)
        assert callable(read_payload)

    def test_import_stages(self):
        """导入 stages 模块"""
        from app.ingest.stages import STAGE_ORDER, STAGES

        assert isinstance(STAGE_ORDER, (list, tuple))
        assert isinstance(STAGES, dict)
        # 验证所有 stage 都已注册
        for name in STAGE_ORDER:
            assert name in STAGES, f"Stage {name} 未注册"

    def test_import_feature_flags(self):
        """导入 feature_flags 模块"""
        from app.feature_flags import use_new_ingest, get_all_flags

        assert callable(use_new_ingest)
        assert callable(get_all_flags)


class TestFeatureFlagsUnit:
    """Feature flags 单元测试"""

    def test_get_all_flags(self):
        """获取所有 flags"""
        from app.feature_flags import get_all_flags

        flags = get_all_flags()
        assert isinstance(flags, dict)
        assert "USE_NEW_INGEST" in flags

    def test_use_new_ingest(self):
        """测试 use_new_ingest 返回值"""
        from app.feature_flags import use_new_ingest

        result = use_new_ingest()
        assert isinstance(result, bool)


class TestStageRegistry:
    """Stage 注册测试"""

    def test_all_stages_have_handler(self):
        """所有 stage 都有对应处理函数"""
        from app.ingest.stages import STAGE_ORDER, STAGES

        for stage_name in STAGE_ORDER:
            assert stage_name in STAGES, f"Stage '{stage_name}' 未注册处理函数"
            handler = STAGES[stage_name]
            # Stage 应该有 name 属性和 run 方法
            assert hasattr(handler, "name"), f"Stage '{stage_name}' 没有 name 属性"
            assert hasattr(handler, "run"), f"Stage '{stage_name}' 没有 run 方法"
            assert callable(handler.run), f"Stage '{stage_name}' 的 run 方法不可调用"

    def test_stage_order_not_empty(self):
        """Stage 顺序不为空"""
        from app.ingest.stages import STAGE_ORDER

        assert len(STAGE_ORDER) > 0
