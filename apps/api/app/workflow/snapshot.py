"""Read-only queue input facts; no model call, credentials, or image Base64."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..ai_config import DEFAULT_BASE_URL, DEFAULT_MODEL, FALLBACK_NAME, active_provider
from ..exam.prompts import PROMPT_VERSION, get_profile
from ..models import Problem, ProblemImage
from .content import flatten_content
from .errors import WorkflowError

_PRIVATE_KEYS = {"api_key", "apikey", "x_api_key", "x_apikey", "token", "authorization", "password", "secret", "access_token", "refresh_token",
                 "image_data", "image_base64", "base64", "api_secret"}


def _safe(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _safe(item) for key, item in value.items()
                if str(key).lower().replace("-", "_") not in _PRIVATE_KEYS}
    if isinstance(value, (list, tuple)):
        return [_safe(item) for item in value]
    if isinstance(value, datetime):
        value = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
        return value.isoformat().replace("+00:00", "Z")
    if isinstance(value, str):
        return "<omitted image>" if value.startswith("data:image/") else value
    if isinstance(value, bytes):
        return "<omitted binary>"
    if value is None or isinstance(value, (bool, int, float)):
        return value
    raise WorkflowError(422, "invalid_input_basis", "生成输入快照包含不支持的类型")


def input_basis_for_problem(
    session: Session, problem: Problem, content: Mapping[str, Any], extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        profile = get_profile(problem.subject)
    except ValueError as exc:
        raise WorkflowError(422, "unsupported_subject", str(exc)) from exc
    provider = active_provider(session)
    model = (provider.model if provider else "") or os.environ.get("VLM_MODEL") or DEFAULT_MODEL
    endpoint = (provider.base_url if provider else "") or os.environ.get("VLM_BASE_URL") or DEFAULT_BASE_URL
    templates = {"version": PROMPT_VERSION, "subject": problem.subject,
                 "system": profile["analysis_system"], "user_template": profile["analysis_user"].template}
    # Do not render/change the actual prompt here. B2 keeps its original complete
    # prompt builder and original image note, and records its rendered hash in B3.
    core = {"subject": problem.subject, "stem_latex": flatten_content(content), "content": _safe(content),
            "image_ids": list(session.scalars(select(ProblemImage.id).where(ProblemImage.problem_id == problem.id)
                                               .order_by(ProblemImage.sort_order, ProblemImage.id))),
            "provider": "vlm" if provider else os.environ.get("OCR_PROVIDER", "mock"),
            "provider_id": provider.id if provider else None,
            "provider_name": provider.name if provider else FALLBACK_NAME, "model": model,
            "endpoint_hash": hashlib.sha256(endpoint.encode()).hexdigest(),
            "prompt_version": PROMPT_VERSION,
            "prompt_template_hash": hashlib.sha256(json.dumps(templates, ensure_ascii=False, sort_keys=True).encode()).hexdigest()}
    result = _safe(extra or {})
    result.update(core)  # Caller metadata cannot replace fresh canonical input facts.
    return result
