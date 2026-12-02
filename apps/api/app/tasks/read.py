"""Unified task/operation snapshots; all times and counts come from persistent facts."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta
from typing import Any, Iterable

from fastapi import HTTPException
from sqlalchemy import case, func, literal
from sqlalchemy.orm import Session

from ..observability.filters import FilterSpec, descendant_ids, job_query, request_query
from ..observability.queries import usage_summary
from ..observability.redaction import redact, redact_text
from ..observability.time import aware_utc, iso_utc, utcnow
from .dispatcher import pool_snapshots
from .eta import HistorySample, Workload, aggregate_estimates, estimate_pool
from .runtime import _models, _run_snapshot
from .state import TERMINAL, aggregate_jobs, execution_status


def not_found(entity: str = "任务") -> HTTPException:
    return HTTPException(404, detail={"code": "not_found", "detail": f"{entity}不存在"})


def _legacy_snapshot(job: Any) -> dict[str, Any]:
    try:
        detail = json.loads(job.detail_json or "{}")
    except (ValueError, TypeError):
        detail = {}
    status = execution_status(job.status)
    stages = detail.get("stages") or {}
    extract = (stages.get("extract") or {}).get("stats") or {}
    draft = stages.get("draft") or {}
    count = extract.get("problems_found")
    count = count if isinstance(count, int) and not isinstance(count, bool) and count >= 0 else None
    draft_stats = draft.get("stats") or {}
    ready = bool(draft.get("ok") and draft_stats.get("document_id") == job.document_id) if "ok" in draft else None
    facts = {"extracted_problem_count": count, "extraction_ready": ready, "source": "legacy_stage_stats"}
    units = {"unit_type": job.work_unit_type, "total": job.work_units_total,
             "succeeded": 0, "failed": 0, "skipped": 0, "result_facts": facts}
    return {"id": job.id, "job_id": job.id, "operation_id": job.operation_id, "run_id": None, "run_no": None,
            "record_kind": "legacy_job", "kind": job.job_kind, "parent_job_id": job.parent_job_id,
            "document_id": job.document_id or None, "problem_id": getattr(job, "problem_id", None),
            "stage": job.stage, "status": status, "created_at": iso_utc(job.created_at),
            "updated_at": iso_utc(job.updated_at), "queued_at": None, "started_at": None,
            "finished_at": None, "heartbeat_at": None, "stage_timings": [], "work_units": units,
            "work_unit_type": job.work_unit_type, "total_units": job.work_units_total, "succeeded_units": None,
            "failed_units": None, "skipped_units": None, "real_progress": None,
            "error": redact_text(job.error) if job.error else None,
            "source_name": str(detail.get("source_name") or ""),
            "subject": str(detail.get("subject") or ""),
            "timing_known": False, "legacy_progress": job.progress}


def _snapshot(session: Session, job: Any, run: Any = None) -> dict[str, Any]:
    _, _, JobRun, _ = _models()
    if run is None and job.current_run_id:
        run = session.get(JobRun, job.current_run_id)
    if run is None:
        return _legacy_snapshot(job)
    result = _run_snapshot(job, run)
    snapshot = (run.work_units or {}).get("job_snapshot", {})
    result.update(record_kind="job_run", created_at=iso_utc(job.created_at),
                  updated_at=iso_utc(job.updated_at), timing_known=True,
                  source_name=snapshot.get("source_name") or "",
                  subject=(run.work_units or {}).get("subject") or snapshot.get("subject"))
    # A historical run must not be relabelled with a retry's current identity.
    for field in ("document_id", "problem_id", "parent_job_id", "kind"):
        if field in snapshot:
            result[field] = snapshot[field]
    return result


def _workload(snapshot: dict[str, Any]) -> Workload:
    units = snapshot.get("work_units") or {}
    entries = snapshot.get("stage_timings") or []
    parse = lambda value: datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None
    bounds = units.get("stage_bounds")
    return Workload(snapshot["id"], snapshot.get("kind") or "", snapshot["status"],
                    scene=units.get("scene") or "", provider=units.get("provider_id") or units.get("provider_name") or "",
                    model=units.get("model") or "", subject=units.get("subject") or "",
                    total_units=snapshot.get("total_units"),
                    completed_units=sum(int(snapshot.get(key) or 0) for key in ("succeeded_units", "failed_units", "skipped_units")),
                    started_at=parse(snapshot.get("started_at")),
                    finished_at=parse(snapshot.get("finished_at")),
                    stage_started_at=parse(entries[-1].get("started_at")) if entries else None,
                    stage_bounds=tuple(bounds) if isinstance(bounds, list) and len(bounds) == 2 else None)


def _history(session: Session, now: datetime) -> list[HistorySample]:
    _, Job, JobRun, _ = _models()
    cutoff = aware_utc(now).replace(tzinfo=None) - timedelta(days=90)
    rows = session.query(JobRun, Job).outerjoin(Job, JobRun.job_id == Job.id).filter(
        JobRun.status == "succeeded", JobRun.started_at.is_not(None),
        JobRun.finished_at.is_not(None), JobRun.finished_at >= cutoff,
    ).all()
    samples = []
    for run, job in rows:
        units = run.work_units or {}
        if units.get("history_eligible") is False or units.get("fixture_replay") or units.get("execution_mode") in ("fixture_replay", "qa_replay", "context_fixture", "reuse_only"):
            continue
        snapshot = units.get("job_snapshot") or {}
        duration = (aware_utc(run.finished_at) - aware_utc(run.started_at)).total_seconds()
        samples.append(HistorySample(snapshot.get("kind") or (job.job_kind if job else ""), duration, run.finished_at,
                                     scene=units.get("scene") or "", provider=units.get("provider_id") or units.get("provider_name") or "",
                                     model=units.get("model") or "", subject=units.get("subject") or "",
                                     total_units=units.get("total")))
    return samples


def attach_estimates(session: Session, snapshots: list[dict[str, Any]], *, now: datetime,
                     pools: list[dict[str, Any]] | None = None) -> None:
    _, Job, _, _ = _models()
    pools = pool_snapshots(session) if pools is None else pools
    history = _history(session, now)
    all_ids = {job_id for pool in pools for key in ("running_job_ids", "queued_job_ids") for job_id in pool.get(key, [])}
    by_id = {snapshot["id"]: snapshot for snapshot in snapshots}
    for job in session.query(Job).filter(Job.id.in_(all_ids - set(by_id))).all():
        by_id[job.id] = _snapshot(session, job)
    estimates = {}
    for pool in pools:
        ids = set(pool.get("running_job_ids", [])) | set(pool.get("queued_job_ids", []))
        estimates.update(estimate_pool([_workload(by_id[job_id]) for job_id in ids if job_id in by_id],
                                      capacity=pool.get("capacity"), running_job_ids=pool.get("running_job_ids", []),
                                      queued_job_ids=pool.get("queued_job_ids", []), history=history, now=now))
    for snapshot in snapshots:
        if snapshot["id"] not in estimates:
            estimates.update(estimate_pool([_workload(snapshot)], capacity=None, running_job_ids=[], queued_job_ids=[], history=history, now=now))
    # Aggregate deepest parents first, using child maxima and real leaf counts.
    pending = list(snapshots)
    for _ in range(len(snapshots) + 1):
        changed = False
        for parent in pending:
            children = [child for child in snapshots if child.get("parent_job_id") == parent["id"]]
            if not children:
                continue
            estimate = aggregate_estimates((estimates[child["id"]] for child in children), now=now)
            aggregate = aggregate_jobs(children)
            estimate["real_progress"] = aggregate["real_progress"]
            estimate["display_progress"] = 1.0 if parent["status"] == "succeeded" else min(0.98, aggregate["real_progress"]) if aggregate["real_progress"] is not None else 0.0 if parent["status"] == "queued" else None
            if estimates[parent["id"]] != estimate:
                estimates[parent["id"]] = estimate
                changed = True
        if not changed:
            break
    for snapshot in snapshots:
        snapshot["estimate"] = estimates[snapshot["id"]]
        snapshot["server_now"] = iso_utc(now)
        snapshot["queue_position"] = None
        if snapshot["status"] == "queued":
            for pool in pools:
                if pool.get("available") and snapshot["id"] in pool.get("queued_job_ids", []):
                    snapshot["queue_position"] = pool["queued_job_ids"].index(snapshot["id"]) + 1
                    break


def _run_query(session: Session, spec: FilterSpec):
    from ..models import AiOperation, AiUsageLog, Document, Job, JobRun

    query = session.query(JobRun, Job).outerjoin(Job, JobRun.job_id == Job.id)
    query = query.join(AiOperation, JobRun.operation_id == AiOperation.id).outerjoin(Document, Job.document_id == Document.id)
    if spec.start:
        query = query.filter(AiOperation.started_at >= aware_utc(spec.start).replace(tzinfo=None))
    if spec.end:
        query = query.filter(AiOperation.started_at < aware_utc(spec.end).replace(tzinfo=None))
    snapshot = JobRun.work_units["job_snapshot"]
    for column, value in ((JobRun.operation_id, spec.operation_id),
                          (func.coalesce(snapshot["document_id"].as_string(), Job.document_id), spec.document_id),
                          (func.coalesce(snapshot["problem_id"].as_string(), Job.problem_id), spec.problem_id),
                          (AiOperation.status, spec.operation_status),
                          (func.coalesce(JobRun.work_units["subject"].as_string(), Document.subject), spec.subject)):
        if value is not None:
            query = query.filter(column == value)
    if spec.job_id:
        query = query.filter(JobRun.job_id.in_(descendant_ids(spec.job_id)) if spec.include_descendants else JobRun.job_id == spec.job_id)
    if spec.job_status:
        query = query.filter(JobRun.status == spec.job_status)
    if spec.has_request_filters():
        matches = request_query(session, spec).with_entities(AiUsageLog.job_id)
        query = query.filter(JobRun.job_id.in_(matches))
    return query


def operation_snapshot(session: Session, operation_id: str, spec: FilterSpec, *, now: datetime | None = None,
                       pools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    AiOperation, _, _, _ = _models()
    operation = session.get(AiOperation, operation_id)
    if operation is None:
        raise not_found("操作")
    spec = spec.scoped(operation_id=operation_id)
    timestamp = now or utcnow()
    snapshots = []
    for run, job in _run_query(session, spec).order_by(_models()[2].queued_at, _models()[2].id).all():
        if job is not None:
            snapshots.append(_snapshot(session, job, run))
        else:
            stored = (run.work_units or {}).get("job_snapshot", {})
            # No fake live Job; the historical identity is explicitly marked deleted.
            snapshots.append({"id": run.job_id, "job_id": run.job_id, "run_id": run.id, "run_no": run.run_no,
                              "operation_id": run.operation_id, "record_kind": "job_run", "deleted": True,
                              "status": run.status, "stage": run.stage or "unknown", "work_units": run.work_units or {},
                              "stage_timings": run.stage_timings or [], "queued_at": iso_utc(run.queued_at),
                              "created_at": iso_utc(run.created_at), "updated_at": iso_utc(run.finished_at or run.heartbeat_at or run.created_at),
                              "stage_started_at": iso_utc(run.stage_started_at), "error": run.error,
                              "started_at": iso_utc(run.started_at), "finished_at": iso_utc(run.finished_at),
                              "heartbeat_at": iso_utc(run.heartbeat_at), "kind": stored.get("kind"),
                              "parent_job_id": stored.get("parent_job_id"), "document_id": stored.get("document_id"),
                              "problem_id": stored.get("problem_id"), "source_name": stored.get("source_name") or "",
                              "work_unit_type": (run.work_units or {}).get("unit_type"), "total_units": (run.work_units or {}).get("total"),
                              **{f"{key}_units": (run.work_units or {}).get(key, 0) for key in ("succeeded", "failed", "skipped")}})
    # Durable B2 admissions can exist before its runtime hook is wired. Preserve
    # their real operation/job identity, without inventing a JobRun or timestamps.
    _, Job, _, _ = _models()
    snapshots.extend(_snapshot(session, job) for job in job_query(session, spec).filter(Job.current_run_id.is_(None)).order_by(Job.created_at, Job.id).all())
    attach_estimates(session, snapshots, now=timestamp, pools=pools)
    aggregate = aggregate_jobs(snapshots)
    parents = {row.get("parent_job_id") for row in snapshots if row.get("parent_job_id")}
    leaves = [row for row in snapshots if row["id"] not in parents]
    return {"id": operation.id, "operation_id": operation.id, "record_kind": "operation",
            "kind": operation.kind, "display_name": operation.display_name, "status": operation.status,
            "started_at": iso_utc(operation.started_at), "finished_at": iso_utc(operation.finished_at),
            "created_by": operation.created_by, "root_operation_id": operation.root_operation_id,
            "retry_of_operation_id": operation.retry_of_operation_id,
            "object_snapshot": redact(operation.object_snapshot_json or {}),
            "jobs": snapshots, "job_count": len(snapshots), "aggregate": aggregate,
            "estimate": aggregate_estimates((row["estimate"] for row in leaves), now=timestamp),
            "usage": usage_summary(session, spec), "filters": spec.public(), "server_now": iso_utc(timestamp)}


def task_detail(session: Session, job_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    _, Job, JobRun, _ = _models()
    job = session.get(Job, job_id)
    if job is None:
        raise not_found()
    timestamp = now or utcnow()
    snapshot = _snapshot(session, job)
    children = [_snapshot(session, child) for child in session.query(Job).filter(Job.parent_job_id == job_id).order_by(Job.created_at, Job.id).all()]
    attach_estimates(session, [snapshot, *children], now=timestamp)
    snapshot["children"] = children
    snapshot["children_summary"] = aggregate_jobs(children) if children else None
    snapshot["runs"] = [{"id": run.id, "job_id": run.job_id, "run_no": run.run_no, "operation_id": run.operation_id,
                         "status": run.status, "queued_at": iso_utc(run.queued_at), "started_at": iso_utc(run.started_at),
                         "finished_at": iso_utc(run.finished_at), "heartbeat_at": iso_utc(run.heartbeat_at),
                         "stage": run.stage, "stage_started_at": iso_utc(run.stage_started_at), "error": run.error,
                         "stage_timings": run.stage_timings or [], "work_units": run.work_units or {}}
                        for run in session.query(JobRun).filter(JobRun.job_id == job_id).order_by(JobRun.run_no).all()]
    snapshot["server_now"] = iso_utc(timestamp)
    return snapshot


def task_groups(session: Session, spec: FilterSpec, *, page: int = 1, size: int = 20,
                now: datetime | None = None) -> dict[str, Any]:
    AiOperation, Job, JobRun, _ = _models()
    timestamp = now or utcnow()
    matched_operation_ids = _run_query(session, spec).with_entities(JobRun.operation_id).distinct()
    operation_rows = session.query(literal("operation").label("record_kind"), AiOperation.id.label("id"), AiOperation.started_at.label("sort_time")).filter(AiOperation.id.in_(matched_operation_ids))
    legacy_rows = job_query(session, spec).filter(Job.operation_id.is_(None), Job.current_run_id.is_(None), Job.parent_job_id.is_(None)).with_entities(
        literal("legacy_job").label("record_kind"), Job.id.label("id"), Job.created_at.label("sort_time"))
    groups = operation_rows.union(legacy_rows).subquery()
    query = session.query(groups)
    total = query.count()
    selected = query.order_by(groups.c.sort_time.desc(), groups.c.id.desc()).offset((page - 1) * size).limit(size).all()
    pools = pool_snapshots(session)
    items = []
    for kind, identity, _ in selected:
        if kind == "operation":
            items.append(operation_snapshot(session, identity, spec, now=timestamp, pools=pools))
        else:
            task = task_detail(session, identity, now=timestamp)
            items.append({"id": identity, "operation_id": None, "legacy_job_id": identity, "record_kind": "legacy_job",
                          "kind": task["kind"], "display_name": task["source_name"], "status": task["status"],
                          "started_at": None, "created_at": task["created_at"], "finished_at": None,
                          "jobs": [task], "job_count": 1, "aggregate": aggregate_jobs([task]),
                          "estimate": task["estimate"], "server_now": iso_utc(timestamp)})
    return {"items": items, "total": total, "page": page, "size": size,
            "server_now": iso_utc(timestamp), "pools": pools, "filters": spec.public()}


def task_events(session: Session, job_id: str, *, after_seq: int = 0, limit: int = 100,
                include_descendants: bool = False, after_id: int | None = None) -> dict[str, Any]:
    _, Job, _, JobLog = _models()
    if session.get(Job, job_id) is None:
        # Events may still exist for a hidden/deleted task; do not erase history.
        if not session.query(JobLog.id).filter(JobLog.job_id == job_id).first():
            raise not_found()
    global_cursor = include_descendants or after_id is not None
    if global_cursor:
        if after_seq:
            raise HTTPException(422, detail={"code": "global_event_cursor_required", "detail": "跨子任务事件请使用 after_id（全局 JobLog.id），不要使用局部 after_seq"})
        query = session.query(JobLog).filter(
            JobLog.job_id.in_(descendant_ids(job_id)) if include_descendants else JobLog.job_id == job_id,
            JobLog.id > (after_id or 0),
        ).order_by(JobLog.id)
    else:
        query = session.query(JobLog).filter(JobLog.job_id == job_id, JobLog.seq > after_seq).order_by(JobLog.seq, JobLog.id)
    rows = query.limit(limit + 1).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    total = query.order_by(None).count()
    return {"items": [{"id": row.id, "job_id": row.job_id, "operation_id": row.operation_id,
                        "seq": row.seq, "level": row.level,
                        "message": redact_text(row.message), "created_at": iso_utc(row.created_at),
                        "event_type": getattr(row, "event_type", None),
                        "data": redact(getattr(row, "data_json", None) or {}),
                        "run_id": getattr(row, "run_id", None)} for row in rows],
            "job_id": job_id, "after_seq": after_seq,
            "next_seq": None if global_cursor else rows[-1].seq if rows else after_seq,
            "has_more": has_more, "total": total, "page": 1, "size": limit, "server_now": iso_utc(utcnow())}


def _duration(start: str | None, end: str | None) -> float | None:
    if not start or not end:
        return None
    first = datetime.fromisoformat(start.replace("Z", "+00:00"))
    last = datetime.fromisoformat(end.replace("Z", "+00:00"))
    return max(0.0, (last - first).total_seconds())


def _task_public(session: Session, snapshot: dict[str, Any], *, spec: FilterSpec | None = None,
                 now: datetime | None = None) -> dict[str, Any]:
    """Adapt internal facts to M0 TaskOut, never synthesize a coordinator Job."""
    from typing import get_args
    from ..schemas import JobStage
    from ..models import AiOperation, Document, JobRun, Problem

    timestamp = now or utcnow()
    result = dict(snapshot)
    estimate = snapshot.get("estimate") or {}
    raw_stage = snapshot.get("stage") or "unknown"
    stage = raw_stage if raw_stage in get_args(JobStage) else "unknown"
    units = snapshot.get("work_units") or {}
    features = {key: value for key, value in units.items() if key not in ("unit_type", "total", "succeeded", "failed", "skipped")}
    facts = units.get("result_facts") or {}
    document = session.get(Document, snapshot.get("document_id")) if snapshot.get("document_id") else None
    operation = session.get(AiOperation, snapshot.get("operation_id")) if snapshot.get("operation_id") else None
    review_ready = None
    if document is not None:
        if document.publication_status != "draft":
            review_ready = False
        else:
            extraction_fact = facts.get("extraction_ready") if snapshot.get("kind") in ("extract", "ingest", "import") else None
            if document.source_ingest_job_id:
                source_runs = session.query(JobRun).filter(JobRun.job_id == document.source_ingest_job_id).order_by(JobRun.run_no.desc()).all()
                source_fact = next(((run.work_units or {}).get("result_facts", {}).get("extraction_ready")
                                    for run in source_runs if "extraction_ready" in (run.work_units or {}).get("result_facts", {})), None)
                if source_fact is not None:
                    extraction_fact = source_fact
                elif not source_runs:
                    source_job = session.get(_models()[1], document.source_ingest_job_id)
                    if source_job:
                        extraction_fact = (_legacy_snapshot(source_job).get("work_units") or {}).get("result_facts", {}).get("extraction_ready")
            if extraction_fact is not None:
                has_draft = session.query(Problem.id).filter(Problem.document_id == document.id, Problem.deleted_at.is_(None)).first() is not None
                review_ready = bool(extraction_fact and has_draft)
    result.update(current_run_id=snapshot.get("run_id"), stage=stage,
                  progress=estimate.get("display_progress"),
                  progress_is_estimated=estimate.get("display_progress") is not None and estimate.get("display_progress") != estimate.get("real_progress"),
                  elapsed_seconds=_duration(snapshot.get("started_at"), snapshot.get("finished_at") or iso_utc(timestamp)),
                  queue_wait_seconds=_duration(snapshot.get("queued_at"), snapshot.get("started_at") or snapshot.get("finished_at") or iso_utc(timestamp)),
                  detail={"record_kind": snapshot.get("record_kind"), "timing_known": snapshot.get("timing_known", True),
                          "work_units_known": snapshot.get("record_kind") != "legacy_job", "raw_stage": raw_stage,
                          "server_now": iso_utc(timestamp), "runtime": redact(features),
                          "deleted": bool(snapshot.get("deleted")),
                          "real_progress": estimate.get("real_progress"),
                          "queue_position": snapshot.get("queue_position"),
                          "extracted_problem_count": facts.get("extracted_problem_count"),
                          "publication_status": document.publication_status if document else None,
                          "review_ready": review_ready,
                          "root_operation_id": (operation.root_operation_id or operation.id) if operation else None})
    current_run = None
    if snapshot.get("run_id"):
        current_run = {"id": snapshot["run_id"], "job_id": snapshot["id"], "run_no": snapshot["run_no"],
                       "operation_id": snapshot.get("operation_id"), "status": snapshot["status"],
                       "stage": raw_stage, "stage_started_at": snapshot.get("stage_started_at"),
                       "queued_at": snapshot.get("queued_at"), "started_at": snapshot.get("started_at"),
                       "finished_at": snapshot.get("finished_at"), "heartbeat_at": snapshot.get("heartbeat_at"),
                       "stage_timings": snapshot.get("stage_timings") or [], "work_units": units,
                       "error": snapshot.get("error")}
    result["current_run"] = current_run
    if snapshot.get("run_id"):
        live_job = session.get(_models()[1], snapshot["id"])
        if live_job:
            detail = _detail_from_job(live_job)
            for key in ("retry_source_run_id", "reused_responses", "failed_units_only", "candidate_result", "application_status"):
                if key in detail:
                    result["detail"][key] = redact(detail[key])
            original_snapshot = detail.get("snapshot")
            if isinstance(original_snapshot, dict):
                result["detail"]["snapshot_basis"] = {
                    "content_revision": original_snapshot.get("content_revision"),
                    "field_versions": redact(original_snapshot.get("field_versions") or {}),
                    "update_paths": list(detail.get("update_paths") or original_snapshot.get("update_paths") or []),
                }
    if spec is None:
        spec = FilterSpec.build(job_id=snapshot["id"], include_descendants=True)
    else:
        spec = spec.scoped(job_id=snapshot["id"])
    result["usage"] = usage_summary(session, spec)["totals"]
    return result


def _detail_from_job(job: Any) -> dict[str, Any]:
    try:
        value = json.loads(job.detail_json or "{}")
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def task_out(session: Session, job_id: str, *, children_page: int = 1, children_size: int = 20,
             now: datetime | None = None, pools: list[dict[str, Any]] | None = None,
             spec: FilterSpec | None = None) -> dict[str, Any]:
    """Detail is paginated, while counts/ETA include the complete descendant tree."""
    _, Job, JobRun, _ = _models()
    timestamp = now or utcnow()
    job = session.get(Job, job_id)
    if job is None:
        raise not_found()
    tree = session.query(Job).filter(Job.id.in_(descendant_ids(job_id))).order_by(Job.created_at, Job.id).all()
    snapshots = [_snapshot(session, row) for row in tree]
    attach_estimates(session, snapshots, now=timestamp, pools=pools)
    snapshot = next(row for row in snapshots if row["id"] == job_id)
    result = _task_public(session, snapshot, spec=spec, now=timestamp)
    children = [row for row in snapshots if row.get("parent_job_id") == job_id]
    counts = Counter(row["status"] for row in children)
    result["children_summary"] = {"total": len(children), **counts}
    selected = children[(children_page - 1) * children_size:children_page * children_size]
    result["children"] = {"items": [_task_public(session, row, spec=spec, now=timestamp) for row in selected],
                          "total": len(children), "page": children_page, "size": children_size}
    result["runs"] = [{"id": run.id, "job_id": run.job_id, "run_no": run.run_no,
                       "operation_id": run.operation_id, "status": run.status, "queued_at": iso_utc(run.queued_at),
                       "started_at": iso_utc(run.started_at), "finished_at": iso_utc(run.finished_at),
                       "heartbeat_at": iso_utc(run.heartbeat_at), "stage": run.stage,
                       "stage_started_at": iso_utc(run.stage_started_at), "stage_timings": run.stage_timings or [],
                       "work_units": run.work_units or {}, "error": run.error}
                      for run in session.query(JobRun).filter(JobRun.job_id == job_id).order_by(JobRun.run_no).all()]
    result["retry_of_job_id"] = job.retry_of_job_id
    return result


def operation_out(session: Session, operation_id: str, spec: FilterSpec, *, page: int = 1, size: int = 100,
                  now: datetime | None = None, pools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    AiOperation, _, _, _ = _models()
    timestamp = now or utcnow()
    raw = operation_snapshot(session, operation_id, spec, now=timestamp, pools=pools)
    operation = session.get(AiOperation, operation_id)
    filtered = spec.scoped(operation_id=operation_id)
    selected = raw["jobs"][(page - 1) * size:page * size]
    jobs = [_task_public(session, row, spec=filtered, now=timestamp) for row in selected]
    for job in jobs:
        job["detail"]["operation_aggregate"] = raw["aggregate"]
        job["detail"]["operation_estimate"] = raw["estimate"]
    upload_items = []
    if operation.kind == "upload":
        from ..schemas import UploadItemOut

        stored = (operation.detail_json or {}).get("upload_items")
        try:
            if not isinstance(stored, list):
                raise ValueError("missing authoritative upload receipts")
            receipts = [UploadItemOut.model_validate(item) for item in stored]
            if any(item.operation_id != operation.id for item in receipts) or len({item.file_client_id for item in receipts}) != len(receipts):
                raise ValueError("invalid upload receipt scope")
            upload_items = [item.model_dump(mode="json") for item in receipts]
        except ValueError as exc:
            raise HTTPException(503, detail={"code": "upload_receipts_unavailable",
                "detail": "权威上传回执暂不可用，不能确认未收件；请稍后查询，不要重复上传"}) from exc
    return {**raw, "created_at": iso_utc(operation.created_at), "updated_at": iso_utc(operation.updated_at),
            "client_idempotency_key": operation.client_idempotency_key, "retry_of_job_id": operation.retry_of_job_id,
            "submission_completed_at": iso_utc(operation.submission_completed_at),
            "document_ids": sorted({row["document_id"] for row in raw["jobs"] if row.get("document_id")}),
            "jobs": {"items": jobs, "total": len(raw["jobs"]), "page": page, "size": size},
            "usage": raw["usage"]["totals"], "upload_items": redact(upload_items)}


def task_page(session: Session, spec: FilterSpec, *, page: int = 1, size: int = 20,
              now: datetime | None = None, pools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """M0's flat TaskListOut: real root Jobs, contiguous operation ordering.

    It is not an Operation masquerading as a Job. The group envelope remains a
    contract decision for the integrator; OperationOut already has paginated Jobs.
    """
    from ..models import AiOperation, Job

    timestamp = now or utcnow()
    query = job_query(session, spec).filter(Job.parent_job_id.is_(None))
    total = query.count()
    rows = query.order_by(func.coalesce(AiOperation.started_at, Job.created_at).desc(),
                          Job.operation_id.desc(), Job.created_at, Job.id).offset((page - 1) * size).limit(size).all()
    items = []
    from dataclasses import replace

    for job in rows:
        scope = replace(spec, job_id=job.id, operation_id=job.operation_id, window_explicit=True)
        task = task_out(session, job.id, children_size=20, now=timestamp, pools=pools, spec=scope)
        if job.operation_id:
            operation = session.get(AiOperation, job.operation_id)
            if operation:
                task["detail"]["operation"] = {"id": operation.id, "kind": operation.kind,
                                                 "display_name": operation.display_name, "status": operation.status,
                                                 "started_at": iso_utc(operation.started_at), "finished_at": iso_utc(operation.finished_at)}
        items.append(task)
    source_pools = pool_snapshots(session) if pools is None else pools
    pools = [{"kind": pool["name"], "capacity": pool["capacity"],
              "queued": pool["queued_count"], "running": pool["running_count"]}
             for pool in source_pools if pool.get("available") or pool.get("counts_known")]
    return {"items": items, "total": total, "page": page, "size": size,
            "server_now": iso_utc(timestamp), "pools": pools}
