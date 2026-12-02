"""运行期配置：路径与 provider 开关。全部可被环境变量覆盖，便于测试隔离。"""

from __future__ import annotations

import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent          # apps/api/app
API_DIR = APP_DIR.parent                           # apps/api
REPO_ROOT = API_DIR.parents[1]                     # Robustor

# 自动加载本地开发配置（.env.development）
_ENV_FILE = API_DIR / ".env.development"
if _ENV_FILE.exists():
    for line in _ENV_FILE.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip()
            if key and key not in os.environ:  # 不覆盖已设置的环境变量
                os.environ[key] = value

DATA_DIR = Path(os.environ.get("RB_DATA_DIR", REPO_ROOT / "data")).resolve()
TAXONOMY_DIR = Path(os.environ.get("RB_TAXONOMY_DIR", REPO_ROOT / "taxonomy")).resolve()
MEDIA_DIR = DATA_DIR / "media"
UPLOAD_DIR = MEDIA_DIR / "uploads"
PAGE_DIR = MEDIA_DIR / "pages"
CROP_DIR = MEDIA_DIR / "crops"
DEBUG_DIR = DATA_DIR / "debug"
PRIVATE_DIR = DATA_DIR / "private"
ORIGINAL_DIR = PRIVATE_DIR / "originals"
ANSWER_EVIDENCE_DIR = PRIVATE_DIR / "answers"
DB_PATH = Path(os.environ.get("RB_DB_PATH", DATA_DIR / "app.db")).resolve()

FIXTURE_DIR = APP_DIR / "fixtures"
FIXTURE_DEMO_DIR = FIXTURE_DIR / "demo"
CANNED_PATH = FIXTURE_DIR / "canned.json"

MAX_EDGE = int(os.environ.get("RB_MAX_EDGE", "2000"))

# 默认对外端口（容器与生产一致；dev 模式下 vite 代理也指向它）
APP_PORT = int(os.environ.get("RB_PORT", "8888"))

LAYOUT_PROVIDER = os.environ.get("LAYOUT_PROVIDER", "mock")
OCR_PROVIDER = os.environ.get("OCR_PROVIDER", "mock")

PAGE_STATUS = ("pending", "ready", "failed")

# Feature Flags
USE_NEW_INGEST = os.getenv("USE_NEW_INGEST", "true").lower() in ("true", "1", "yes")


def ensure_dirs() -> None:
    for path in (
        DATA_DIR, MEDIA_DIR, UPLOAD_DIR, PAGE_DIR, CROP_DIR, DEBUG_DIR,
        PRIVATE_DIR, ORIGINAL_DIR, ANSWER_EVIDENCE_DIR,
    ):
        path.mkdir(parents=True, exist_ok=True)
