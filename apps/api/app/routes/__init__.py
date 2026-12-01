"""路由汇总。"""

from fastapi import APIRouter

from . import (
    ai_usage,
    auth,
    documents,
    exam,
    export,
    ingest,
    jobs,
    problems,
    prompts,
    regions,
    settings,
    stats,
    system,
    tags,
    taxonomy,
    user,
)

api_router = APIRouter(prefix="/api")

for module in (
    auth,
    user,
    documents,
    exam,
    export,
    ingest,
    jobs,
    regions,
    problems,
    prompts,
    tags,
    stats,
    settings,
    system,
    taxonomy,
    ai_usage,
):
    api_router.include_router(module.router)

__all__ = ["api_router"]
