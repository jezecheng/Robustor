from datetime import datetime, timedelta, timezone

import pytest

from app.db import SessionLocal
from app.models import AiUsageLog, User
from app.schemas import AiUsageSummaryV3Out
from app.usage import usage_counts


@pytest.fixture()
def usage_auth(client):
    from app.routes.auth import hash_password

    with SessionLocal() as session:
        users = [
            User(username="usage-admin", role="admin", password_hash=hash_password("isolated-password")),
            User(username="usage-reader", role="user", password_hash=hash_password("isolated-password")),
        ]
        session.add_all(users)
        session.commit()
        user_ids = [user.id for user in users]
    try:
        yield {
            "admin": ("usage-admin", "isolated-password"),
            "reader": ("usage-reader", "isolated-password"),
        }
    finally:
        with SessionLocal() as session:
            session.query(User).filter(User.id.in_(user_ids)).delete(synchronize_session=False)
            session.commit()


START = "2026-01-04T16:00:00Z"  # 东八区 2026-01-05 00:00
END = "2026-01-07T16:00:00Z"  # 东八区 2026-01-08 00:00，半开区间终点
TOKEN_FIELDS = ("prompt_tokens", "completion_tokens", "reasoning_tokens", "cached_tokens", "total_tokens")


@pytest.fixture(params=("http_attempt", "legacy_logical"))
def usage_rows(client, request):
    # 同一旧数据集分别验证新 HTTP 事实和未迁移用量证据的 legacy 行。
    # 不能仅给旧行添加 attempt_no=1 或把默认零当作已知用量。
    with SessionLocal() as session:
        rows = [
            AiUsageLog(
                created_at=datetime(2026, 1, 5, 10, 0, 0),
                job_id="ingest-job-1",
                scene="OCR 识别",
                provider_name="Key A",
                model="vlm-1",
                success=True,
                latency_ms=120,
                prompt_tokens=100,
                completion_tokens=50,
                reasoning_tokens=20,
                cached_tokens=30,
                total_tokens=150,
            ),
            AiUsageLog(
                created_at=datetime(2026, 1, 5, 12, 0, 0),
                scene="知识点打标",
                provider_name="Key B",
                model="chat-1",
                success=False,
                error="HTTP 500",
                latency_ms=80,
                prompt_tokens=0,
                completion_tokens=0,
                reasoning_tokens=0,
                cached_tokens=0,
                total_tokens=0,
            ),
            AiUsageLog(
                created_at=datetime(2026, 1, 7, 2, 0, 0),
                scene="OCR 识别",
                provider_name="Key A",
                model="vlm-1",
                success=True,
                latency_ms=200,
                prompt_tokens=200,
                completion_tokens=100,
                reasoning_tokens=0,
                cached_tokens=0,
                total_tokens=300,
            ),
        ]
        names = ("first", "failed", "last")
        for name, row in zip(names, rows):
            row.record_kind = request.param
            if request.param == "http_attempt":
                row.call_id = f"fixture-call-{name}"
                row.attempt_no = 1
                row.status = "succeeded" if row.success else "failed"
                row.parse_status = "succeeded" if row.success else "failed"
                row.request_started_at = row.created_at
                row.request_finished_at = row.created_at + timedelta(milliseconds=row.latency_ms)
                row.http_status = 200 if row.success else 500
                row.usage_known = True
                row.usage_json = {field: getattr(row, field) for field in TOKEN_FIELDS}
        # 日期筛选不能误纳入 start 之前或恰好位于 exclusive end 的记录。
        outside = [
            AiUsageLog(created_at=datetime.fromisoformat(START).replace(tzinfo=None) - timedelta(microseconds=1), scene="范围外"),
            AiUsageLog(created_at=datetime.fromisoformat(END).replace(tzinfo=None), scene="范围外"),
        ]
        session.add_all(rows + outside)
        session.commit()
        ids = {name: row.id for name, row in zip(names, rows)}
        all_ids = [row.id for row in rows + outside]
    try:
        yield {"record_kind": request.param, "ids": ids}
    finally:
        with SessionLocal() as session:
            session.query(AiUsageLog).filter(AiUsageLog.id.in_(all_ids)).delete(synchronize_session=False)
            session.commit()


