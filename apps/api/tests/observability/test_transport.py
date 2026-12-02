from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy.orm import Session

from app.observability.attempts import AttemptMeta, AuditUnavailable, record_attempt, send_http
from app.observability.context import bind_context
from app.observability.debug import DebugStore
from app.observability.pricing import PriceSpec, aggregate_currency_costs, estimate_cost, price_snapshot
from app.observability.usage import normalize_usage


class FakeStore:
    def __init__(self, *, fail_start=False, fail_update=False):
        self.rows = {}
        self.fail_start = fail_start
        self.fail_update = fail_update
        self.updates = 0

    def start(self, fields):
        if self.fail_start:
            raise OSError("local audit unavailable")
        self.rows[fields["id"]] = deepcopy(dict(fields))

    def update(self, request_id, fields):
        self.updates += 1
        if self.fail_update:
            raise OSError("local audit unavailable")
        self.rows[request_id] = deepcopy(dict(fields))


def response(status=200, *, body=None, text=None, headers=None):
    request = httpx.Request("POST", "https://fake.test/v1/chat/completions")
    if text is not None:
        return httpx.Response(status, text=text, request=request, headers=headers)
    return httpx.Response(status, json=body or {"choices": [{"message": {"content": '{"ok": true}'}}],
                                               "usage": {"prompt_tokens": 10, "completion_tokens": 5}},
                          request=request, headers=headers)


def test_durable_start_precedes_dispatch_and_ids_are_scoped(tmp_path):
    store = FakeStore()
    dispatched = []

    def post(*args, **kwargs):
        assert len(store.rows) == 1
        row = next(iter(store.rows.values()))
        assert row["status"] == "started" and row["request_finished_at"] is None
        dispatched.append(kwargs["json"])
        return response(headers={"x-request-id": "provider-123"}, body={"id": "response-456", "choices": [],
                                                                   "usage": {"prompt_tokens": 0, "completion_tokens": 0}})

    with bind_context(operation_id="operation", job_id="job", job_run_id="run", document_id="doc", problem_id="problem"):
        _, attempt = send_http("https://fake.test/v1", payload={"model": "m", "messages": []},
                               headers={"Authorization": "Bearer fake-secret"}, timeout=1,
                               meta=AttemptMeta("scene", "provider", "m"), call_id="logical", attempt_no=1,
                               post=post, store=store, debug_store=DebugStore(tmp_path))
    assert len(dispatched) == 1
    row = store.rows[attempt.request_id]
    assert row["operation_id"] == "operation" and row["run_id"] == "run" and row["problem_id"] == "problem"
    assert row["provider_request_id"] == "provider-123" and row["response_id"] == "response-456"
    assert row["request_finished_at"] is not None and row["usage_known"] is True
    assert row["total_tokens"] == 0
    assert "fake-secret" not in str(DebugStore(tmp_path).read(attempt.request_id))


def test_start_audit_failure_never_sends_http(tmp_path):
    sent = []
    with pytest.raises(AuditUnavailable, match="未调用模型"):
        send_http("https://fake.test", payload={}, headers={}, timeout=1,
                  meta=AttemptMeta("scene", "provider", "m"), call_id="logical", attempt_no=1,
                  post=lambda *a, **k: sent.append(True), store=FakeStore(fail_start=True), debug_store=DebugStore(tmp_path))
    assert sent == []


def test_post_response_audit_failure_only_retries_local_writes(tmp_path):
    store = FakeStore(fail_update=True)
    sent = []

    def post(*args, **kwargs):
        sent.append(True)
        return response()

    _, attempt = send_http("https://fake.test", payload={}, headers={}, timeout=1,
                           meta=AttemptMeta("scene", "provider", "m"), call_id="logical", attempt_no=1,
                           post=post, store=store, debug_store=DebugStore(tmp_path))
    attempt.mark_parse(True)
    assert sent == [True] and store.updates == 6
    assert attempt.audit_incomplete is True
    assert store.rows[attempt.request_id]["request_finished_at"] is None
    store.fail_update = False
    attempt.mark_business("failed", error="save conflict")
    assert sent == [True] and store.rows[attempt.request_id]["request_finished_at"] is not None


