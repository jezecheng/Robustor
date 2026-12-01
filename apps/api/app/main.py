"""FastAPI 装配：/api 路由、/media 静态、单容器部署时托管前端 SPA。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import MEDIA_DIR, REPO_ROOT, ensure_dirs
from .db import SessionLocal, init_db
from .exam.queue import resume_pending
from .exam.analysis_queue import resume_pending_analysis
from .ingest import resume_pending as resume_pending_ingest
from .routes import api_router
from .seeds import seed_all
from .taxonomy import import_taxonomy

logging.basicConfig(level=logging.INFO)

WEB_DIST = REPO_ROOT / "apps" / "web" / "dist"


class SPAStaticFiles(StaticFiles):
    """静态资源优先；前端路由（如 /problems/xxx）回落到 index.html。"""

    async def get_response(self, path: str, scope):
        if path == "api" or path.startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code == 404:
                return await super().get_response("index.html", scope)
            raise


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_dirs()
    init_db()
    seed_all()
    with SessionLocal() as session:
        import_taxonomy(session)
        # 确保管理员账户存在
        from .routes.auth import ensure_admin_user
        ensure_admin_user(session)
        # ---- 一次性历史数据迁移 ----
        # 校对台功能 2025-12 之前不可用，用户上传的试卷 Problem 永远停在
        # status="pending"；但 list_documents / useProblems 现在只显示
        # confirmed。为了不把历史上已经抽好题的数据挡掉，启动时自动把
        # "没有 confirmed、全是 pending" 的老数据升级成 confirmed。
        _migrate_legacy_pending(session)
    resume_pending()
    resume_pending_ingest()
    resume_pending_analysis()
    yield


def _migrate_legacy_pending(session) -> None:
    """一次性迁移：把历史遗留的 pending Problem 升级成 confirmed。

    安全策略（避免误伤新上传的 draft）：
    - 只迁移那些 **所属 Document 创建超过 1 天** 且 Problem 仍是
      pending 的老数据。新上传的 draft（< 1 小时）会被跳过。
    - 如果整个 DB 没有任何 pending，直接跳过。
    """
    from datetime import datetime, timedelta
    from sqlalchemy import func
    from .models import Document, Problem, utcnow

    pending_cnt = (
        session.query(func.count(Problem.id))
        .filter(Problem.status == "pending")
        .scalar()
        or 0
    )
    if pending_cnt == 0:
        logging.getLogger(__name__).info("迁移跳过：没有 pending 记录")
        return

    # 数据库里存的是 naive UTC datetime（utcnow() 返回 datetime.utcnow()）
    cutoff = utcnow() - timedelta(hours=24)

    # 找出所有"Document 创建超过 24h，但 Problem 还是 pending"的老题
    stale_problems = (
        session.query(Problem)
        .join(Document, Document.id == Problem.document_id)
        .filter(
            Problem.status == "pending",
            Document.created_at < cutoff,
        )
        .all()
    )

    if not stale_problems:
        logging.getLogger(__name__).info(
            "迁移跳过：所有 pending 所属 Document 都是 24h 内新上传的（draft 状态正常）"
        )
        return

    ids = [p.id for p in stale_problems]
    updated = (
        session.query(Problem)
        .filter(Problem.id.in_(ids))
        .update({"status": "confirmed"}, synchronize_session=False)
    )
    session.commit()
    logging.getLogger(__name__).warning(
        "历史数据迁移：将 %d 条 Document 创建超过 24h 的 pending Problem"
        "自动升级为 confirmed（校对台旧 bug 导致从来没走 confirm 流程，"
        "这批数据在过滤改严后会被挡掉）",
        updated,
    )


app = FastAPI(
    title="Robustor API",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8888",
        "http://127.0.0.1:8888",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

ensure_dirs()
app.mount("/media", StaticFiles(directory=str(MEDIA_DIR)), name="media")
app.include_router(api_router)


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


# 前端构建产物存在时，同一个端口同时提供页面与接口（Docker 部署路径）。
if (WEB_DIST / "index.html").exists():
    app.mount("/", SPAStaticFiles(directory=str(WEB_DIST), html=True), name="web")