def _summary(client, usage_auth, **filters):
    response = client.get(
        "/api/ai-usage/summary", params={"start": START, "end": END, "bucket": "day", **filters},
        auth=usage_auth["admin"],
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == set(AiUsageSummaryV3Out.model_fields)
    assert data["filters"]["time_basis"] == "operation_started_at"
    assert data["filters"]["business_timezone"] == "Asia/Shanghai"
    assert datetime.fromisoformat(data["server_now"]).tzinfo == timezone.utc
    return data


def _assert_counts(totals, *, count, real, succeeded=0, failed=0):
    assert totals["request_count"] == count
    assert totals["http_attempt_count"] == (count if real else 0)
    assert totals["legacy_logical_count"] == (0 if real else count)
    assert totals["succeeded_count"] == (succeeded if real else 0)
    assert totals["failed_count"] == (failed if real else 0)
    assert totals["unknown_usage_count"] == (0 if real else count)
    assert totals["operation_count"] == 0
    assert totals["costs"] == []  # 无价格证据，不能伪造免费/合并币种。


def test_summary_buckets_and_totals(client, usage_rows, usage_auth):
    real = usage_rows["record_kind"] == "http_attempt"
    data = _summary(client, usage_auth)

    totals = data["totals"]
    _assert_counts(totals, count=3, real=real, succeeded=2, failed=1)
    expected_tokens = dict(zip(TOKEN_FIELDS, (300, 150, 20, 30, 450)))
    assert {field: totals[field] for field in TOKEN_FIELDS} == {
        field: value if real else None for field, value in expected_tokens.items()
    }
    if real:
        assert totals["succeeded_count"] / totals["http_attempt_count"] == pytest.approx(2 / 3)
        assert totals["avg_latency_ms"] == pytest.approx(400 / 3, abs=0.5)
    else:
        assert totals["avg_latency_ms"] is None
        # 旧原始列仍存在，但它们不是可证明的 V3 token/HTTP 计数。
        with SessionLocal() as session:
            rows = session.query(AiUsageLog).filter(AiUsageLog.id.in_(usage_rows["ids"].values())).all()
            assert sum(row.total_tokens for row in rows) == 450
            assert all(row.usage_known is None and row.attempt_no is None for row in rows)

    assert [row["bucket"] for row in data["series"]] == [
        "2026-01-05",
        "2026-01-06",
        "2026-01-07",
    ]
    first = data["series"][0]
    _assert_counts(first, count=2, real=real, succeeded=1, failed=1)
    assert first["prompt_tokens"] == (100 if real else None)
    empty = data["series"][1]
    _assert_counts(empty, count=0, real=real)
    assert all(empty[field] == 0 for field in TOKEN_FIELDS)
    _assert_counts(data["series"][2], count=1, real=real, succeeded=1)
    assert data["series"][2]["total_tokens"] == (300 if real else None)

    # 冻结 V3 DTO 没有旧 facets；同等覆盖通过表格/汇总共享的真实筛选契约验证。
    for field, value, count, tokens in (
        ("scene", "OCR 识别", 2, 450), ("scene", "知识点打标", 1, 0),
        ("provider_name", "Key A", 2, 450), ("provider_name", "Key B", 1, 0),
        ("model", "vlm-1", 2, 450), ("model", "chat-1", 1, 0),
    ):
        filtered = _summary(client, usage_auth, **{field: value})
        _assert_counts(filtered["totals"], count=count, real=real, succeeded=count if tokens else 0, failed=0 if tokens else count)
        assert filtered["totals"]["total_tokens"] == (tokens if real else None)
        response = client.get(
            "/api/ai-usage/requests", params={"start": START, "end": END, field: value},
            auth=usage_auth["admin"],
        )
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["filters"] == filtered["filters"]
        assert page["total"] == count == len(page["items"])
        assert all(item[field] == value for item in page["items"])


def test_summary_empty_range(client, usage_rows, usage_auth):
    data = _summary(
        client, usage_auth, start="2026-03-01T00:00:00Z", end="2026-03-02T23:59:59Z",
    )
    _assert_counts(data["totals"], count=0, real=usage_rows["record_kind"] == "http_attempt")
    assert all(data["totals"][field] == 0 for field in TOKEN_FIELDS)
    assert data["totals"]["avg_latency_ms"] is None
    assert [row["bucket"] for row in data["series"]] == ["2026-03-01", "2026-03-02", "2026-03-03"]
    for row in data["series"]:
        _assert_counts(row, count=0, real=usage_rows["record_kind"] == "http_attempt")
        assert all(row[field] == 0 for field in TOKEN_FIELDS)
    response = client.get(
        "/api/ai-usage/requests", params={"start": "2026-03-01T00:00:00Z", "end": "2026-03-02T23:59:59Z"},
        auth=usage_auth["admin"],
    )
    assert response.status_code == 200, response.text
    assert response.json()["items"] == [] and response.json()["total"] == 0


def test_requests_pagination_and_filter(client, usage_rows, usage_auth):
    real = usage_rows["record_kind"] == "http_attempt"
    response = client.get(
        "/api/ai-usage/requests",
        params={"start": START, "end": END, "page": 1, "size": 2},
        auth=usage_auth["admin"],
    )
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 3
    assert data["page"] == 1 and data["size"] == 2
    assert len(data["items"]) == 2
    assert [item["id"] for item in data["items"]] == [usage_rows["ids"]["last"], usage_rows["ids"]["failed"]]
    assert data["items"][0]["scene"] == "OCR 识别"
    assert data["items"][0]["total_tokens"] == (300 if real else None)
    assert datetime.fromisoformat(data["items"][0]["created_at"]) == datetime(2026, 1, 7, 2, tzinfo=timezone.utc)
    assert data["items"][1]["success"] is False
    assert data["items"][1]["error"] == "HTTP 500"
    assert data["items"][1]["status"] == ("failed" if real else "unknown")
    for item in data["items"]:
        assert item["record_kind"] == usage_rows["record_kind"]
        assert item["usage_known"] is (True if real else None)
        assert item["attempt_no"] == (1 if real else None)
        assert item["estimated_cost"] is None and item["pricing_snapshot"] is None
        if real:
            assert item["call_id"] in ("fixture-call-last", "fixture-call-failed")
            assert datetime.fromisoformat(item["request_started_at"]).tzinfo == timezone.utc
            assert datetime.fromisoformat(item["request_finished_at"]) > datetime.fromisoformat(item["request_started_at"])
        else:
            assert item["call_id"] is None
            assert item["request_started_at"] is None and item["request_finished_at"] is None
            assert all(item[field] is None for field in TOKEN_FIELDS)

    response2 = client.get(
        "/api/ai-usage/requests",
        params={"start": START, "end": END, "page": 2, "size": 2},
        auth=usage_auth["admin"],
    )
    assert response2.status_code == 200, response2.text
    page2 = response2.json()
    assert page2["total"] == 3 and page2["page"] == 2 and page2["size"] == 2
    assert len(page2["items"]) == 1
    assert page2["items"][0]["id"] == usage_rows["ids"]["first"]
    assert page2["items"][0]["scene"] == "OCR 识别"
    assert page2["items"][0]["prompt_tokens"] == (100 if real else None)
    assert {item["id"] for item in data["items"] + page2["items"]} == set(usage_rows["ids"].values())

    failed_response = client.get(
        "/api/ai-usage/requests",
        params={"start": START, "end": END, "success": "false"},
        auth=usage_auth["admin"],
    )
    assert failed_response.status_code == 200, failed_response.text
    failed = failed_response.json()
    assert failed["total"] == 1
    assert [item["id"] for item in failed["items"]] == [usage_rows["ids"]["failed"]]
    assert failed["filters"]["request_status"] == "failed"


def test_requests_can_be_filtered_by_job_id(client, usage_rows, usage_auth):
    response = client.get(
        "/api/ai-usage/requests", params={"job_id": "ingest-job-1"}, auth=usage_auth["admin"],
    )
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 1
    assert data["items"][0]["job_id"] == "ingest-job-1"
    assert data["items"][0]["scene"] == "OCR 识别"
    assert data["items"][0]["id"] == usage_rows["ids"]["first"]
    assert data["filters"]["start"] is None and data["filters"]["end"] is None


@pytest.mark.parametrize("endpoint", (
    "/api/ai-usage/summary", "/api/ai-usage/requests", "/api/ai-usage/requests/missing",
    "/api/ai-usage/requests/missing/debug", "/api/ai-usage/requests/missing/debug.zip",
))
@pytest.mark.parametrize("principal,status", (("anonymous", 401), ("reader", 403), ("wrong_password", 401)))
def test_usage_logs_require_admin(client, usage_auth, endpoint, principal, status):
    options = {}
    if principal == "reader":
        options["auth"] = usage_auth["reader"]
    elif principal == "wrong_password":
        options["auth"] = (usage_auth["admin"][0], "wrong-password")
    response = client.get(endpoint, **options)
    assert response.status_code == status, response.text
    if status == 401:
        assert response.headers["www-authenticate"].startswith("Basic")
    else:
        assert response.json() == {"detail": "需要管理员权限"}


@pytest.mark.parametrize("endpoint", ("/api/ai-usage/summary", "/api/ai-usage/requests"))
@pytest.mark.parametrize("filters", (
    {"start": END, "end": START},
    {"start": START, "end": START},
    {"start": START, "end_date": "2026-01-07"},
    {"request_status": "not-a-status"},
    {"success": "false", "request_status": "succeeded"},
))
def test_usage_filters_reject_invalid_ranges_and_conflicts(client, usage_auth, endpoint, filters):
    response = client.get(endpoint, params=filters, auth=usage_auth["admin"])
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "invalid_filter"


def test_unknown_http_usage_is_not_reported_as_zero(client, usage_auth):
    with SessionLocal() as session:
        row = AiUsageLog(record_kind="http_attempt", call_id="unknown-usage-call", attempt_no=1,
                         status="interrupted", usage_known=False)
        session.add(row)
        session.commit()
        row_id = row.id
    try:
        params = {"call_id": "unknown-usage-call"}
        response = client.get("/api/ai-usage/summary", params=params, auth=usage_auth["admin"])
        assert response.status_code == 200, response.text
        totals = response.json()["totals"]
        assert totals["request_count"] == totals["http_attempt_count"] == totals["unknown_usage_count"] == 1
        assert totals["legacy_logical_count"] == totals["succeeded_count"] == totals["failed_count"] == 0
        assert all(totals[field] is None for field in TOKEN_FIELDS)
        response = client.get("/api/ai-usage/requests", params=params, auth=usage_auth["admin"])
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["total"] == 1 and len(page["items"]) == 1
        item = page["items"][0]
        assert item["id"] == row_id and item["status"] == "interrupted" and item["success"] is None
        assert item["usage_known"] is False
        assert all(item[field] is None for field in TOKEN_FIELDS)
        assert item["estimated_cost"] is None
    finally:
        with SessionLocal() as session:
            session.query(AiUsageLog).filter(AiUsageLog.id == row_id).delete()
            session.commit()


def test_usage_hook_records_provider_metadata(client):
    from app.pipeline.providers.register import _usage_hook

    session = SessionLocal()
    session.query(AiUsageLog).delete()
    session.commit()

    hook = _usage_hook(
        session,
        "OCR 识别",
        {"provider_id": "prov-1", "provider_name": "视觉 Key A", "model": "vlm-1"},
        "doc-1",
    )
    assert hook is not None
    hook(
        {
            "success": True,
            "error": None,
            "latency_ms": 42,
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }
    )

    row = session.query(AiUsageLog).one()
    assert row.scene == "OCR 识别"
    assert row.provider_id == "prov-1"
    assert row.provider_name == "视觉 Key A"
    assert row.model == "vlm-1"
    assert row.document_id == "doc-1"
    assert row.total_tokens == 15
    assert row.record_kind == "legacy_logical"
    assert row.attempt_no is None and row.call_id is None
    assert row.usage_known is True
    assert row.usage_json == dict(zip(TOKEN_FIELDS, (10, 5, None, None, 15)))
    session.query(AiUsageLog).delete()
    session.commit()
    session.close()


def test_record_ai_usage_keeps_job_correlation(client, usage_auth):
    from app.usage import record_ai_usage

    session = SessionLocal()
    session.query(AiUsageLog).delete()
    session.commit()
    record_ai_usage(
        session,
        scene="exam_extract",
        provider_name="Test Provider",
        model="vision-test",
        success=True,
        job_id="job-correlation-test",
        usage={"prompt_tokens": 8, "completion_tokens": 3},
    )
    row = session.query(AiUsageLog).one()
    assert row.job_id == "job-correlation-test"
    assert row.total_tokens == 11
    assert row.record_kind == "legacy_logical"
    assert row.attempt_no is None and row.call_id is None
    response = client.get(
        "/api/ai-usage/summary", params={"job_id": row.job_id}, auth=usage_auth["admin"],
    )
    assert response.status_code == 200, response.text
    totals = response.json()["totals"]
    assert totals["request_count"] == totals["legacy_logical_count"] == 1
    assert totals["http_attempt_count"] == totals["unknown_usage_count"] == 0
    assert totals["prompt_tokens"] == 8 and totals["completion_tokens"] == 3 and totals["total_tokens"] == 11
    assert totals["cached_tokens"] is None and totals["reasoning_tokens"] is None
    session.query(AiUsageLog).delete()
    session.commit()
    session.close()


def test_ai_usage_task_id_migration_adds_index(monkeypatch, tmp_path):
    from sqlalchemy import create_engine

    import app.db as db

    legacy_engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with legacy_engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE ai_usage_log (id VARCHAR(32) PRIMARY KEY, scene VARCHAR(32))"
        )
    monkeypatch.setattr(db, "engine", legacy_engine)

    db._migrate_ai_usage_columns()

    with legacy_engine.connect() as connection:
        columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(ai_usage_log)")}
        indexes = {row[1] for row in connection.exec_driver_sql("PRAGMA index_list(ai_usage_log)")}
    assert "job_id" in columns
    assert "ix_ai_usage_log_job_id" in indexes
    legacy_engine.dispose()


