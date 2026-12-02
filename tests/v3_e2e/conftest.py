"""QA-owned fixtures; never import or modify apps/api/tests/conftest.py."""

import json
import os
import socket
from collections import deque
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

@pytest.fixture(scope="session", autouse=True)
def qa_sandbox():
    values = [os.environ.get(name) for name in ("RB_V3_QA_TMP_ROOT", "RB_DATA_DIR", "RB_DB_PATH")]
    if not all(values):
        pytest.fail("Run via scripts/test_v3_e2e.py with --tmp-root or RB_V3_QA_TMP_ROOT")
    tmp_root, data, db = (Path(value).expanduser().resolve() for value in values)
    if (
        not tmp_root.is_dir() or data == tmp_root
        or not data.is_relative_to(tmp_root) or db.parent != data
    ):
        pytest.fail("QA data/database must be isolated inside the supplied scratch root")
    blocked = []
    patch = pytest.MonkeyPatch()
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex

    def reject(*_args, **_kwargs):
        blocked.append("unexpected real transport")
        raise AssertionError("V3 acceptance tests prohibit real network requests")

    async def reject_async(*_args, **_kwargs):
        reject()

    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            reject()
        return original_connect(sock, address)

    def connect_ex(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            reject()
        return original_connect_ex(sock, address)

    patch.setattr(httpx.HTTPTransport, "handle_request", reject)
    patch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reject_async)
    patch.setattr(socket.socket, "connect", connect)
    patch.setattr(socket.socket, "connect_ex", connect_ex)
    yield data
    patch.undo()
    assert not blocked, "Even caught network attempts make acceptance fail"


@pytest.fixture(scope="session")
def qa_app(qa_sandbox):
    from app.main import app

    return app


@pytest.fixture(scope="session")
def require_paths(qa_app):
    paths = qa_app.openapi()["paths"]

    def check(*required):
        missing = sorted(set(required) - paths.keys())
        if missing:
            reason = f"M0/V3 routes not registered: {', '.join(missing)}"
            if os.environ.get("RB_V3_ACCEPTANCE_REQUIRED") == "1":
                pytest.fail(reason)
            pytest.skip(reason)

    return check


@pytest.fixture(scope="session")
def qa_client(require_paths, qa_app):
    require_paths("/api/workflow/documents")
    from fastapi.testclient import TestClient

    with TestClient(qa_app) as client:
        yield client


@pytest.fixture()
def student_auth(qa_client):
    from app.db import SessionLocal
    from app.models import User
    from app.routes.auth import hash_password

    username = f"v3-qa-student-{uuid4().hex}"
    password = "qa-only-password"
    with SessionLocal() as session:
        session.add(User(username=username, password_hash=hash_password(password), role="user"))
        session.commit()
    return username, password


class FakeAI:
    """Explicit response queue; missing fake responses fail, never fall through."""

    def __init__(self):
        self.responses = deque()
        self.calls = []
        self.client = httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request):
        self.calls.append({"method": request.method, "body": json.loads(request.content)})
        assert self.responses, "Bind this scenario's fake AI responses before invoking it"
        status, payload = self.responses.popleft()
        return httpx.Response(status, json=payload, request=request)

    def queue(self, payload, status=200):
        self.responses.append((status, payload))


@pytest.fixture()
def fake_ai(monkeypatch):
    fake = FakeAI()
    # Covers existing ExamVLM, OCR, chat and probe httpx.post entrypoints.
    # If a future provider changes transport, the sandbox fails closed.
    monkeypatch.setattr(httpx, "post", fake.client.post)
    yield fake
    fake.client.close()
