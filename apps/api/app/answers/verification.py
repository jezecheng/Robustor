"""Independent opinions and version invalidation; no automatic answer mutation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import Any

from ..schemas import VerificationOpinionOut
from .errors import AnswerError

CATEGORIES = ("correctness", "completeness", "latex", "consistency")
_SEVERITY = {"pass": "info", "warning": "warning", "unknown": "warning", "fail": "error"}


def normalize_opinions(
    payload: Mapping[str, Any], *, targets: Sequence[tuple[str, str | None]],
) -> tuple[list[dict[str, Any]], str, str]:
    """A passed result needs explicit, complete opinions, never self-confidence."""
    if not isinstance(payload, Mapping):
        raise AnswerError(422, "invalid_verification_response", "校验响应必须是 JSON 对象")
    raw = payload.get("opinions")
    if not isinstance(raw, list) or not raw or len(raw) > max(1, len(targets)) * 16:
        raise AnswerError(422, "invalid_verification_response", "校验响应缺少有界意见列表")
    if not targets or len(set(targets)) != len(targets):
        raise AnswerError(422, "invalid_verification_targets", "校验目标无效或重复")
    allowed = set(targets)
    found: set[tuple[str, str | None, str]] = set()
    opinions: list[dict[str, Any]] = []
    for opinion in raw:
        if not isinstance(opinion, Mapping):
            raise AnswerError(422, "invalid_verification_opinion", "校验意见必须是 JSON 对象")
        problem_id, part_id = opinion.get("problem_id"), opinion.get("part_id")
        if not isinstance(problem_id, str) or part_id is not None and not isinstance(part_id, str):
            raise AnswerError(422, "invalid_verification_opinion", "校验意见目标 ID 无效")
        identity = (problem_id, part_id)
        code, outcome = opinion.get("code"), opinion.get("outcome")
        if identity not in allowed or code not in CATEGORIES or not isinstance(outcome, str) or outcome not in _SEVERITY:
            raise AnswerError(422, "invalid_verification_opinion", "校验意见目标、类别或结论无效")
        detail, path = opinion.get("detail"), opinion.get("path")
        if not isinstance(detail, str) or not detail.strip() or len(detail) > 32 * 1024 or path is not None and (not isinstance(path, str) or len(path) > 256):
            raise AnswerError(422, "invalid_verification_opinion", "校验意见说明或路径无效")
        item = {"code": code, "outcome": outcome, "severity": _SEVERITY[outcome],
                "detail": detail, "problem_id": identity[0], "part_id": identity[1], "path": path}
        # An untrusted severity/confidence cannot turn an unknown/fail into passed.
        VerificationOpinionOut.model_validate(item)
        opinions.append(item)
        found.add((*identity, code))
    if any((*identity, category) not in found for identity in targets for category in CATEGORIES):
        raise AnswerError(422, "incomplete_verification_opinions", "每个校验目标必须包含正确性、完整性、LaTeX 和一致性意见")
    summary = payload.get("summary", "")
    if not isinstance(summary, str) or len(summary) > 32 * 1024:
        raise AnswerError(422, "invalid_verification_summary", "校验汇总说明无效")
    outcomes = {opinion["outcome"] for opinion in opinions}
    status = "failed" if "fail" in outcomes else "warning" if outcomes.intersection({"warning", "unknown"}) else "passed"
    return opinions, summary, status


def versions_snapshot(problems: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Input versions already computed by workflow, not an independent Lock map."""
    result: dict[str, Any] = {}
    for problem in problems:
        identity = problem["problem_id"]
        content_revision = problem["content_revision"]
        versions = problem["answer_field_versions"]
        if not isinstance(identity, str) or identity in result or not isinstance(content_revision, int) or isinstance(content_revision, bool) or content_revision < 1:
            raise AnswerError(422, "invalid_verification_basis", "校验内容版本快照无效")
        if not isinstance(versions, Mapping) or any(not isinstance(path, str) or not isinstance(version, int)
                                                  or isinstance(version, bool) or version < 0 for path, version in versions.items()):
            raise AnswerError(422, "invalid_verification_basis", "校验答案字段版本快照无效")
        result[identity] = {"content_revision": content_revision, "answer_field_versions": deepcopy(dict(versions))}
    return result


def verification_is_stale(saved: Mapping[str, Any], current: Mapping[str, Any]) -> bool:
    # Adding/removing a retained problem/part changes the checked scope as well.
    if not saved or saved.keys() != current.keys():
        return True
    for identity, basis in saved.items():
        latest = current[identity]
        if not isinstance(basis, Mapping) or not isinstance(latest, Mapping):
            return True
        if basis.get("content_revision") != latest.get("content_revision"):
            return True
        if basis.get("answer_field_versions") != latest.get("answer_field_versions"):
            return True
    return False
