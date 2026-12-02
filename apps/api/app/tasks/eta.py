"""Pure first-version ETA: successful 90-day execution history + actual pool slots.

These immutable inputs are algorithm values, not a second public API/ORM schema.
All unknown predictions remain nullable. No wall-clock reads or database I/O.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping

from ..observability.time import aware_utc, iso_utc
from .state import TERMINAL, execution_status

HISTORY_DAYS = 90
MIN_HISTORY = 20
MIN_USABLE = 3


@dataclass(frozen=True)
class HistorySample:
    kind: str
    duration_seconds: float
    finished_at: datetime
    scene: str = ""
    provider: str = ""
    model: str = ""
    subject: str = ""
    total_units: int | None = None
    status: str = "succeeded"


@dataclass(frozen=True)
class Workload:
    job_id: str
    kind: str
    status: str
    scene: str = ""
    provider: str = ""
    model: str = ""
    subject: str = ""
    total_units: int | None = None
    completed_units: int = 0
    started_at: datetime | None = None
    stage_started_at: datetime | None = None
    stage_bounds: tuple[float, float] | None = None
    previous_display_progress: float | None = None
    finished_at: datetime | None = None


def _unit_bucket(total: int | None) -> str:
    if total is None:
        return "unknown"
    return "1" if total <= 1 else "2-5" if total <= 5 else "6-20" if total <= 20 else "21+"


def weighted_quantile(values: Iterable[tuple[float, float]], quantile: float) -> float | None:
    pairs = sorted((value, weight) for value, weight in values if math.isfinite(value) and weight > 0)
    if not pairs:
        return None
    target = sum(weight for _, weight in pairs) * quantile
    cumulative = 0.0
    for value, weight in pairs:
        cumulative += weight
        if cumulative >= target:
            return value
    return pairs[-1][0]


def duration_range(
    workload: Workload, history: Iterable[HistorySample], *, now: datetime,
    fallback_ranges: Mapping[str, tuple[float, float]] | None = None,
) -> dict[str, Any]:
    timestamp = aware_utc(now)
    samples = [s for s in history if s.status == "succeeded" and s.kind == workload.kind
               and math.isfinite(s.duration_seconds) and s.duration_seconds > 0
               and timestamp - timedelta(days=HISTORY_DAYS) <= aware_utc(s.finished_at) <= timestamp]
    # Keep scenario distinctions until the final same-kind fallback.
    matchers = (
        lambda s: (s.scene, s.provider, s.model, s.subject, _unit_bucket(s.total_units)) ==
                  (workload.scene, workload.provider, workload.model, workload.subject, _unit_bucket(workload.total_units)),
        lambda s: (s.scene, s.provider, s.model, s.subject) ==
                  (workload.scene, workload.provider, workload.model, workload.subject),
        lambda s: (s.scene, s.provider, s.model) == (workload.scene, workload.provider, workload.model),
        lambda s: (s.scene, s.model) == (workload.scene, workload.model),
        lambda s: s.scene == workload.scene,
        lambda s: True,
    )
    chosen: list[HistorySample] = []
    level = 0
    for level, matches in enumerate(matchers):
        chosen = [s for s in samples if matches(s)]
        if len(chosen) >= MIN_HISTORY:
            break
    if len(chosen) >= MIN_USABLE:
        values = []
        for sample in chosen:
            duration = sample.duration_seconds
            if workload.total_units is not None and workload.total_units > 0 and sample.total_units:
                duration *= workload.total_units / sample.total_units
            age = (timestamp - aware_utc(sample.finished_at)).total_seconds() / 86400
            values.append((duration, 0.5 ** (age / 30)))
        low = weighted_quantile(values, 0.5)
        high = weighted_quantile(values, 0.8)
        return {"low": low, "high": high, "quality": "history" if level == 0 and len(chosen) >= MIN_HISTORY else "fallback",
                "sample_count": len(chosen), "match_level": level,
                "low_sample": len(chosen) < MIN_HISTORY}
    generic = (fallback_ranges or {}).get(workload.kind)
    if generic and all(math.isfinite(v) and v > 0 for v in generic) and generic[0] <= generic[1]:
        return {"low": generic[0], "high": generic[1], "quality": "fallback",
                "sample_count": len(chosen), "match_level": None, "low_sample": True}
    return {"low": None, "high": None, "quality": "unknown", "sample_count": len(chosen),
            "match_level": None, "low_sample": True}


def _remaining(workload: Workload, duration: float | None, now: datetime) -> float | None:
    if duration is None:
        return None
    elapsed = max(0.0, (aware_utc(now) - aware_utc(workload.started_at)).total_seconds()) if workload.started_at else 0.0
    real_remaining = max(0.0, 1 - workload.completed_units / workload.total_units) if workload.total_units else None
    if elapsed < duration:
        return max(0.0, duration - elapsed)
    # Overdue is a renewed uncertainty range, not an eternal "1 second left".
    return max(duration * (real_remaining if real_remaining is not None else 0.25), duration * 0.1)


def display_progress(workload: Workload, duration: float | None, *, now: datetime) -> tuple[float | None, float | None]:
    status = execution_status(workload.status)
    real = min(1.0, workload.completed_units / workload.total_units) if workload.total_units else None
    if status == "queued":
        return 0.0, 0.0
    if status == "succeeded":
        return 1.0, real
    if status in TERMINAL:
        return min(0.98, real) if real is not None else None, real
    estimate = real
    if duration and workload.stage_started_at and workload.stage_bounds:
        lower, upper = workload.stage_bounds
        elapsed = max(0.0, (aware_utc(now) - aware_utc(workload.stage_started_at)).total_seconds())
        stage_seconds = max(0.001, duration * (upper - lower))
        interpolated = lower + (upper - lower) * min(0.95, elapsed / stage_seconds)
        estimate = max(real or 0.0, min(upper, interpolated))
    # Without known stage boundaries, do not advance into unstarted phases.
    if estimate is not None:
        estimate = max(estimate, workload.previous_display_progress or 0.0)
        if workload.stage_bounds:
            estimate = min(workload.stage_bounds[1], estimate)
        estimate = min(0.98, estimate)
    return estimate, real


def estimate_pool(
    workloads: Iterable[Workload], *, capacity: int | None,
    running_job_ids: Iterable[str], queued_job_ids: Iterable[str],
    history: Iterable[HistorySample], now: datetime,
    fallback_ranges: Mapping[str, tuple[float, float]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Fill virtual slots with real running work, then assign actual FIFO waiters.

    An unknown running duration occupies an unknown slot. It is never assumed free.
    Parent coordinator records must not be supplied as running_job_ids by adapters.
    """
    rows = {w.job_id: w for w in workloads}
    samples = list(history)
    ranges = {key: duration_range(w, samples, now=now, fallback_ranges=fallback_ranges) for key, w in rows.items()}
    running = list(dict.fromkeys(running_job_ids))
    queued = list(dict.fromkeys(queued_job_ids))
    usable_capacity = isinstance(capacity, int) and not isinstance(capacity, bool) and capacity > 0 and len(running) <= capacity
    low_slots: list[float] = [0.0] * (capacity - len(running)) if usable_capacity else []
    high_slots = list(low_slots)
    for job_id in running:
        if not usable_capacity or job_id not in rows:
            continue
        low = _remaining(rows[job_id], ranges[job_id]["low"], now)
        high = _remaining(rows[job_id], ranges[job_id]["high"], now)
        if low is not None:
            low_slots.append(low)
        if high is not None:
            high_slots.append(high)
    heapq.heapify(low_slots)
    heapq.heapify(high_slots)
    starts: dict[str, tuple[float | None, float | None]] = {}
    for job_id in queued:
        if job_id not in rows:
            # Queue contents not loaded: occupy a slot with unknown work.
            if low_slots:
                heapq.heappop(low_slots)
            if high_slots:
                heapq.heappop(high_slots)
            continue
        low_start = heapq.heappop(low_slots) if low_slots else None
        high_start = heapq.heappop(high_slots) if high_slots else None
        starts[job_id] = low_start, high_start
        if low_start is not None and ranges[job_id]["low"] is not None:
            heapq.heappush(low_slots, low_start + ranges[job_id]["low"])
        if high_start is not None and ranges[job_id]["high"] is not None:
            heapq.heappush(high_slots, high_start + ranges[job_id]["high"])
    output = {}
    for job_id, workload in rows.items():
        status = execution_status(workload.status)
        duration = ranges[job_id]
        display, real = display_progress(workload, duration["low"], now=now)
        if status in TERMINAL:
            low, high = 0.0, 0.0
            start_at = workload.started_at
            finish_at = workload.finished_at
        elif job_id in running and usable_capacity:
            low = _remaining(workload, duration["low"], now)
            high = _remaining(workload, duration["high"], now)
            start_at = workload.started_at
            finish_at = aware_utc(now) + timedelta(seconds=low) if low is not None else None
        elif status == "queued" and job_id in starts:
            wait_low, wait_high = starts[job_id]
            low = wait_low + duration["low"] if wait_low is not None and duration["low"] is not None else None
            high = wait_high + duration["high"] if wait_high is not None and duration["high"] is not None else None
            start_at = aware_utc(now) + timedelta(seconds=wait_low) if wait_low is not None else None
            finish_at = aware_utc(now) + timedelta(seconds=low) if low is not None else None
        else:
            low = high = None
            start_at = finish_at = None
        quality = duration["quality"] if low is not None and high is not None else "unknown"
        output[job_id] = {
            "estimated_start_at": iso_utc(start_at), "estimated_finish_at": iso_utc(finish_at),
            "remaining_low_seconds": low, "remaining_high_seconds": high,
            "display_progress": display, "real_progress": real, "quality": quality,
            "sample_count": duration["sample_count"], "updated_at": iso_utc(now),
            "low_sample": duration["low_sample"], "match_level": duration["match_level"],
        }
    return output


