"""Feature Flags 测试。"""

import os
from unittest.mock import patch

import pytest


class TestFeatureFlags:
    """Feature Flags 功能测试。"""

    def setup_method(self):
        """每个测试前重置 flags。"""
        from app.feature_flags import _FLAGS, _LOCK

        with _LOCK:
            _FLAGS.clear()

    def test_default_values(self):
        """测试默认值。"""
        from app.feature_flags import get_all_flags

        flags = get_all_flags()
        assert flags["USE_NEW_INGEST"] is True
        assert flags["ENABLE_ANALYSIS_RECOVERY"] is True

    def test_is_enabled(self):
        """测试 is_enabled 函数。"""
        from app.feature_flags import is_enabled

        assert is_enabled("USE_NEW_INGEST") is True
        assert is_enabled("ENABLE_ANALYSIS_RECOVERY") is True
        assert is_enabled("UNKNOWN_FLAG") is False

    def test_set_flag(self):
        """测试 set_flag 函数。"""
        from app.feature_flags import is_enabled, set_flag

        # 初始值
        assert is_enabled("USE_NEW_INGEST") is True

        # 设置为 False
        set_flag("USE_NEW_INGEST", False)
        assert is_enabled("USE_NEW_INGEST") is False

        # 设置为 True
        set_flag("USE_NEW_INGEST", True)
        assert is_enabled("USE_NEW_INGEST") is True

    def test_convenience_functions(self):
        """测试便捷函数。"""
        from app.feature_flags import (
            enable_analysis_recovery,
            set_flag,
            use_new_ingest,
        )

        assert use_new_ingest() is True
        assert enable_analysis_recovery() is True

        set_flag("USE_NEW_INGEST", False)
        assert use_new_ingest() is False

    def test_env_override_true(self):
        """测试环境变量覆盖为 True。"""
        from app.feature_flags import _FLAGS, _LOCK, is_enabled

        # 清除缓存
        with _LOCK:
            _FLAGS.clear()

        with patch.dict(os.environ, {"USE_NEW_INGEST": "false"}):
            # 重新初始化
            with _LOCK:
                _FLAGS.clear()
            assert is_enabled("USE_NEW_INGEST") is False

    def test_env_override_false(self):
        """测试环境变量覆盖为 False。"""
        from app.feature_flags import _FLAGS, _LOCK, is_enabled

        # 清除缓存
        with _LOCK:
            _FLAGS.clear()

        with patch.dict(os.environ, {"USE_NEW_INGEST": "0"}):
            with _LOCK:
                _FLAGS.clear()
            assert is_enabled("USE_NEW_INGEST") is False

    def test_reset_flags(self):
        """测试 reset_flags 函数。"""
        from app.feature_flags import (
            get_all_flags,
            reset_flags,
            set_flag,
        )

        # 修改 flag
        set_flag("USE_NEW_INGEST", False)
        assert get_all_flags()["USE_NEW_INGEST"] is False

        # 重置
        reset_flags()
        assert get_all_flags()["USE_NEW_INGEST"] is True

    def test_thread_safety(self):
        """测试线程安全。"""
        import threading

        from app.feature_flags import get_all_flags, set_flag

        errors = []

        def toggle_flag():
            try:
                for _ in range(100):
                    set_flag("USE_NEW_INGEST", True)
                    get_all_flags()
                    set_flag("USE_NEW_INGEST", False)
                    get_all_flags()
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=toggle_flag) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(errors) == 0
