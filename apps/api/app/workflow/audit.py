"""Small, transaction-bound workflow audit records; never external HTTP."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy.orm import Session

from .. import models
from .errors import WorkflowError


def record_audit(
    session: Session, action: str, *, actor_id: str | None, document_id: str,
    problem_id: str | None = None, revision_before: int | None = None,
    revision_after: int | None = None, detail: Mapping[str, Any] | None = None,
    operation_id: str | None = None, job_id: str | None = None,
) -> None:
    model = getattr(models, "AuditEvent", None)
    if model is None:
        raise WorkflowError(503, "workflow_contract_unavailable", "工作流审计模型尚未同步")
    session.add(model(action=action, actor_id=actor_id, document_id=document_id,
                      problem_id=problem_id, revision_before=revision_before,
                      revision_after=revision_after, detail_json=dict(detail or {}),
                      operation_id=operation_id, job_id=job_id))
