import os
from pathlib import Path

import httpx
import pytest


def test_runtime_is_bound_to_qa_worktree_and_temporary_data(qa_sandbox):
    from app import config

    root = Path(__file__).resolve().parents[2]
    assert Path(config.__file__).resolve().is_relative_to(root / "apps/api")
    assert config.DATA_DIR == qa_sandbox
    assert config.DB_PATH.parent == qa_sandbox
    assert os.environ["VLM_API_KEY"] == ""
    assert config.APP_PORT == 0


def test_fake_http_transport_records_attempts_without_sockets(fake_ai):
    fake_ai.queue({"usage": {"prompt_tokens": 0, "completion_tokens": 0}})
    response = httpx.post("https://v3-qa.invalid/v1/chat/completions", json={"model": "qa-only"})
    assert response.status_code == 200
    assert fake_ai.calls == [{"method": "POST", "body": {"model": "qa-only"}}]


def test_v3_core_contract_is_registered(require_paths):
    require_paths(
        "/api/uploads/batches",
        "/api/uploads/batches/{operation_id}/files",
        "/api/uploads/batches/{operation_id}/complete",
        "/api/workflow/documents",
        "/api/workflow/documents/{id}/publish",
        "/api/workflow/documents/{id}/withdraw",
        "/api/workflow/problems/{id}/locks",
        "/api/tasks",
        "/api/operations/{id}",
        "/api/assets/{asset_id}/content",
    )


@pytest.mark.parametrize("path", [
    "/api/workflow/documents", "/api/tasks",
    "/api/ai-usage/requests", "/api/ai-usage/summary",
])
def test_teacher_read_endpoints_require_auth_and_admin(qa_client, student_auth, require_paths, path):
    require_paths(path)
    assert qa_client.get(path).status_code == 401
    assert qa_client.get(path, auth=student_auth).status_code == 403
