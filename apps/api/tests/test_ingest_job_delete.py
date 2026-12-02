from datetime import datetime, timedelta, timezone
import shutil

import pytest

from app.db import SessionLocal
from app.ingest.payload import data_path, payload_dir, save_payload, save_source
from app.models import AiUsageLog, Document, Job, JobLog, User, utcnow


def _row_values(row):
    return {column.name: getattr(row, column.name) for column in row.__table__.columns}


@pytest.fixture()
def cancelled_ingest_job(client):
    from app.routes.auth import hash_password

    original = b"test payload"
    with SessionLocal() as session:
        users = [
            User(username="delete-admin", role="admin", password_hash=hash_password("isolated-password")),
            User(username="delete-reader", role="user", password_hash=hash_password("isolated-password")),
        ]
        document = Document(source_name="cancelled.pdf", subject="english", publication_status="draft")
        session.add_all(users + [document])
        session.flush()
        document.original_file_path = save_source(document.id, document.source_name, original)
        job = Job(document_id=document.id, job_kind="ingest", status="cancelled", progress=0.0, error="用户取消")
        session.add(job)
        session.flush()
        started = utcnow()
        usage = AiUsageLog(job_id=job.id, document_id=document.id, record_kind="http_attempt", call_id="kept-history-call",
                           attempt_no=1, status="succeeded", usage_known=True, prompt_tokens=4, completion_tokens=2, total_tokens=6,
                           request_started_at=started, request_finished_at=started + timedelta(milliseconds=10),
                           usage_json={"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6, "cached_tokens": None, "reasoning_tokens": None})
        log = JobLog(job_id=job.id, seq=1, level="warn", message="已取消，保留原文件与请求证据")
        session.add_all([usage, log])
        session.commit()
        job_id, document_id, usage_id, log_id = job.id, document.id, usage.id, log.id
        user_ids = [user.id for user in users]
        original_path = data_path(document.original_file_path)
        snapshots = {(type(row), row.id): _row_values(row) for row in (document, job, usage, log)}

    try:
        save_payload(job_id, files=[("cancelled.pdf", original)], source_name="cancelled.pdf", subject="english")
        folder = payload_dir(job_id)
        yield {
            "job_id": job_id, "snapshots": snapshots, "folder": folder,
            "payload": {path.name: path.read_bytes() for path in folder.iterdir()},
            "original_path": original_path, "original": original,
            "admin": ("delete-admin", "isolated-password"),
            "reader": ("delete-reader", "isolated-password"),
        }
    finally:
        # 只清理本测试在隔离 DB/tmp 中建的 fixture，绝不调用产品级联删除。
        with SessionLocal() as session:
            session.query(AiUsageLog).filter(AiUsageLog.id == usage_id).delete()
            session.query(JobLog).filter(JobLog.id == log_id).delete()
            session.query(Job).filter(Job.id == job_id).delete()
            session.query(Document).filter(Document.id == document_id).delete()
            session.query(User).filter(User.id.in_(user_ids)).delete(synchronize_session=False)
            session.commit()
        shutil.rmtree(payload_dir(job_id), ignore_errors=True)
        original_path.unlink(missing_ok=True)


def _assert_history_preserved(fixture):
    with SessionLocal() as session:
        for (model, row_id), expected in fixture["snapshots"].items():
            row = session.get(model, row_id)
            assert row is not None
            assert _row_values(row) == expected
    assert {path.name: path.read_bytes() for path in fixture["folder"].iterdir()} == fixture["payload"]
    assert fixture["original_path"].read_bytes() == fixture["original"]


@pytest.mark.parametrize("cascade", (False, True))
def test_cancelled_ingest_job_cannot_erase_history(client, cancelled_ingest_job, cascade):
    fixture = cancelled_ingest_job
    response = client.delete(
        f"/api/exam/ingest/jobs/{fixture['job_id']}", params={"cascade": str(cascade).lower()}, auth=fixture["admin"],
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "task_history_preserved"
    _assert_history_preserved(fixture)

    logs = client.get(f"/api/exam/ingest/jobs/{fixture['job_id']}/logs", auth=fixture["admin"])
    assert logs.status_code == 200, logs.text
    items = logs.json()["logs"]
    assert len(items) == 1
    assert (items[0]["seq"], items[0]["level"], items[0]["message"]) == (1, "warn", "已取消，保留原文件与请求证据")
    assert datetime.fromisoformat(items[0]["created_at"]).tzinfo == timezone.utc
    _assert_history_preserved(fixture)


@pytest.mark.parametrize("action", ("logs", "delete"))
@pytest.mark.parametrize("principal,status", (("anonymous", 401), ("reader", 403), ("wrong_password", 401)))
def test_ingest_logs_and_delete_require_admin(client, cancelled_ingest_job, action, principal, status):
    fixture = cancelled_ingest_job
    options = {}
    if principal == "reader":
        options["auth"] = fixture["reader"]
    elif principal == "wrong_password":
        options["auth"] = (fixture["admin"][0], "wrong-password")
    url = f"/api/exam/ingest/jobs/{fixture['job_id']}"
    response = client.get(f"{url}/logs", **options) if action == "logs" else client.delete(url, **options)
    assert response.status_code == status, response.text
    if status == 401:
        assert response.headers["www-authenticate"].startswith("Basic")
    else:
        assert response.json() == {"detail": "需要管理员权限"}
    _assert_history_preserved(fixture)


def test_delete_missing_ingest_job_is_404_without_touching_history(client, cancelled_ingest_job):
    response = client.delete("/api/exam/ingest/jobs/missing-job", auth=cancelled_ingest_job["admin"])
    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "task_not_found"
    _assert_history_preserved(cancelled_ingest_job)