def aggregate_estimates(estimates: Iterable[Mapping[str, Any]], *, now: datetime) -> dict[str, Any]:
    """Parallel parents finish at the last child's finish, not the sum of durations."""
    rows = list(estimates)
    def latest(field: str) -> Any:
        values = [row.get(field) for row in rows]
        return max(values) if values and all(v is not None for v in values) else None
    low = latest("remaining_low_seconds")
    high = latest("remaining_high_seconds")
    quality = "unknown" if low is None or high is None else "fallback" if any(row.get("quality") != "history" for row in rows) else "history"
    active = [row for row in rows if row.get("remaining_low_seconds") != 0 or row.get("remaining_high_seconds") != 0]
    finish_values = [row.get("estimated_finish_at") for row in active]
    finish = max(finish_values) if finish_values and all(value is not None for value in finish_values) else None
    if not active:
        finish = max((row["estimated_finish_at"] for row in rows if row.get("estimated_finish_at")), default=None)
    return {"estimated_start_at": min((row["estimated_start_at"] for row in rows if row.get("estimated_start_at")), default=None),
            "estimated_finish_at": finish,
            "remaining_low_seconds": low, "remaining_high_seconds": high,
            "display_progress": None, "real_progress": None, "quality": quality,
            "sample_count": min((row.get("sample_count", 0) for row in rows), default=0),
            "updated_at": iso_utc(now)}
