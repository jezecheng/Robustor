"""B2 tests use an isolated SQLite/storage and never a development server."""

from __future__ import annotations

import socket

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("B2 tests must not make network requests")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)


@pytest.fixture
def task_db(tmp_path, monkeypatch):
    from app.ingest import payload
    from app.models import Base
    from app import storage

    root = tmp_path / "data"
    root.mkdir()
    monkeypatch.setattr(payload, "DATA_DIR", root)
    monkeypatch.setattr(payload, "JOBS_DIR", root / "jobs")
    monkeypatch.setattr(storage, "DATA_DIR", root)
    engine = create_engine(f"sqlite:///{root / 'test.db'}", connect_args={"check_same_thread": False, "timeout": 10})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    yield factory, root
    engine.dispose()


@pytest.fixture
def uploads_api(task_db, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.db import get_session
    from app.ingest import queue
    from app.models import User
    from app.routes.auth import hash_password
    from app.routes.uploads import router

    factory, root = task_db
    dispatched = []
    monkeypatch.setattr(queue, "enqueue", lambda job_id: dispatched.append(job_id) or True)
    with factory() as session:
        session.add_all([
            User(id="teacher", username="teacher", password_hash=hash_password("test"), role="admin"),
            User(id="student", username="student", password_hash=hash_password("test"), role="user"),
        ])
        session.commit()

    def sessions():
        with factory() as session:
            yield session

    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.dependency_overrides[get_session] = sessions
    with TestClient(app) as client:
        yield client, factory, root, dispatched


@pytest.fixture
def pdf_bytes():
    import io
    from PIL import Image

    stream = io.BytesIO()
    with Image.new("RGB", (32, 32), "white") as image:
        image.save(stream, format="PDF")
    return stream.getvalue()
