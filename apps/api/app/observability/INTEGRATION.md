# B3 request auditing contract

M0 models/DTOs are used directly. No private ORM, DTO or migrations are created.

## Core signatures

```python
record_attempt(
    *, meta: AttemptMeta, url: str, payload: dict, headers=None,
    call_id: str | None = None, attempt_no: int = 1,
    store: AttemptStore | None = None, debug_store: DebugStore | None = None,
    price: PriceSpec | None = None, timeout_seconds: float | None = None,
) -> Attempt

send_http(
    url, *, payload, headers, timeout, meta, call_id, attempt_no,
    post=None, store=None, debug_store=None, price=None,
) -> (response, Attempt)

mark_call_business(
    call_id: str, status: str, *, application_status=None, error=None,
    session_factory=None,
) -> int

reusable_response(request_id: str, *, debug_store=None) -> dict | None
capture_calls() -> context manager yielding list[Attempt]
```

`AttemptMeta(scene, provider_name, model, provider_id=None, context=None,
prompt_version=None)`. Worker context is normally supplied by
`tasks.runtime.request_context(job_id, run_id=...)`; it carries M0's `run_id`,
operation/job/document/problem identities and immutable object labels.

`Attempt.request_id / call_id / attempt_no / audit_incomplete` are readable.
Methods: `request_finished(response=None, error=None)`, `json_body()`,
`mark_parse(success, error=None)`, `mark_business(status, application_status=None,
error=None)`. The existing four wrappers call these methods; worker code must not
add another `record_ai_usage` per result.

## Worker usage

```python
with runtime.request_context(job_id, run_id=run_id):
    with capture_calls() as attempts:
        payload = vlm.complete_json(system, user, scene=scene)  # unchanged Prompt
    # B1 guarded content/candidate transaction: commit first, or retain conflict.
    for call_id in {attempt.call_id for attempt in attempts}:
        mark_call_business(call_id, "succeeded", application_status="applied")
```

For conflicts/skips use `failed / skipped` and an explicit application status such
as `conflict / candidate_saved / skipped_locked / stale`. Do not say applied until
the business commit succeeds. `complete_json_with_usage` additionally returns
`request_id / call_id / usage_known / audit_incomplete`, preserving its existing
payload and integer token compatibility fields. Those integer fields must not be
interpreted as free when usage_known is false. An audit gap needs a warning event.

## Integrity and restart

- A fresh independent Session persists `status=started` **before** actual HTTP.
  Failure raises `AuditUnavailable("请求审计暂不可用，未调用模型")`; no transport call.
- Every automatic HTTP retry gets a new request ID, the same call ID, and the next
  attempt number. JSON/body/business/application failures never trigger HTTP retry.
- End-recording retries only local writes. A JobRun finish marks still-open audit
  records unknown/interrupted, retaining unknown finish times. Transport timeouts
  can also have been charged, even when the client has recorded a failure finish.
- HTTP failure, JSON failure, application/business failure are distinguished via
  `http_status / parse_status / application_status / business_status` and the
  controlled response summary. Request states are M0's `started/succeeded/failed/
  unknown/interrupted`, not invented enum values.
- Unknown counters stay null in `usage_json`; old integer columns remain physical
  compatibility storage. Pricing uses `pricing_snapshot / cost_currency`, with
  explicit `cached_input/reasoning_output` included/separate/unknown rules. Cached
  input and reasoning output replace subsets, never add to token totals again.
- Store functions never commit or roll back the caller's business Session. SQLite
  callers must release write transactions before long HTTP work; B3 cannot safely
  auto-commit an old workflow's half-written business state.
- `reusable_response` refuses incomplete/truncated/redacted response content. Even
  complete content still requires B1's version/Lock/publication guard for reuse.

## Integrator-only wiring

Register `routes.tasks / operations / ai_pricing` and retain updated `ai_usage`.
Do not register two handlers for the same AI-usage URL. No route aggregation file
is modified by B3.

Legacy provider `register.py` should pass `provider_id=cfg.get("provider_id")` and
`provider_name=cfg.get("provider_name") or "未命名配置"` to both constructors; B3
added these keyword arguments but does not own `register.py`. Until then, callbacks
enrich the same row (no duplicate), and an unresolved pre-send provider-specific
price stays honestly unknown rather than being guessed after the response.

M0 `TaskListOut` stays a flat list of real root Jobs ordered by operation, with
`TaskOut.detail.root_operation_id` for F1 grouping. No synthetic Operation-as-Job
is emitted. Connectivity tests have nullable operation_id rather than pretending
to be a generate/verify action; M0 has no connection_test OperationKind.

## Filter/cursor defaults

All request/summary filters are one server FilterSpec. Business dates are GMT+8
half-open UTC intervals, by operation_started_at; requests without an operation
honestly fall back to their created_at. Legacy logical rows have no fabricated
attempt number, HTTP timestamps, service IDs or debug snapshots.

Parent request job scopes default include_descendants=true. Events default to a
single Job's local seq; aggregate descendant streams use after_id/JobLog.id and
next_seq=null. The last item.id is the next aggregate cursor.
