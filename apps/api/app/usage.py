"""Legacy logical-call compatibility. Real transports use observability.record_attempt.

All writes use independent Sessions. A callback inside a tracked transport enriches
that existing HTTP attempt, never adds a second logical-call row.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from .models import AiUsageLog
from .observability.context import current_attempt
from .observability.redaction import redact_text
from .observability.session import independent_factory
from .observability.usage import TOKEN_FIELDS, normalize_usage

logger = logging.getLogger(__name__)


def usage_counts(usage: dict | None) -> dict[str, int]:
    """Old integer-only consumers; new audit/API uses nullable normalize_usage."""
    facts = normalize_usage(usage)
    return {field: int(facts[field] or 0) for field in TOKEN_FIELDS}


def record_ai_usage(
    session: Session | None,
    *,
    scene: str,
    provider_name: str,
    model: str,
    success: bool,
    provider_id: str | None = None,
    job_id: str | None = None,
    document_id: str | None = None,
    latency_ms: int = 0,
    error: str | None = None,
    usage: dict | None = None,
    request_id: str | None = None,
    operation_id: str | None = None,
    problem_id: str | None = None,
) -> None:
    """Legacy rows have unknown HTTP attempt identities; never fabricate attempt=1."""
    attempt = current_attempt()
    if attempt is not None:
        attempt.enrich(scene=scene, provider_id=provider_id, provider_name=provider_name,
                       model=model, job_id=job_id, document_id=document_id,
                       problem_id=problem_id, operation_id=operation_id)
        return
    if session is None:
        return
    facts = normalize_usage(usage)
    try:
        with independent_factory(session)() as audit_session:
            if request_id:
                # Explicit audited identity is update-only, even outside callback scope.
                row = audit_session.get(AiUsageLog, request_id)
                if row is not None and getattr(row, "record_kind", None) == "http_attempt":
                    row.provider_id = provider_id or row.provider_id
                    row.provider_name = provider_name or row.provider_name
                    audit_session.commit()
                return
            row = AiUsageLog(
                scene=scene[:32],
                provider_id=provider_id,
                provider_name=(provider_name or "未命名配置")[:128],
                model=(model or "")[:128],
                job_id=job_id,
                document_id=document_id,
                success=success,
                error=redact_text(error)[:500] if error else None,
                latency_ms=max(0, int(latency_ms)),
                **usage_counts(usage),
            )
            for name, value in (("record_kind", "legacy_logical"), ("usage_known", facts["usage_known"]),
                                ("operation_id", operation_id), ("problem_id", problem_id),
                                ("attempt_no", None), ("call_id", None), ("status", "unknown"),
                                ("usage_json", {key: facts[key] for key in TOKEN_FIELDS})):
                if hasattr(AiUsageLog, name):
                    setattr(row, name, value)
            audit_session.add(row)
            audit_session.commit()
    except Exception:  # noqa: BLE001 - 用量记录失败不影响业务
        # Do not roll back or commit the caller, and do not print possibly secret SQL.
        logger.error("legacy AI usage recording unavailable; business Session untouched")
