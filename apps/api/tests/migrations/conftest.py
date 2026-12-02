"""Migration tests are offline and use only per-test temporary SQLite files."""

from __future__ import annotations

import importlib.util
import socket
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[4]
SPEC = importlib.util.spec_from_file_location("robustor_migrate_v3", ROOT / "scripts" / "migrate_v3.py")
assert SPEC and SPEC.loader
MIGRATION = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MIGRATION
SPEC.loader.exec_module(MIGRATION)


@pytest.fixture
def migration():
    return MIGRATION


@pytest.fixture(autouse=True)
def offline_only(monkeypatch, tmp_path):
    def blocked(*_args, **_kwargs):
        raise AssertionError("Migration tests must never access the network")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setenv("RB_DATA_DIR", str(tmp_path / "must-not-be-created"))
    monkeypatch.setenv("RB_DB_PATH", str(tmp_path / "must-not-be-created" / "wrong.db"))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