def test_http_200_invalid_envelope_and_business_failure_are_separate(tmp_path):
    store = FakeStore()
    _, broken = send_http("https://fake.test", payload={}, headers={}, timeout=1,
                          meta=AttemptMeta("scene", "provider", "m"), call_id="bad-json", attempt_no=1,
                          post=lambda *a, **k: response(text="not JSON"), store=store, debug_store=DebugStore(tmp_path))
    assert store.rows[broken.request_id]["http_status"] == 200
    assert store.rows[broken.request_id]["status"] == "failed"
    assert store.rows[broken.request_id]["usage_known"] is False
    _, good = send_http("https://fake.test", payload={}, headers={}, timeout=1,
                        meta=AttemptMeta("scene", "provider", "m"), call_id="good-json", attempt_no=1,
                        post=lambda *a, **k: response(), store=store, debug_store=DebugStore(tmp_path))
    good.mark_parse(True)
    good.mark_business("failed", error="version conflict")
    assert store.rows[good.request_id]["status"] == "succeeded"
    assert store.rows[good.request_id]["business_status"] == "failed"
    assert store.rows[good.request_id]["success"] is True


def test_exam_http_retries_have_distinct_rows_same_call_and_no_prompt_change(monkeypatch, tmp_path):
    import app.exam.vlm as vlm

    monkeypatch.setattr(vlm, "effective", lambda _: {"api_key": "fake-key", "model": "m", "base_url": "https://fake.test/v1", "provider_name": "p"})
    monkeypatch.setattr(vlm, "RETRY_DELAYS", (0.0, 0.0))
    store = FakeStore()
    seen = []

    def post(*args, **kwargs):
        seen.append(deepcopy(kwargs["json"]))
        if len(seen) == 1:
            return response(503, body={"error": "temporary"})
        if len(seen) == 2:
            raise httpx.ReadTimeout("fake timeout")
        return response()

    model = vlm.ExamVLM(Session(), audit_store=store, debug_store=DebugStore(tmp_path), transport=post,
                        operation_id="op", job_id="job", problem_id="problem")
    result = model.complete_json_with_usage("unchanged system", "unchanged user", scene="exam_analysis")
    rows = list(store.rows.values())
    assert len(rows) == 3 and [r["attempt_no"] for r in rows] == [1, 2, 3]
    assert len({r["call_id"] for r in rows}) == 1 and len({r["id"] for r in rows}) == 3
    assert [r["status"] for r in rows] == ["failed", "failed", "succeeded"]
    assert [r["response_snapshot_json"]["payload"]["failure_kind"] for r in rows] == ["http", "transport", None]
    assert all(payload == seen[0] for payload in seen)
    assert seen[0]["messages"] == [{"role": "system", "content": "unchanged system"},
                                    {"role": "user", "content": [{"type": "text", "text": "unchanged user"}]}]
    assert result.call_id == rows[0]["call_id"] and result.request_id == rows[2]["id"]


