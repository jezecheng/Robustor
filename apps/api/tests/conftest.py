import os
import tempfile
from pathlib import Path

import pytest  # noqa: E402

# workflow/ 与 vertical/ 的 V3 用例要求 --basetemp 落在这个已批准的临时目录下
# （它们在各自 conftest 中硬编码了同一路径）。当调用方没有显式传 --basetemp 时，
# 默认指向这里，使 `pytest apps/api/tests -q` 能直接跑通，而无需每次手动带上该参数。
_APPROVED_BASETEMP = Path(
    "/private/var/folders/ms/hth0clgn7m3fjszhn71m7t600000gn/T/opencode"
)

# test_main_wiring 等 V3 用例断言 DATA_DIR 必须落在 basetemp 下（DATA_DIR.is_relative_to
# (tmp_path.parents[1])）。因此隔离数据目录也要放到已批准的 basetemp 下，而不是系统临时目录，
# 否则 RB_DATA_DIR 指向 /T/mb-test-* 时该断言必然失败。
if _APPROVED_BASETEMP.exists():
    _DATA_ROOT = _APPROVED_BASETEMP / "rb-pytest" / "data"
else:
    _DATA_ROOT = Path(tempfile.mkdtemp(prefix="mb-test-")) / "data"
os.environ.setdefault("RB_DATA_DIR", str(_DATA_ROOT))
os.environ.setdefault("RB_DB_PATH", str(_DATA_ROOT / "app.db"))


def pytest_configure(config):
    if config.option.basetemp:
        return
    if not _APPROVED_BASETEMP.exists():
        return
    config.option.basetemp = str(_APPROVED_BASETEMP / "rb-pytest")



@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from app.db import engine
    from app.main import app

    with TestClient(app) as test_client:
        yield test_client
    # app.main 启动的 worker 池与 lifespan 会在共享文件库上留下池化连接，其 WAL 读快照
    # 会阻塞随后直接调用 init_db()/写库的旧测试（如 test_assemble / test_auth_utf8），
    # 表现为 "database is locked"。teardown 时显式释放连接池即可消除这种跨用例争用。
    engine.dispose()


@pytest.fixture()
def admin_auth(client):
    """HTTP Basic credentials for the default admin seeded on app startup."""
    return ("admin", "admin123")


@pytest.fixture()
def user_auth(client):
    """HTTP Basic credentials for a regular (non-admin) login."""
    from app.db import SessionLocal
    from app.models import User, new_id
    from app.routes.auth import hash_password

    username, password = "test-user", "user-pass"
    with SessionLocal() as session:
        if session.query(User).filter(User.username == username).first() is None:
            session.add(
                User(
                    id=new_id(),
                    username=username,
                    display_name=username,
                    password_hash=hash_password(password),
                    role="user",
                    is_active=True,
                )
            )
            session.commit()
    return (username, password)
