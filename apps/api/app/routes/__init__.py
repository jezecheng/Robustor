"""路由汇总。"""

from fastapi import APIRouter

from . import (
    ai_usage,
    ai_pricing,
    answers,
    assets,
    auth,
    documents,
    exam,
    export,
    ingest,
    jobs,
    operations,
    pricing,
    problems,
    prompts,
    regions,
    settings,
    stats,
    system,
    tags,
    taxonomy,
    tasks,
    uploads,
    user,
    workflow,
)

api_router = APIRouter(prefix="/api")

for module in (
    auth,
    workflow,
    assets,
    user,
    documents,
    exam,
    export,
    ingest,
    uploads,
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
    ai_pricing,
    pricing,
    tasks,
    operations,
    answers,
):
    api_router.include_router(module.router)

__all__ = ["api_router"]
