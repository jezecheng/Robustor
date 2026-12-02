"""Fail-closed pre-send audit; best-effort *local* completion retries, never HTTP.

The store is injectable for fake-transport tests. Production uses M0's AiUsageLog
in a fresh Session for each transaction. No caller business transaction is touched.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Callable, Mapping, Protocol
from uuid import uuid4

import httpx

from .context import TraceContext, current_context, new_call_id, observe_attempt
from .debug import DebugStore, MAX_DEBUG_BYTES
from .pricing import PriceSpec, estimate_cost, lookup_price, price_snapshot
from .redaction import header_secrets, redact, redact_text, redact_url
from .session import SessionFactory, independent_factory
from .time import db_utc, iso_utc, utcnow
from .usage import TOKEN_FIELDS, normalize_usage

logger = logging.getLogger(__name__)


class AuditUnavailable(RuntimeError):
    """The pre-send record was not durable, so the provider was not called."""


@dataclass(frozen=True)
class AttemptMeta:
    scene: str
    provider_name: str
    model: str
    provider_id: str | None = None
    context: TraceContext | None = None
    prompt_version: str | None = None


class AttemptStore(Protocol):
    def start(self, fields: Mapping[str, Any]) -> None: ...
    def update(self, request_id: str, fields: Mapping[str, Any]) -> None: ...


class SessionAttemptStore:
    def __init__(self, session_factory: SessionFactory | None = None):
        self.session_factory = session_factory or independent_factory()

    @staticmethod
    def _model():
        from ..models import AiUsageLog

        required = ("record_kind", "operation_id", "call_id", "attempt_no", "request_started_at",
                    "request_finished_at", "status", "http_status", "provider_request_id", "response_id",
                    "usage_known", "usage_json", "run_id", "pricing_snapshot", "cost_currency",
                    "parse_status", "application_status", "business_status")
        missing = [name for name in required if not hasattr(AiUsageLog, name)]
        if missing:
            raise AuditUnavailable("M0 request-audit fields required: " + ", ".join(missing))
        return AiUsageLog

    @staticmethod
    def _assign(row: Any, fields: Mapping[str, Any]) -> None:
        for name, value in fields.items():
            if not hasattr(type(row), name):
                continue  # Non-ORM debug/algorithm values are stored in controlled files.
            if name.endswith("_at") and isinstance(value, datetime):
                value = db_utc(value)
            if name in TOKEN_FIELDS and value is None:
                column = type(row).__table__.columns[name]
                if not column.nullable:
                    value = 0  # Compatibility storage only; usage_known/API stay unknown.
            setattr(row, name, value)

    def start(self, fields: Mapping[str, Any]) -> None:
        model = self._model()
        with self.session_factory() as session:
            row = model()
            self._assign(row, fields)
            session.add(row)
            session.commit()

    def update(self, request_id: str, fields: Mapping[str, Any]) -> None:
        model = self._model()
        with self.session_factory() as session:
            row = session.get(model, request_id)
            if row is None:
                raise AuditUnavailable("request audit record is missing")
            self._assign(row, fields)
            session.commit()

    def resolve_context(self, context: TraceContext) -> TraceContext:
        from ..models import AiOperation, Document, Job, JobRun, Problem

        with self.session_factory() as session:
            job = session.get(Job, context.job_id) if context.job_id else None
            if context.job_id and job is None:
                raise AuditUnavailable("请求关联任务不存在，未调用模型")
            run = session.get(JobRun, context.run_id or job.current_run_id) if job and (context.run_id or job.current_run_id) else None
            if context.run_id and (run is None or job.current_run_id != context.run_id):
                raise AuditUnavailable("任务执行轮次已变化，未调用模型")
            if run and run.status not in ("running",):
                raise AuditUnavailable("任务已取消或不在执行状态，未调用模型")
            operation_id = context.operation_id or (run.operation_id if run else job.operation_id if job else None)
            if run and context.operation_id and context.operation_id != run.operation_id:
                raise AuditUnavailable("请求关联操作与执行轮次不一致，未调用模型")
            operation = session.get(AiOperation, operation_id) if operation_id else None
            if operation_id and operation is None:
                raise AuditUnavailable("请求关联操作不存在，未调用模型")
            units = (run.work_units or {}) if run else {}
            snapshot = units.get("job_snapshot", {})
            document_id = context.document_id or (job.document_id if job else None)
            problem_id = context.problem_id or (job.problem_id if job else None)
            document = session.get(Document, document_id) if document_id else None
            problem = session.get(Problem, problem_id) if problem_id else None
            return replace(context, operation_id=operation_id, run_id=run.id if run else context.run_id,
                           operation_started_at=context.operation_started_at or (operation.started_at if operation else None),
                           operation_kind=context.operation_kind or (operation.kind if operation else None),
                           document_id=document_id, problem_id=problem_id,
                           document_name=context.document_name or snapshot.get("source_name") or (document.source_name if document else None),
                           problem_number=context.problem_number or snapshot.get("problem_number") or (problem.number if problem else None),
                           subject=context.subject or units.get("subject") or (document.subject if document else None),
                           parent_job_id=context.parent_job_id or (job.parent_job_id if job else None))


def _provider_request_id(headers: Mapping[str, Any], *, secrets: tuple[str, ...] = ()) -> str | None:
    normalized = {str(key).lower(): str(value) for key, value in headers.items()}
    for name in ("x-request-id", "request-id", "openai-request-id", "x-amzn-requestid", "x-ms-request-id", "x-trace-id"):
        if normalized.get(name):
            value = redact_text(normalized[name], secrets=secrets, limit=255)
            return value if value == normalized[name] else None
    return None


class Attempt:
    def __init__(
        self, *, meta: AttemptMeta, call_id: str, attempt_no: int,
        url: str, payload: dict, headers: Mapping[str, str] | None,
        store: AttemptStore, debug_store: DebugStore, price: PriceSpec | None = None,
        now: datetime | None = None, timeout_seconds: float | None = None,
    ):
        if attempt_no < 1:
            raise ValueError("HTTP attempt_no starts at 1")
        self.request_id = uuid4().hex
        self.call_id = call_id
        self.attempt_no = attempt_no
        self.store = store
        self.debug_store = debug_store
        self.price = price
        self.secrets = header_secrets(headers)
        self.started = time.perf_counter()
        self.audit_incomplete = False
        self.body: Any = None
        self.json_error: Exception | None = None
        context = meta.context or current_context()
        if isinstance(store, SessionAttemptStore):
            context = store.resolve_context(context)
        self.meta = replace(meta, context=context)
        started_at = now or utcnow()
        safe_payload = redact(payload, secrets=self.secrets, text_limit=MAX_DEBUG_BYTES // 2)
        rendered_hash = hashlib.sha256(json.dumps(payload.get("messages", []), ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        self.fields: dict[str, Any] = {
            "id": self.request_id, "created_at": started_at,
            "record_kind": "http_attempt", "scene": redact_text(meta.scene, secrets=self.secrets)[:32],
            "provider_id": meta.provider_id, "provider_name": redact_text(meta.provider_name, secrets=self.secrets)[:128],
            "model": redact_text(meta.model, secrets=self.secrets)[:128], "operation_id": context.operation_id,
            "operation_started_at": context.operation_started_at,
            "job_id": context.job_id, "run_id": context.run_id,
            "document_id": context.document_id, "problem_id": context.problem_id,
            "call_id": call_id, "attempt_no": attempt_no,
            "operation_kind": context.operation_kind, "document_name": context.document_name,
            "problem_number": context.problem_number,
            "request_started_at": started_at, "request_finished_at": None,
            "status": "started", "http_status": None, "success": False,
            "parse_status": "pending", "application_status": "pending", "business_status": "pending", "error": None,
            "latency_ms": 0, **normalize_usage(None),
            "usage_json": {key: None for key in TOKEN_FIELDS},
            "pricing_snapshot": price_snapshot(price),
            "cost_currency": price.currency if price else None,
            "billing_policy": dict(price.billing_policy) if price else None,
            "estimated_cost": None, "pricing_known": price is not None,
            "provider_request_id": None, "response_id": None,
            "prompt_hash": rendered_hash, "prompt_version": meta.prompt_version,
            "debug_path": f"ai-requests/{self.request_id}",
            "request_snapshot_json": {
                "temperature": safe_payload.get("temperature"), "max_tokens": safe_payload.get("max_tokens"),
                "seed": safe_payload.get("seed"), "timeout_seconds": timeout_seconds,
                "image_count": sum(1 for message in payload.get("messages", []) if isinstance(message, dict)
                                   for part in (message.get("content") if isinstance(message.get("content"), list) else [])
                                   if isinstance(part, dict) and part.get("type") == "image_url"),
                "url": redact_url(url, secrets=self.secrets), "subject": context.subject,
                "parent_job_id": context.parent_job_id,
            },
            "response_snapshot_json": None,
        }
        # Snapshots and the independent DB transaction must succeed before dispatch.
        try:
            debug_store.write(self.request_id, "request.json", {
                "event": "request_started", "request_id": self.request_id,
                "call_id": call_id, "attempt_no": attempt_no,
                "started_at": iso_utc(started_at), "url": redact_url(url, secrets=self.secrets),
                "headers": redact(headers or {}, secrets=self.secrets), "payload": safe_payload,
                "prompt_hash": rendered_hash, "prompt_version": meta.prompt_version,
            }, secrets=self.secrets)
            store.start(self.fields)
        except Exception as exc:
            raise AuditUnavailable("请求审计暂不可用，未调用模型") from exc

    def _persist(self) -> bool:
        for _ in range(3):  # Retry only the local audit transaction, never the transport.
            try:
                self.store.update(self.request_id, self.fields)
                self.audit_incomplete = False
                try:
                    self.debug_store.write(self.request_id, "metadata.json", {
                        "event": "request_finished" if self.fields.get("request_finished_at") else "request_started",
                        **self.public_fields(), "audit_incomplete": False,
                    }, secrets=self.secrets)
                except Exception:
                    pass  # The DB audit is durable; never resend HTTP for a file failure.
                return True
            except Exception:
                self.audit_incomplete = True
        logger.error("request audit completion unavailable request_id=%s; HTTP is not replayed", self.request_id)
        return False

    def request_finished(self, response: Any = None, *, error: Exception | None = None) -> None:
        self.fields["request_finished_at"] = utcnow()
        self.fields["latency_ms"] = max(0, int((time.perf_counter() - self.started) * 1000))
        if response is None:
            self.fields.update(status="failed", parse_status="not_requested", success=False,
                               error=redact_text(f"{type(error).__name__}: {error}", secrets=self.secrets)[:500])
            safe_response: dict[str, Any] = {"transport_error": self.fields["error"]}
        else:
            code = int(getattr(response, "status_code", 200))
            headers = getattr(response, "headers", {})
            self.fields.update(http_status=code, provider_request_id=_provider_request_id(headers, secrets=self.secrets),
                               status="succeeded" if 200 <= code < 300 else "failed",
                               success=200 <= code < 300)
            try:
                self.body = response.json()
                if not isinstance(self.body, dict):
                    raise ValueError("provider JSON envelope is not an object")
                usage = normalize_usage(self.body.get("usage"))
                self.fields.update(usage)
                self.fields["usage_json"] = {key: usage[key] for key in TOKEN_FIELDS}
                self.fields["response_id"] = redact_text(str(self.body.get("id") or ""), secrets=self.secrets)[:255] or None
                cost = estimate_cost(usage, self.price)
                self.fields.update(cost)
                self.fields["parse_status"] = "pending" if 200 <= code < 300 else "not_requested"
            except Exception as exc:
                self.json_error = exc
                self.fields["parse_status"] = "failed"
                if 200 <= code < 300:
                    self.fields.update(status="failed", success=False)
                self.fields["error"] = redact_text(f"{type(exc).__name__}: {exc}", secrets=self.secrets)[:500]
            if not 200 <= code < 300:
                self.fields["error"] = redact_text(f"HTTP {code}: {getattr(response, 'text', '')}", secrets=self.secrets)[:500]
            safe_response = {"http_status": code, "headers": redact(headers, secrets=self.secrets),
                             "body": self.body if self.json_error is None else {"invalid_json": getattr(response, "text", "")}}
        choices = self.body.get("choices", []) if isinstance(self.body, dict) else []
        first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
        message = first.get("message", {}) if isinstance(first.get("message"), dict) else {}
        self.fields["response_snapshot_json"] = {
            "finish_reason": first.get("finish_reason"),
            "response_text": redact_text(str(message.get("content") or ""), secrets=self.secrets, limit=1000) or None,
            "payload": {"http_status": self.fields.get("http_status"),
                        "failure_kind": "transport" if response is None else "http" if self.fields.get("http_status", 200) >= 300
                        else "json" if self.json_error else None,
                        "external_outcome": "unknown" if response is None and not isinstance(error, (httpx.ConnectError, httpx.ConnectTimeout))
                        else "not_sent" if response is None else "responded",
                        "error": self.fields.get("error")},
        }
        self._persist()
        try:
            self.debug_store.write(self.request_id, "response.json", safe_response, secrets=self.secrets)
            self.debug_store.write(self.request_id, "metadata.json", {
                "event": "request_finished", **self.public_fields(), "audit_incomplete": self.audit_incomplete,
            }, secrets=self.secrets)
        except Exception:
            logger.warning("controlled response snapshot unavailable request_id=%s", self.request_id)

    def json_body(self) -> dict:
        if self.json_error is not None:
            raise self.json_error
        if not isinstance(self.body, dict):
            raise ValueError("provider JSON envelope is not an object")
        if self.body.get("error"):
            self.mark_business("failed", error="provider returned a business error envelope")
            raise RuntimeError("provider returned a business error envelope")
        return self.body

    def mark_parse(self, success: bool, *, error: str | None = None) -> None:
        self.fields["parse_status"] = "succeeded" if success else "failed"
        if self.fields.get("http_status") is not None and 200 <= self.fields["http_status"] < 300:
            self.fields["status"] = "succeeded" if success else "failed"
            self.fields["success"] = success
        if error:
            self.fields["error"] = redact_text(error, secrets=self.secrets)[:500]
            summary = self.fields.get("response_snapshot_json") or {"payload": {}}
            summary.setdefault("payload", {}).update(failure_kind="json", error=self.fields["error"])
            self.fields["response_snapshot_json"] = summary
        self._persist()

    def mark_business(self, status: str, *, application_status: str | None = None, error: str | None = None) -> None:
        self.fields["business_status"] = status
        self.fields["application_status"] = application_status or ("applied" if status == "succeeded" else status)
        if error:
            summary = self.fields.get("response_snapshot_json") or {"payload": {}}
            summary.setdefault("payload", {})["business_error"] = redact_text(error, secrets=self.secrets)[:500]
            self.fields["response_snapshot_json"] = summary
        self._persist()  # Request/HTTP success does not change when application fails.

    def enrich(self, **values: Any) -> None:
        for key, value in values.items():
            if value is not None and key in ("scene", "provider_id", "provider_name", "model", "document_id", "job_id", "problem_id", "operation_id"):
                self.fields[key] = redact_text(value, secrets=self.secrets) if isinstance(value, str) else value
        self._persist()

    def public_fields(self) -> dict[str, Any]:
        return {key: iso_utc(value) if isinstance(value, datetime) else value for key, value in self.fields.items() if key != "debug_path"}


def record_attempt(
    *, meta: AttemptMeta, url: str, payload: dict, headers: Mapping[str, str] | None = None,
    call_id: str | None = None, attempt_no: int = 1, store: AttemptStore | None = None,
    debug_store: DebugStore | None = None, price: PriceSpec | None = None,
    timeout_seconds: float | None = None,
) -> Attempt:
    """Durable request_started. Failure raises AuditUnavailable before HTTP dispatch."""
    selected_store = store or SessionAttemptStore()
    if price is None and isinstance(selected_store, SessionAttemptStore):
        try:
            price = lookup_price(meta.provider_id, meta.model, session_factory=selected_store.session_factory)
        except Exception:
            logger.warning("pricing snapshot unavailable; cost remains unknown")
    attempt = Attempt(meta=meta, call_id=call_id or new_call_id(), attempt_no=attempt_no,
                      url=url, payload=payload, headers=headers, store=selected_store,
                      debug_store=debug_store or DebugStore(), price=price, timeout_seconds=timeout_seconds)
    observe_attempt(attempt)
    return attempt


def send_http(
    url: str, *, payload: dict, headers: Mapping[str, str] | None, timeout: float,
    meta: AttemptMeta, call_id: str, attempt_no: int,
    post: Callable[..., Any] | None = None, store: AttemptStore | None = None,
    debug_store: DebugStore | None = None, price: PriceSpec | None = None,
) -> tuple[Any, Attempt]:
    attempt = record_attempt(meta=meta, url=url, payload=payload, headers=headers,
                              call_id=call_id, attempt_no=attempt_no, store=store,
                              debug_store=debug_store, price=price, timeout_seconds=timeout)
    try:
        response = (post or httpx.post)(url, json=payload, headers=headers, timeout=timeout)
    except Exception as exc:
        attempt.request_finished(exc.response if isinstance(exc, httpx.HTTPStatusError) else None, error=exc)
        # The wrapper can report its legacy callback without duplicating this row.
        try:
            setattr(exc, "robustor_attempt", attempt)
        except Exception:
            pass
        raise
    attempt.request_finished(response)
    if hasattr(response, "extensions"):
        response.extensions["robustor_attempt"] = attempt
    else:
        setattr(response, "robustor_attempt", attempt)
    return response, attempt


def response_attempt(response: Any) -> Attempt | None:
    return getattr(response, "extensions", {}).get("robustor_attempt") or getattr(response, "robustor_attempt", None)


def mark_call_business(call_id: str, status: str, *, application_status: str | None = None, error: str | None = None,
                       session_factory: SessionFactory | None = None) -> int:
    """B2 calls after content commit/rollback; does not commit its business Session."""
    model = SessionAttemptStore._model()
    with (session_factory or independent_factory())() as session:
        rows = session.query(model).filter(model.call_id == call_id, model.status == "succeeded").all()
        for row in rows:
            row.business_status = status
            row.application_status = application_status or ("applied" if status == "succeeded" else status)
            if error:
                summary = dict(row.response_snapshot_json or {})
                summary.setdefault("payload", {})["business_error"] = redact_text(error)[:500]
                row.response_snapshot_json = summary
        session.commit()
        return len(rows)


def reusable_response(request_id: str, *, debug_store: DebugStore | None = None) -> dict | None:
    """Read controlled full response for offline reuse; incomplete/redacted content is refused.

    B2 must still apply the same version/Lock/publication guards. This never sends
    HTTP and is not evidence that content has already been applied.
    """
    try:
        snapshot = (debug_store or DebugStore()).read(request_id)
    except (ValueError, OSError, RuntimeError):
        return None
    response = snapshot.get("response") or {}
    body = response.get("body")
    if response.get("truncated") or not isinstance(body, dict):
        return None
    text = json.dumps(body, ensure_ascii=False)
    if any(marker in text for marker in ("[TRUNCATED]", "[REDACTED]", "[MAX DEPTH]")):
        return None
    return body
