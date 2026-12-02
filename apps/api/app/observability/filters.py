"""One FilterSpec for task groups, operation detail, requests and every summary card."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import case, func, literal, select
from sqlalchemy.orm import Session

from .time import BUSINESS_TZ, aware_utc, calendar_boundary, iso_utc, utcnow

REQUEST_STATUSES = frozenset({"pending", "started", "succeeded", "failed", "unknown", "interrupted"})
EXECUTION_STATUSES = frozenset({"queued", "running", "succeeded", "partial_failed", "failed", "cancel_requested", "cancelled", "interrupted"})


@dataclass(frozen=True)
class FilterSpec:
    start: datetime | None = None
    end: datetime | None = None
    scene: str | None = None
    provider_id: str | None = None
    provider_name: str | None = None
    model: str | None = None
    subject: str | None = None
    operation_id: str | None = None
    operation_status: str | None = None
    job_id: str | None = None
    job_status: str | None = None
    include_descendants: bool = True
    document_id: str | None = None
    problem_id: str | None = None
    call_id: str | None = None
    request_status: str | None = None
    success: bool | None = None  # Old UI alias; applied identically in cards and table.
    window_explicit: bool = False

    @classmethod
    def build(cls, *, now: datetime | None = None, **values: Any) -> "FilterSpec":
        values = {key: value for key, value in values.items() if value is not None}
        start = values.pop("start", None)
        end = values.pop("end", None)
        start_date = values.pop("start_date", None)
        end_date = values.pop("end_date", None)
        if (start or end) and (start_date or end_date):
            raise HTTPException(422, detail={"code": "invalid_filter", "detail": "请只使用日期或 UTC 时间范围，不要混用"})
        start = str(start_date) if start_date else start
        end = str(end_date) if end_date else end
        timestamp = aware_utc(now or utcnow())
        scoped = any(values.get(key) for key in ("operation_id", "job_id", "call_id"))
        try:
            if not start and not end and scoped:
                start_dt = end_dt = None
            else:
                today = timestamp.astimezone(BUSINESS_TZ).date()
                end_dt = calendar_boundary(end, end=True) if end else calendar_boundary(today.isoformat(), end=True)
                default_start_day = (end_dt.astimezone(BUSINESS_TZ) - timedelta(microseconds=1)).date() - timedelta(days=6)
                start_dt = calendar_boundary(start) if start else calendar_boundary(default_start_day.isoformat())
                if start_dt >= end_dt:
                    raise ValueError("start must be earlier than the exclusive end")
            if values.get("request_status") and values["request_status"] not in REQUEST_STATUSES:
                raise ValueError("invalid request_status")
            for key in ("operation_status", "job_status"):
                if values.get(key) and values[key] not in EXECUTION_STATUSES:
                    raise ValueError(f"invalid {key}")
            if "success" in values:
                legacy_status = "succeeded" if values["success"] else "failed"
                if values.get("request_status") and values["request_status"] != legacy_status:
                    raise ValueError("success and request_status disagree")
                values["request_status"] = legacy_status
            return cls(start=start_dt, end=end_dt, window_explicit=bool(start or end), **values)
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, detail={"code": "invalid_filter", "detail": str(exc)}) from exc

    def public(self) -> dict[str, Any]:
        result = asdict(self)
        for key in ("success", "job_status", "window_explicit"):
            result.pop(key)
        result.update(start=iso_utc(self.start), end=iso_utc(self.end),
                      time_basis="operation_started_at", business_timezone="Asia/Shanghai")
        return result

    def scoped(self, *, operation_id: str | None = None, job_id: str | None = None) -> "FilterSpec":
        values = {"start": self.start if self.window_explicit else None,
                  "end": self.end if self.window_explicit else None}
        if operation_id is not None:
            values["operation_id"] = operation_id
        if job_id is not None:
            values["job_id"] = job_id
        return replace(self, **values)

    def has_request_filters(self) -> bool:
        return any(value is not None for value in (self.scene, self.provider_id, self.provider_name,
                   self.model, self.call_id, self.request_status, self.success))


def filter_spec(
    start: str | None = None, end: str | None = None,
    start_date: date | None = None, end_date: date | None = None,
    scene: str | None = None, provider_id: str | None = None,
    provider_name: str | None = None, model: str | None = None, subject: str | None = None,
    operation_id: str | None = None, operation_status: str | None = None,
    job_id: str | None = None, job_status: str | None = None,
    include_descendants: bool = True, document_id: str | None = None,
    problem_id: str | None = None, call_id: str | None = None,
    request_status: str | None = None, success: bool | None = None,
) -> FilterSpec:
    return FilterSpec.build(start=start, end=end, start_date=start_date, end_date=end_date, scene=scene, provider_id=provider_id,
                            provider_name=provider_name, model=model, subject=subject,
                            operation_id=operation_id, operation_status=operation_status,
                            job_id=job_id, job_status=job_status, include_descendants=include_descendants,
                            document_id=document_id, problem_id=problem_id, call_id=call_id,
                            request_status=request_status, success=success)


def operation_time_expression():
    from ..models import AiOperation, AiUsageLog

    # Immutable request snapshot survives deletion/renaming of a draft/job.
    return func.coalesce(AiUsageLog.operation_started_at, AiOperation.started_at, AiUsageLog.created_at)


def descendant_ids(job_id: str):
    from ..models import Job, JobRun

    # JobRun snapshots preserve parent membership across manual retry and task hiding.
    links = select(Job.id.label("id"), Job.parent_job_id.label("parent_id")).union(
        select(JobRun.job_id.label("id"), JobRun.work_units["job_snapshot"]["parent_job_id"].as_string().label("parent_id"))
    ).subquery()
    tree = select(literal(job_id).label("id")).cte(recursive=True)
    tree = tree.union(select(links.c.id).join(tree, links.c.parent_id == tree.c.id))
    return select(tree.c.id)


def ancestor_ids(matching_ids):
    from ..models import Job, JobRun

    links = select(Job.id.label("id"), Job.parent_job_id.label("parent_id")).union(
        select(JobRun.job_id.label("id"), JobRun.work_units["job_snapshot"]["parent_job_id"].as_string().label("parent_id"))
    ).subquery()
    tree = select(links.c.id, links.c.parent_id).where(links.c.id.in_(matching_ids)).cte(recursive=True)
    tree = tree.union(select(links.c.id, links.c.parent_id).join(tree, links.c.id == tree.c.parent_id))
    return select(tree.c.id)


def request_query(session: Session, spec: FilterSpec):
    from ..models import AiOperation, AiUsageLog, Document, Job, JobRun

    query = session.query(AiUsageLog).outerjoin(AiOperation, AiUsageLog.operation_id == AiOperation.id)
    query = query.outerjoin(Document, AiUsageLog.document_id == Document.id)
    query = query.outerjoin(Job, AiUsageLog.job_id == Job.id)
    query = query.outerjoin(JobRun, AiUsageLog.run_id == JobRun.id)
    # Private QA/context replays are not provider HTTP attempts or billing facts.
    query = query.filter(AiUsageLog.record_kind.notin_(["fixture_replay", "qa_replay", "context_fixture"]) | AiUsageLog.record_kind.is_(None))
    query = query.filter(AiUsageLog.request_snapshot_json["fixture_replay"].as_boolean().is_not(True),
                         func.coalesce(AiUsageLog.request_snapshot_json["execution_mode"].as_string(), "production").notin_(["fixture_replay", "qa_replay", "context_fixture"]))
    timestamp = operation_time_expression()
    if spec.start:
        query = query.filter(timestamp >= aware_utc(spec.start).replace(tzinfo=None))
    if spec.end:
        query = query.filter(timestamp < aware_utc(spec.end).replace(tzinfo=None))
    for column, value in ((AiUsageLog.scene, spec.scene), (AiUsageLog.provider_id, spec.provider_id),
                          (AiUsageLog.provider_name, spec.provider_name), (AiUsageLog.model, spec.model),
                          (AiUsageLog.operation_id, spec.operation_id), (AiUsageLog.document_id, spec.document_id),
                          (AiUsageLog.problem_id, spec.problem_id), (AiUsageLog.call_id, spec.call_id),
                          (AiOperation.status, spec.operation_status)):
        if value is not None:
            query = query.filter(column == value)
    if spec.subject:
        subject = func.coalesce(AiUsageLog.request_snapshot_json["subject"].as_string(), Document.subject)
        query = query.filter(subject == spec.subject)
    if spec.job_id:
        query = query.filter(AiUsageLog.job_id.in_(descendant_ids(spec.job_id)) if spec.include_descendants else AiUsageLog.job_id == spec.job_id)
    if spec.job_status:
        status = func.coalesce(JobRun.status, case((Job.status.in_(["done", "review"]), "succeeded"), else_=Job.status))
        query = query.filter(status == spec.job_status)
    if spec.request_status:
        real = AiUsageLog.record_kind == "http_attempt"
        if spec.success is not None and spec.request_status in ("succeeded", "failed"):
            query = query.filter((real & (AiUsageLog.status == spec.request_status)) |
                                 ((~real | AiUsageLog.record_kind.is_(None)) & AiUsageLog.success.is_(spec.request_status == "succeeded")))
        else:
            status = case((~real | AiUsageLog.record_kind.is_(None), "unknown"),
                          (AiUsageLog.status.notin_(REQUEST_STATUSES), "unknown"), else_=AiUsageLog.status)
            query = query.filter(status == spec.request_status)
    return query


def job_query(session: Session, spec: FilterSpec):
    from ..models import AiOperation, AiUsageLog, Document, Job, JobRun

    query = session.query(Job).outerjoin(AiOperation, Job.operation_id == AiOperation.id)
    query = query.outerjoin(Document, Job.document_id == Document.id)
    timestamp = func.coalesce(AiOperation.started_at, Job.queued_at, Job.created_at)
    if spec.start:
        query = query.filter(timestamp >= aware_utc(spec.start).replace(tzinfo=None))
    if spec.end:
        query = query.filter(timestamp < aware_utc(spec.end).replace(tzinfo=None))
    for column, value in ((Job.operation_id, spec.operation_id), (Job.document_id, spec.document_id),
                          (Job.problem_id, spec.problem_id), (AiOperation.status, spec.operation_status),
                          (Document.subject, spec.subject)):
        if value is not None:
            query = query.filter(column == value)
    if spec.job_id:
        query = query.filter(Job.id.in_(descendant_ids(spec.job_id)) if spec.include_descendants else Job.id == spec.job_id)
    if spec.job_status:
        query = query.filter(case((Job.status.in_(["done", "review"]), "succeeded"), else_=Job.status) == spec.job_status)
    if spec.has_request_filters():
        matches = request_query(session, spec).with_entities(AiUsageLog.job_id)
        query = query.filter(Job.id.in_(ancestor_ids(matches)))
    return query
