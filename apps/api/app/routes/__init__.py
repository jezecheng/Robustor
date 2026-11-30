"""路由汇总。"""

from fastapi import APIRouter

from . import (
    ai_usage,
    auth,
    documents,
    exam,
    export,
    jobs,
    problems,
    prompts,
    regions,
    settings,
    stats,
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
    jobs,
    regions,
    problems,
    prompts,
    tags,
    stats,
    settings,
    taxonomy,
    ai_usage,
):
    api_router.include_router(module.router)

__all__ = ["api_router"]
