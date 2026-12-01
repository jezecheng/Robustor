"""Stage 测试"""

import pytest

from app.ingest.stages import STAGE_ORDER, STAGES
from app.ingest.stages.base import StageContext, StageResult, fail_result, ok_result


class TestStageOrder:
    """阶段顺序测试"""

    def test_stage_order(self):
        """测试阶段顺序正确"""
        expected = ["render", "detect", "clean", "extract", "draft"]
        assert STAGE_ORDER == expected

    def test_stage_order_length(self):
        """测试阶段数量"""
        assert len(STAGE_ORDER) == 5


class TestStageRegistry:
    """阶段注册表测试"""

    def test_all_stages_registered(self):
        """测试所有阶段已注册"""
        for name in STAGE_ORDER:
            assert name in STAGES, f"Stage {name} not registered"

    def test_stages_have_run_method(self):
        """测试所有阶段有 run 方法"""
        for name in STAGE_ORDER:
            stage = STAGES[name]
            assert hasattr(stage, "run"), f"Stage {name} missing run method"
            assert callable(getattr(stage, "run")), f"Stage {name}.run is not callable"

    def test_stages_have_name(self):
        """测试所有阶段有 name 属性"""
        for name in STAGE_ORDER:
            stage = STAGES[name]
            assert hasattr(stage, "name"), f"Stage {name} missing name attribute"
            assert stage.name == name, f"Stage name mismatch: {stage.name} != {name}"


class TestStageResult:
    """StageResult 测试"""

    def test_ok_result_basic(self):
        """测试基本成功结果"""
        result = ok_result()
        assert result.ok is True
        assert result.warnings == []
        assert result.stats == {}

    def test_ok_result_with_stats(self):
        """测试带统计信息的成功结果"""
        result = ok_result(count=10, duration=1.5)
        assert result.ok is True
        assert result.warnings == []
        assert result.stats["count"] == 10
        assert result.stats["duration"] == 1.5

    def test_fail_result_basic(self):
        """测试基本失败结果"""
        result = fail_result("error message")
        assert result.ok is False
        assert "error message" in result.warnings
        assert result.stats == {}

    def test_fail_result_with_stats(self):
        """测试带统计信息的失败结果"""
        result = fail_result("some error", processed=5, failed=3)
        assert result.ok is False
        assert "some error" in result.warnings
        assert result.stats["processed"] == 5
        assert result.stats["failed"] == 3

    def test_stage_result_is_namedtuple(self):
        """测试 StageResult 是 NamedTuple"""
        result = ok_result()
        assert isinstance(result, tuple)
        assert hasattr(result, "_fields")
        assert result._fields == ("ok", "warnings", "stats")


class TestStageContext:
    """StageContext 测试"""

    def test_stage_context_creation(self, test_db):
        """测试创建 StageContext"""

        def mock_reporter(msg, level):
            pass

        def mock_check_cancelled():
            pass

        ctx = StageContext(
            job_id="test_job",
            document_id="test_doc",
            session=test_db,
            meta={"subject": "math"},
            files=[{"name": "test.png", "data": b"test"}],
            reporter=mock_reporter,
            check_cancelled=mock_check_cancelled,
        )

        assert ctx.job_id == "test_job"
        assert ctx.document_id == "test_doc"
        assert ctx.session is test_db
        assert ctx.meta["subject"] == "math"
        assert len(ctx.files) == 1
        assert callable(ctx.reporter)
        assert callable(ctx.check_cancelled)

    def test_stage_context_is_namedtuple(self, test_db):
        """测试 StageContext 是 NamedTuple"""

        def noop(*args):
            pass

        ctx = StageContext(
            job_id="job",
            document_id=None,
            session=test_db,
            meta={},
            files=[],
            reporter=noop,
            check_cancelled=noop,
        )

        assert isinstance(ctx, tuple)
        assert hasattr(ctx, "_fields")
        expected_fields = (
            "job_id",
            "document_id",
            "session",
            "meta",
            "files",
            "reporter",
            "check_cancelled",
        )
        assert ctx._fields == expected_fields

    def test_stage_context_optional_document_id(self, test_db):
        """测试 document_id 可为 None"""

        def noop(*args):
            pass

        ctx = StageContext(
            job_id="job",
            document_id=None,
            session=test_db,
            meta={},
            files=[],
            reporter=noop,
            check_cancelled=noop,
        )

        assert ctx.document_id is None
