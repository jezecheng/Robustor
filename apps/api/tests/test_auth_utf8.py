"""The existing Basic login must agree with the frontend's UTF-8 encoding."""

import base64

import pytest

from app.db import SessionLocal
from app.models import User
from app.routes.auth import hash_password


def header(username, password):
    encoded = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {encoded}"}


@pytest.mark.parametrize("username,password", [("测试老师", "测试密码:päss"), ("latin-test", "pässwörd")])
def test_basic_login_accepts_utf8_credentials(client, username, password):
    with SessionLocal() as session:
        user = User(username=username, password_hash=hash_password(password), role="user")
        session.add(user)
        session.commit()
        user_id = user.id
    try:
        response = client.get("/api/auth/me", headers=header(username, password))
        assert response.status_code == 200, response.text
        assert response.json()["id"] == user_id
        assert response.json()["username"] == username
    finally:
        with SessionLocal() as session:
            session.query(User).filter(User.id == user_id).delete()
            session.commit()


@pytest.mark.parametrize("value", ["Basic !!!", "Basic bm8tc2VwYXJhdG9y", "Basic /zo="])
def test_invalid_basic_encoding_is_rejected_without_echoing_credentials(client, value):
    response = client.get("/api/auth/me", headers={"Authorization": value})
    assert response.status_code == 401
    assert "UTF-8" in response.headers["www-authenticate"]
    assert value not in response.text


def test_existing_ascii_admin_login_still_works(client):
    response = client.get("/api/auth/me", headers=header("admin", "admin123"))
    assert response.status_code == 200
    assert response.json()["role"] == "admin"
