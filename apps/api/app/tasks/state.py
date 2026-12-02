"""Execution states are independent of review/publication state."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

ACTIVE = frozenset({"queued", "running", "cancel_requested"})
TERMINAL = frozenset({"succeeded", "partial_failed", "failed", "cancelled", "interrupted"})
STATES = ACTIVE | TERMINAL
LEGACY_STATES = {"done": "succeeded", "review": "succeeded"}


def execution_status(value: str | None) -> str:
    """Legacy review means extraction finished, never that a document was published."""
    return LEGACY_STATES.get(value or "", value or "interrupted")


def aggregate_status(statuses: Iterable[str]) -> str:
    counts = Counter(execution_status(s) for s in statuses)
    if not counts:
        return "queued"
    for status in ("cancel_requested", "running"):
        if counts[status]:
            return status
    if counts["queued"]:
        return "queued" if counts["queued"] == sum(counts.values()) else "running"
    if counts["interrupted"]:
        return "interrupted"
    if counts["succeeded"] == sum(counts.values()):
        return "succeeded"
    if counts["cancelled"] == sum(counts.values()):
        return "cancelled"
    if counts["succeeded"] or counts["partial_failed"]:
        return "partial_failed"
    return "failed"


def leaf_jobs(jobs: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    rows = list(jobs)
    parents = {row.get("parent_job_id") for row in rows if row.get("parent_job_id")}
    return [row for row in rows if row["id"] not in parents]


def aggregate_jobs(jobs: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Parents are coordination records, not a second copy of children's work."""
    rows = leaf_jobs(jobs)
    counts = Counter(execution_status(str(row.get("status", "interrupted"))) for row in rows)
    totals = [row.get("total_units") for row in rows]
    total = sum(totals) if rows and all(t is not None for t in totals) else None
    succeeded = sum(int(row.get("succeeded_units") or 0) for row in rows)
    failed = sum(int(row.get("failed_units") or 0) for row in rows)
    skipped = sum(int(row.get("skipped_units") or 0) for row in rows)
    unit_types = {row.get("work_unit_type") for row in rows}
    # Mixed page/problem counts are not interchangeable percentages.
    comparable = len(unit_types) <= 1 and None not in unit_types
    return {
        "status": aggregate_status(str(row.get("status", "interrupted")) for row in rows),
        "job_count": len(rows),
        "counts": {state: counts[state] for state in sorted(STATES)},
        "work_unit_type": next(iter(unit_types)) if comparable and unit_types else None,
        "total_units": total if comparable else None,
        "succeeded_units": succeeded,
        "failed_units": failed,
        "skipped_units": skipped,
        "real_progress": min(1.0, (succeeded + failed + skipped) / total)
        if comparable and total
        else None,
    }
