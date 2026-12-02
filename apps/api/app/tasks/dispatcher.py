"""B2 plugs actual pool ordering/capacity/cancellation/retry into this registry."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from threading import RLock
from typing import Any


class DispatcherUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class PoolAdapter:
    name: str
    kinds: frozenset[str]
    snapshot: Callable[[], Mapping[str, Any]]
    cancel: Callable[[str], Any] | None = None
    retry: Callable[..., Any] | None = None


_lock = RLock()
_pools: dict[str, PoolAdapter] = {}


def register_pool(
    name: str,
    *,
    kinds: Iterable[str],
    snapshot: Callable[[], Mapping[str, Any]],
    cancel: Callable[[str], Any] | None = None,
    retry: Callable[..., Any] | None = None,
) -> None:
    """snapshot: capacity, running_job_ids, queued_job_ids (FIFO), worker_alive.

    Callback registration performs no I/O and does not start workers. Capacity must
    be read from the actual executor/config on each snapshot, not a UI constant.
    """
    adapter = PoolAdapter(name, frozenset(kinds), snapshot, cancel, retry)
    with _lock:
        for other in _pools.values():
            if other.name != name and other.kinds & adapter.kinds:
                raise ValueError("job kind already registered to another pool")
        _pools[name] = adapter


def unregister_pool(name: str) -> None:
    with _lock:
        _pools.pop(name, None)


def pool_snapshots(session: Any = None) -> list[dict[str, Any]]:
    with _lock:
        adapters = tuple(_pools.values())
    result = []
    for adapter in adapters:
        try:
            raw = dict(adapter.snapshot())
            capacity = raw.get("capacity")
            if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity < 0:
                raise ValueError("pool capacity is not known")
            running = list(dict.fromkeys(raw.get("running_job_ids", [])))
            queued = list(dict.fromkeys(raw.get("queued_job_ids", [])))
            coordinators = set(raw.get("coordinator_job_ids", []))
            if session is not None:
                from ..models import Job

                # analyze parents coordinate children; they are not executor slots.
                coordinators.update(row.id for row in session.query(Job).filter(
                    Job.id.in_(set(running) | set(queued)), Job.job_kind == "analyze").all())
            running = [job_id for job_id in running if job_id not in coordinators]
            queued = [job_id for job_id in queued if job_id not in coordinators]
            result.append({
                "name": adapter.name,
                "kinds": sorted(adapter.kinds),
                "capacity": capacity,
                "running_job_ids": running,
                "queued_job_ids": queued,
                "running_count": len(running),
                "queued_count": len(queued),
                "worker_alive": raw.get("worker_alive"),
                "available": True,
            })
        except Exception:  # A broken snapshot must not pretend the pool is empty.
            result.append({"name": adapter.name, "kinds": sorted(adapter.kinds),
                           "capacity": None, "running_count": None, "queued_count": None,
                           "running_job_ids": [], "queued_job_ids": [],
                           "worker_alive": None, "available": False})
    return result


def _adapter(kind: str) -> PoolAdapter:
    with _lock:
        match = next((p for p in _pools.values() if kind in p.kinds), None)
    if match is None:
        raise DispatcherUnavailable(f"worker pool is not connected for {kind}")
    return match


def dispatch_cancel(job_id: str, kind: str) -> Any:
    callback = _adapter(kind).cancel
    if callback is None:
        raise DispatcherUnavailable("this pool has no cancellation handler")
    return callback(job_id)


def dispatch_retry(job_id: str, kind: str, *, confirmed_uncertain: bool = False,
                   failed_units_only: bool = True, client_idempotency_key: str | None = None,
                   created_by: str | None = None) -> Any:
    """B2 creates the new Operation/JobRun under lifecycle guards, then enqueues.

    Only failed units should be retried; success history/old attempts are retained.
    The callback must reject interrupted attempts without explicit confirmation.
    """
    callback = _adapter(kind).retry
    if callback is None:
        raise DispatcherUnavailable("this pool has no retry handler")
    return callback(job_id, confirmed_uncertain=confirmed_uncertain,
                    failed_units_only=failed_units_only, client_idempotency_key=client_idempotency_key,
                    created_by=created_by)