def test_exam_json_failure_is_not_retried(monkeypatch, tmp_path):
    import app.exam.vlm as vlm

    monkeypatch.setattr(vlm, "effective", lambda _: {"api_key": "fake-key", "model": "m", "base_url": "https://fake.test/v1"})
    store = FakeStore()
    count = []

    def post(*args, **kwargs):
        count.append(True)
        return response(body={"choices": [{"message": {"content": "not JSON"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}})

    model = vlm.ExamVLM(Session(), audit_store=store, debug_store=DebugStore(tmp_path), transport=post)
    with pytest.raises(RuntimeError):
        model.complete_json("s", "u", scene="page")
    assert count == [True]
    row = next(iter(store.rows.values()))
    assert row["http_status"] == 200 and row["parse_status"] == "failed" and row["total_tokens"] == 15


def test_chat_legacy_callback_enriches_existing_attempt_without_double_record(tmp_path):
    from app.pipeline.providers.chat import ChatProvider
    from app.usage import record_ai_usage

    store = FakeStore()

    def callback(event):
        record_ai_usage(None, scene="legacy scene", provider_name="configured snapshot", provider_id="configured-id", model="m", document_id="doc", **event)

    model = ChatProvider("fake-key", "https://fake.test/v1", "m", on_usage=callback,
                         audit_store=store, debug_store=DebugStore(tmp_path), transport=lambda *a, **k: response())
    assert model.complete_json("s", "u") == {"ok": True}
    assert len(store.rows) == 1
    row = next(iter(store.rows.values()))
    assert row["provider_id"] == "configured-id" and row["provider_name"] == "configured snapshot" and row["document_id"] == "doc"


def test_ocr_and_probe_are_audited_and_base64_not_stored(tmp_path):
    from app.ai_probe import probe
    from app.pipeline.providers.vlm import VlmOcrProvider

    store = FakeStore()
    model = VlmOcrProvider("fake-key", "https://fake.test", "m", audit_store=store,
                           debug_store=DebugStore(tmp_path), transport=lambda *a, **k: response(body={"choices": [{"message": {"content": '{"latex":"42","confidence":0.9}'}}]}))
    assert model.recognize(b"fake-image-bytes", "stem") == ("42", 0.9)
    result = probe("https://fake.test", "m", "fake-key", audit_store=store,
                   debug_store=DebugStore(tmp_path), transport=lambda *a, **k: response(body={"choices": [{"message": {"content": "42"}}]}))
    assert result["ok"] is True and len(store.rows) == 2
    for request_id in store.rows:
        assert "base64," not in str(DebugStore(tmp_path).read(request_id))


def test_debug_ids_reject_path_traversal_and_zip_has_only_logical_names(tmp_path):
    import io
    import zipfile

    store = FakeStore()
    attempt = record_attempt(meta=AttemptMeta("s", "p", "m"), url="https://fake.test", payload={}, store=store, debug_store=DebugStore(tmp_path))
    with pytest.raises(ValueError):
        DebugStore(tmp_path).read("../../private")
    with zipfile.ZipFile(io.BytesIO(DebugStore(tmp_path).zip(attempt.request_id))) as archive:
        assert archive.namelist() == ["request.json"]
        assert str(tmp_path).encode() not in archive.read("request.json")


def test_unknown_pricing_and_usage_are_nullable_and_currency_never_mixed():
    known = normalize_usage({"prompt_tokens": 100, "completion_tokens": 40,
                             "prompt_tokens_details": {"cached_tokens": 60},
                             "completion_tokens_details": {"reasoning_tokens": 10}})
    assert estimate_cost(known, None)["estimated_cost"] is None
    included = {"cached_input": "included", "reasoning_output": "included"}
    inclusive = PriceSpec("p", "m", "USD", Decimal(1), Decimal(2), billing_policy=included)
    assert estimate_cost(known, inclusive)["estimated_cost"] == pytest.approx(0.00018)
    discounted = PriceSpec("p", "m", "USD", Decimal(1), Decimal(2), Decimal("0.5"), Decimal(3),
                           {"cached_input": "separate", "reasoning_output": "separate"})
    assert estimate_cost(known, discounted)["estimated_cost"] == pytest.approx(0.00016)
    assert estimate_cost(normalize_usage(None), inclusive)["estimated_cost"] is None
    assert estimate_cost(normalize_usage({"prompt_tokens": 100, "completion_tokens": 40}), discounted)["estimated_cost"] is None
    original = price_snapshot(inclusive)
    changed = PriceSpec("p", "m", "USD", Decimal(99), Decimal(99), billing_policy=included)
    assert original["input_per_million"] == "1" and price_snapshot(changed)["input_per_million"] == "99"
    costs = aggregate_currency_costs([{"currency": "USD", "estimated_cost": 1}, {"currency": "CNY", "estimated_cost": 2}, {"currency": "USD", "estimated_cost": None}])
    assert costs == [{"currency": "CNY", "estimated_cost": 2.0}, {"currency": "USD", "estimated_cost": 1.0}]