def test_chat_provider_reports_usage(monkeypatch):
    from app.pipeline.providers import chat

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [{"message": {"content": '{"ok": true}'}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
            }

    monkeypatch.setattr(chat.httpx, "post", lambda *args, **kwargs: FakeResponse())
    events: list[dict] = []
    provider = chat.ChatProvider(
        api_key="test-key",
        base_url="http://example.test/v1",
        model="chat-1",
        on_usage=events.append,
    )

    assert provider.complete_json("system", "user") == {"ok": True}
    assert events[0]["success"] is True
    assert events[0]["usage"]["completion_tokens"] == 7

    def boom(*args, **kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr(chat.httpx, "post", boom)
    with pytest.raises(RuntimeError):
        provider.complete_json("system", "user")
    assert events[1]["success"] is False
    assert "network down" in events[1]["error"]


def test_usage_counts_supports_provider_variants():
    assert usage_counts(None)["total_tokens"] == 0

    openai = usage_counts(
        {
            "prompt_tokens": 100,
            "completion_tokens": 40,
            "prompt_tokens_details": {"cached_tokens": 60},
            "completion_tokens_details": {"reasoning_tokens": 10},
        }
    )
    assert openai == {
        "prompt_tokens": 100,
        "completion_tokens": 40,
        "reasoning_tokens": 10,
        "cached_tokens": 60,
        "total_tokens": 140,
    }

    deepseek = usage_counts(
        {"prompt_tokens": 50, "completion_tokens": 20, "prompt_cache_hit_tokens": 30}
    )
    assert deepseek["cached_tokens"] == 30
    assert deepseek["total_tokens"] == 70
