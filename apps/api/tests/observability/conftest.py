"""Own fixtures: isolated DB, local ASGI app, fake-only transport, no worker threads."""

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


@pytest.fixture(autouse=True)
def isolated_pool_registry(monkeypatch):
    from app.tasks import dispatcher

    # A previous main-lifespan test installs real pool adapters. Unit fixtures
    # have their own registry rather than weakening production ownership checks.
    monkeypatch.setattr(dispatcher, "_pools", {})


@pytest.fixture(autouse=True)
def prohibit_live_ai(monkeypatch):
    for name in ("VLM_API_KEY", "OPENAI_API_KEY", "CHAT_API_KEY", "AI_API_KEY"):
        monkeypatch.setenv(name, "")

    def blocked(*args, **kwargs):
        raise AssertionError("observability tests must inject a fake AI transport")

    monkeypatch.setattr(httpx, "post", blocked)


@pytest.fixture
def audit_db(tmp_path, monkeypatch):
    import app.config as config
    from app.models import Base

    engine = create_engine(f"sqlite:///{tmp_path / 'audit.db'}", connect_args={"check_same_thread": False, "timeout": 1})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(config, "DEBUG_DIR", tmp_path / "controlled-debug")
    try:
        yield factory
    finally:
        engine.dispose()


@pytest.fixture
def audit_client(audit_db):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.db import get_session
    from app.models import User
    from app.routes import ai_pricing, ai_usage, operations, tasks
    from app.routes.auth import hash_password

    with audit_db() as session:
        session.add_all([
            User(username="b3-admin", role="admin", password_hash=hash_password("fake-password")),
            User(username="b3-reader", role="user", password_hash=hash_password("fake-password")),
        ])
        session.commit()
    app = FastAPI()

    def sessions():
        with audit_db() as session:
            yield session

    app.dependency_overrides[get_session] = sessions
    for router in (ai_usage.router, ai_pricing.router, tasks.router, operations.router):
        app.include_router(router, prefix="/api")
    with TestClient(app) as client:
        yield client
