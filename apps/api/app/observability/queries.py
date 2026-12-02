"""Shared filtered request reads and SQL aggregates; no public DTO definitions here."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from .filters import FilterSpec, operation_time_expression, request_query
from .redaction import redact, redact_text
from .time import BUSINESS_TZ, aware_utc, iso_utc
from .usage import TOKEN_FIELDS


def _cost_expression(columns: Any):
    """An explicit amount is still unknown without a usable currency/rate policy."""
    snapshot = columns.pricing_snapshot
    policy = snapshot["billing_policy"]
    usage = columns.usage_json
    has_json = func.json_type(usage) == "object"
    prompt = case((has_json, usage["prompt_tokens"].as_integer()), else_=columns.prompt_tokens)
    completion = case((has_json, usage["completion_tokens"].as_integer()), else_=columns.completion_tokens)
    cached = _token_expression(columns, "cached_tokens")
    reasoning = _token_expression(columns, "reasoning_tokens")
    cache_policy = policy["cached_input"].as_string()
    reasoning_policy = policy["reasoning_output"].as_string()
    eligible = (columns.usage_known.is_(True) & (func.json_type(snapshot) == "object") &
                (snapshot["currency"].as_string() == columns.cost_currency) &
                prompt.is_not(None) & completion.is_not(None) &
                snapshot["input_per_million"].as_string().is_not(None) & snapshot["output_per_million"].as_string().is_not(None) &
                cache_policy.in_(["included", "separate"]) & reasoning_policy.in_(["included", "separate"]) &
                ((cache_policy == "included") | (cached.is_not(None) & snapshot["cached_input_per_million"].as_string().is_not(None))) &
                ((reasoning_policy == "included") | (reasoning.is_not(None) & snapshot["reasoning_output_per_million"].as_string().is_not(None))))
    return case((eligible, columns.estimated_cost), else_=None)


def _token_expression(columns: Any, field: str):
    from ..models import AiUsageLog

    value = columns[field]
    json_value = columns.usage_json[field].as_integer()
    parent = "prompt_tokens" if field == "cached_tokens" else "completion_tokens"
    if field in ("cached_tokens", "reasoning_tokens") and not AiUsageLog.__table__.columns[field].nullable:
        # Old default-zero detail columns cannot prove that a detail was reported.
        fallback = case((value > 0, value), ((columns[parent] == 0), 0), else_=None)
    else:
        fallback = value
    fact = case((func.json_type(columns.usage_json) == "object", json_value), else_=fallback)
    return case((columns.usage_known.is_(True), fact), else_=None)


def _base(session: Session, spec: FilterSpec):
    from ..models import AiUsageLog

    return request_query(session, spec).with_entities(
        *AiUsageLog.__table__.columns, operation_time_expression().label("operation_time")
    ).subquery()


def _aggregate_expressions(columns: Any) -> list[Any]:
    real = columns.record_kind == "http_attempt"
    legacy = (columns.record_kind != "http_attempt") | columns.record_kind.is_(None)
    expressions = [
        func.count().label("records"),
        func.sum(case((real, 1), else_=0)).label("requests"),
        func.sum(case((legacy, 1), else_=0)).label("legacy_logical_records"),
        func.count(func.distinct(columns.operation_id)).label("operations"),
        func.sum(case((real & (columns.status == "succeeded"), 1), else_=0)).label("success"),
        func.sum(case((real & (columns.status == "failed"), 1), else_=0)).label("failed"),
        func.sum(case((real & columns.status.in_(["pending", "started", "unknown", "interrupted"]), 1), else_=0)).label("pending_or_uncertain"),
        func.sum(case((legacy & columns.success.is_(True), 1), else_=0)).label("legacy_success"),
        func.sum(case((legacy & columns.success.is_(False), 1), else_=0)).label("legacy_failed"),
        func.sum(case((columns.usage_known.is_(True), 1), else_=0)).label("known_usage_records"),
        func.sum(case((_cost_expression(columns).is_(None), 1), else_=0)).label("unknown_cost_records"),
        func.avg(case((real & columns.request_started_at.is_not(None) & columns.request_finished_at.is_not(None), columns.latency_ms), else_=None)).label("avg_latency_ms"),
    ]
    for field in TOKEN_FIELDS:
        expression = _token_expression(columns, field)
        expressions.extend([func.sum(expression).label("known_" + field),
                            func.sum(case((expression.is_(None), 1), else_=0)).label("unknown_" + field + "_records")])
    return expressions


def _totals(row: Any) -> dict[str, Any]:
    values = dict(row._mapping)
    result: dict[str, Any] = {}
    for field in ("records", "requests", "legacy_logical_records", "operations", "success", "failed", "pending_or_uncertain",
                  "legacy_success", "legacy_failed", "known_usage_records", "unknown_cost_records"):
        result[field] = int(values.get(field) or 0)
    finished = result["success"] + result["failed"]
    result["success_rate"] = round(result["success"] / finished, 4) if finished else None
    result["avg_latency_ms"] = round(float(values["avg_latency_ms"])) if values.get("avg_latency_ms") is not None else None
    result["unknown_usage_records"] = result["records"] - result["known_usage_records"]
    for field in TOKEN_FIELDS:
        known = int(values.get("known_" + field) or 0)
        unknown = int(values.get("unknown_" + field + "_records") or 0)
        result[field] = None if unknown else known
        result["known_" + field] = known
        result["unknown_" + field + "_records"] = unknown
    return result


def _bucket_labels(start: datetime | None, end: datetime | None, bucket: str) -> list[str]:
    if start is None or end is None or start >= end:
        return []
    first = aware_utc(start).astimezone(BUSINESS_TZ)
    last = (aware_utc(end) - timedelta(microseconds=1)).astimezone(BUSINESS_TZ)
    if bucket == "month":
        labels = []
        year, month = first.year, first.month
        while (year, month) <= (last.year, last.month):
            labels.append(f"{year:04d}-{month:02d}")
            if len(labels) > 1200:
                raise HTTPException(422, detail={"code": "range_too_large", "detail": "请选择更短的日期范围"})
            month += 1
            if month > 12:
                year, month = year + 1, 1
        return labels
    if (last.date() - first.date()).days > 3660:
        raise HTTPException(422, detail={"code": "range_too_large", "detail": "按日趋势范围过长，请改用按月"})
    return [(first.date() + timedelta(days=index)).isoformat() for index in range((last.date() - first.date()).days + 1)]


def usage_summary(session: Session, spec: FilterSpec, *, bucket: str | None = None) -> dict[str, Any]:
    base = _base(session, spec)
    columns = base.c
    start, end = spec.start, spec.end
    if start is None or end is None:
        bounds = session.query(func.min(columns.operation_time), func.max(columns.operation_time)).one()
        start = aware_utc(bounds[0]) if bounds[0] else None
        end = aware_utc(bounds[1]) + timedelta(microseconds=1) if bounds[1] else None
    if bucket is None:
        bucket = "month" if start and end and end - start > timedelta(days=92) else "day"
    if bucket not in ("day", "month"):
        raise HTTPException(422, detail={"code": "invalid_bucket", "detail": "bucket 必须为 day 或 month"})
    totals = _totals(session.query(*_aggregate_expressions(columns)).one())
    cost = _cost_expression(columns)
    currencies = session.query(columns.cost_currency, func.sum(cost),
                                func.count(cost), func.count()).filter(
        columns.cost_currency.is_not(None)).group_by(columns.cost_currency).order_by(columns.cost_currency).all()
    costs = [{"currency": currency, "estimated_cost": float(amount) if amount is not None and known == count else None,
              "known_estimated_cost": float(amount) if amount is not None else None,
              "known_records": int(known), "unknown_records": int(count - known)}
             for currency, amount, known, count in currencies]
    totals["costs_by_currency"] = costs
    totals["currency"] = costs[0]["currency"] if len(costs) == 1 else None
    totals["estimated_cost"] = costs[0]["estimated_cost"] if len(costs) == 1 and not totals["unknown_cost_records"] else None
    fmt = "%Y-%m-%d" if bucket == "day" else "%Y-%m"
    label = func.strftime(fmt, columns.operation_time, "+8 hours")
    grouped = session.query(label.label("bucket"), *_aggregate_expressions(columns)).group_by(label).all()
    by_bucket = {str(row._mapping["bucket"]): _totals(row) for row in grouped}
    bucket_cost_rows = session.query(label, columns.cost_currency, func.sum(cost), func.count(cost), func.count()).filter(
        columns.cost_currency.is_not(None)).group_by(label, columns.cost_currency).all()
    bucket_costs: dict[str, list[dict[str, Any]]] = {}
    for bucket_label, currency, amount, priced, count in bucket_cost_rows:
        bucket_costs.setdefault(str(bucket_label), []).append({"currency": currency,
            "estimated_cost": amount if amount is not None and priced == count else None,
            "priced_request_count": int(priced), "unpriced_request_count": int(count - priced)})
    empty = {"records": 0, "requests": 0, "legacy_logical_records": 0, "operations": 0,
             "success": 0, "failed": 0, "pending_or_uncertain": 0, "success_rate": None,
             **{field: 0 for field in TOKEN_FIELDS}}
    series = [{"bucket": value, **by_bucket.get(value, empty)} for value in _bucket_labels(start, end, bucket)]
    facets = {}
    for name, column in (("scenes", columns.scene), ("providers", columns.provider_name), ("models", columns.model)):
        token = _token_expression(columns, "total_tokens")
        rows = session.query(column, func.count(), func.sum(case((columns.record_kind == "http_attempt", 1), else_=0)),
                             func.sum(token), func.sum(case((token.is_(None), 1), else_=0))).group_by(column).order_by(func.count().desc(), column).all()
        facets[name] = [{"value": str(value) if value else "未记录", "records": int(records), "requests": int(requests or 0),
                         "legacy_logical_records": int(records - (requests or 0)),
                         "total_tokens": None if unknown else int(tokens or 0), "known_total_tokens": int(tokens or 0)}
                        for value, records, requests, tokens, unknown in rows]
    def v3_totals(values: dict[str, Any], costs: Any = None) -> dict[str, Any]:
        return {"request_count": values.get("records", 0), "http_attempt_count": values.get("requests", 0),
                "legacy_logical_count": values.get("legacy_logical_records", 0),
                "operation_count": values.get("operations", 0), "succeeded_count": values.get("success", 0),
                "failed_count": values.get("failed", 0), "unknown_usage_count": values.get("unknown_usage_records", 0),
                **{field: values.get(field) for field in TOKEN_FIELDS},
                "avg_latency_ms": values.get("avg_latency_ms"), "costs": costs or []}
    v3_costs = [{"currency": value["currency"], "estimated_cost": value["estimated_cost"],
                 "priced_request_count": value["known_records"], "unpriced_request_count": value["unknown_records"]} for value in costs]
    return {"start": iso_utc(start), "end": iso_utc(end), "bucket": bucket, "filters": spec.public(),
            "time_basis": "operation_started_at", "legacy_time_basis": "created_at_if_no_operation",
            "totals": v3_totals(totals, v3_costs), "series": [{"bucket": value["bucket"], **v3_totals(value, bucket_costs.get(value["bucket"], []))} for value in series],
            "server_now": iso_utc(datetime.now().astimezone()), "diagnostics": totals, **facets}


def request_out(row: Any, operation: Any = None) -> dict[str, Any]:
    kind = "http_attempt" if row.record_kind == "http_attempt" else "legacy_logical"
    real = kind == "http_attempt"
    operation_start = row.operation_started_at or (operation.started_at if operation else None)
    usage_known = row.usage_known
    counts = {}
    for field in TOKEN_FIELDS:
        value = getattr(row, field)
        if usage_known is not True:
            value = None
        if field in ("cached_tokens", "reasoning_tokens") and value == 0:
            parent = row.prompt_tokens if field == "cached_tokens" else row.completion_tokens
            if parent and not type(row).__table__.columns[field].nullable:
                value = None
        counts[field] = value
    if usage_known is True and isinstance(row.usage_json, dict):
        counts = {field: row.usage_json.get(field) for field in TOKEN_FIELDS}
    request_started = row.request_started_at if real else None
    result = {
        "id": row.id, "created_at": iso_utc(row.created_at), "record_kind": kind,
        "operation_id": row.operation_id, "operation_started_at": iso_utc(operation_start),
        "filter_time_basis": "operation_started_at" if operation_start else "legacy_created_at" if not real else "request_without_operation",
        "request_started_at": iso_utc(request_started), "request_finished_at": iso_utc(row.request_finished_at) if real else None,
        "call_id": row.call_id if real else None, "attempt_no": row.attempt_no if real else None,
        "job_id": row.job_id, "problem_id": row.problem_id, "document_id": row.document_id,
        "run_id": row.run_id, "document_name": row.document_name, "problem_number": row.problem_number,
        "operation_kind": row.operation_kind,
        "scene": row.scene, "provider_id": row.provider_id, "provider_name": row.provider_name,
        "provider_request_id": row.provider_request_id if real else None,
        "response_id": row.response_id if real else None, "model": row.model,
        "status": row.status if real and row.status in ("pending", "started", "succeeded", "failed", "unknown", "interrupted") else "unknown",
        "http_status": row.http_status if real else None,
        "parse_status": row.parse_status if real else "unknown",
        "application_status": row.application_status if real else None,
        "business_status": row.business_status if real else None,
        "success": bool(row.success), "error": redact_text(row.error) if row.error else None,
        "latency_ms": row.latency_ms if row.request_finished_at or not real else None,
        "usage_known": usage_known, **counts,
        "usage_snapshot": row.usage_json,
        "estimated_cost": row.estimated_cost, "cost_currency": row.cost_currency,
        "billing_policy": row.billing_policy, "pricing_known": row.pricing_snapshot is not None,
        "pricing_snapshot": redact(row.pricing_snapshot),
        "prompt_hash": row.prompt_hash, "prompt_version": row.prompt_version,
        "request_parameters": redact(getattr(row, "request_snapshot_json", None) or {}),
        "response": redact(row.response_snapshot_json),
    }
    from .debug import DebugStore

    debug_store = DebugStore()
    result["has_debug"] = bool(real and row.debug_path and debug_store.exists(row.id))
    result["debug_url"] = f"/api/ai-usage/requests/{row.id}/debug" if result["has_debug"] else None
    result["debug_zip_url"] = f"/api/ai-usage/requests/{row.id}/debug.zip" if result["has_debug"] else None
    if row.pricing_snapshot:
        from .pricing import estimate_cost, price_spec
        try:
            pricing = price_spec(row.pricing_snapshot)
            if pricing.currency != row.cost_currency or estimate_cost({**counts, "usage_known": usage_known}, pricing)["estimated_cost"] is None:
                result["estimated_cost"] = None
        except (ValueError, TypeError):
            result.update(pricing_snapshot=None, estimated_cost=None, billing_policy=None)
    return result


def request_page(session: Session, spec: FilterSpec, *, page: int = 1, size: int = 20) -> dict[str, Any]:
    from ..models import AiOperation, AiUsageLog

    query = request_query(session, spec)
    total = query.count()
    rows = query.order_by(func.coalesce(AiUsageLog.request_started_at, AiUsageLog.created_at).desc(), AiUsageLog.id.desc()).offset((page - 1) * size).limit(size).all()
    operation_ids = {row.operation_id for row in rows if row.operation_id}
    operations = {op.id: op for op in session.query(AiOperation).filter(AiOperation.id.in_(operation_ids)).all()} if operation_ids else {}
    return {"items": [request_out(row, operations.get(row.operation_id)) for row in rows],
            "total": total, "page": page, "size": size, "filters": spec.public()}
