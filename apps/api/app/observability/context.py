"""Worker-scoped identities, propagated into every real HTTP attempt."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any, Iterator
from uuid import uuid4


@dataclass(frozen=True)
class TraceContext:
    operation_id: str | None = None
    job_id: str | None = None
    run_id: str | None = None
    document_id: str | None = None
    problem_id: str | None = None
    operation_started_at: Any = None
    subject: str | None = None
    display_name: str | None = None
    document_name: str | None = None
    problem_number: str | None = None
    operation_kind: str | None = None
    parent_job_id: str | None = None


_context: ContextVar[TraceContext] = ContextVar("ai_trace_context", default=TraceContext())
# Old provider usage callbacks can enrich an audited attempt, not append a duplicate.
_attempt: ContextVar[Any] = ContextVar("ai_tracked_attempt", default=None)
_captures: ContextVar[tuple[list[Any], ...]] = ContextVar("ai_attempt_captures", default=())


def current_context() -> TraceContext:
    return _context.get()


def current_attempt() -> Any:
    return _attempt.get()


def new_call_id() -> str:
    return uuid4().hex


def observe_attempt(attempt: Any) -> None:
    for capture in _captures.get():
        capture.append(attempt)


@contextmanager
def capture_calls() -> Iterator[list[Any]]:
    """Capture identities around unchanged complete_json callers; thread/context scoped."""
    calls: list[Any] = []
    token = _captures.set((*_captures.get(), calls))
    try:
        yield calls
    finally:
        _captures.reset(token)


@contextmanager
def bind_context(**values: Any) -> Iterator[TraceContext]:
    if "job_run_id" in values:  # Transitional internal alias, not a public DTO.
        values["run_id"] = values.pop("job_run_id")
    context = replace(current_context(), **values)
    token = _context.set(context)
    try:
        yield context
    finally:
        _context.reset(token)


@contextmanager
def tracked_attempt(attempt: Any) -> Iterator[Any]:
    token = _attempt.set(attempt)
    try:
        yield attempt
    finally:
        _attempt.reset(token)
