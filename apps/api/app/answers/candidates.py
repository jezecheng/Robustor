"""Pure OCR candidates and explicit stable-ID binding, not an answer/Lock store.

Workflow supplies effective field versions. These helpers compare snapshots but
never independently decide Lock coverage or write Solution/reference/tags.
"""

from __future__ import annotations

import math
import unicodedata
import uuid
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from ..schemas import RecognitionApplyIn, RecognitionCandidateOut
from .errors import AnswerError

MAX_CANDIDATES = 256
MAX_TEXT_CHARS = 256 * 1024
MAX_TRANSCRIPT_CHARS = 2 * 1024 * 1024
MAX_STEPS = 256


@dataclass(frozen=True)
class PartBasis:
    part_id: str
    number: str = ""


@dataclass(frozen=True)
class ProblemBasis:
    """Internal queue-time basis, derived by B1 from actual M0 objects."""

    problem_id: str
    revision: int
    content_revision: int
    number: str = ""
    section: str = ""
    parts: tuple[PartBasis, ...] = ()
    # Effective versions computed using B1 field_version, including module parents.
    answer_field_versions: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class ApplyPlan:
    problem_id: str
    expected_revision: int
    payload: dict[str, Any]
    update_paths: tuple[str, ...]
    candidate_ids: tuple[str, ...]
    bindings: tuple[tuple[str, str | None], ...]


def number_key(value: str) -> str:
    """Only typographic equivalents; never infer digits from text or array order."""
    value = unicodedata.normalize("NFKC", value).strip()
    if value.startswith("(") and value.endswith(")"):
        value = value[1:-1].strip()
    return value.removesuffix(".").removesuffix("、").strip()


def answer_paths(problem: ProblemBasis, part_id: str | None = None) -> tuple[str, ...]:
    if part_id is not None:
        if part_id not in {part.part_id for part in problem.parts}:
            raise AnswerError(422, "answer_part_not_found", "目标小问不存在")
        return (f"parts/{part_id}/answer", f"parts/{part_id}/steps")
    paths = ["answer", "steps"]
    for part in problem.parts:
        paths.extend((f"parts/{part.part_id}/answer", f"parts/{part.part_id}/steps"))
    return tuple(paths)


def _text(raw: Mapping[str, Any], name: str, *, limit: int = MAX_TEXT_CHARS) -> str:
    value = raw.get(name, "")
    if not isinstance(value, str) or len(value) > limit:
        raise AnswerError(422, "invalid_ocr_candidate", f"OCR 候选的 {name} 字段无效或过长")
    return value  # LaTeX, whitespace and visible mistakes stay byte-for-byte text.


def _steps(raw: Mapping[str, Any]) -> list[dict[str, Any] | str] | None:
    if "steps" not in raw:
        return None
    steps = raw["steps"]
    if not isinstance(steps, list) or len(steps) > MAX_STEPS:
        raise AnswerError(422, "invalid_ocr_steps", "OCR 步骤必须是有界列表")
    result: list[dict[str, Any] | str] = []
    for step in steps:
        if isinstance(step, str):
            if len(step) > MAX_TEXT_CHARS:
                raise AnswerError(422, "invalid_ocr_steps", "OCR 步骤过长")
            result.append(step)
        elif isinstance(step, Mapping):
            item = {"content": _text(step, "content")}
            if "reason" in step:
                item["reason"] = _text(step, "reason")
            if "step" in step:
                if not isinstance(step["step"], int) or isinstance(step["step"], bool):
                    raise AnswerError(422, "invalid_ocr_steps", "OCR 步骤编号无效")
                item["step"] = step["step"]
            result.append(item)
        else:
            raise AnswerError(422, "invalid_ocr_steps", "OCR 步骤格式无效")
    return result


def _evidence(raw: Mapping[str, Any], known: Sequence[str]) -> list[str]:
    supplied = raw.get("evidence_ids")
    if supplied is None:
        supplied = [raw["evidence_id"]] if raw.get("evidence_id") else ([known[0]] if len(known) == 1 else [])
    if not isinstance(supplied, list) or any(not isinstance(item, str) or item not in known for item in supplied):
        raise AnswerError(422, "unknown_ocr_evidence", "OCR 候选引用了不属于本次识别的图片")
    return list(dict.fromkeys(supplied))


def _choices(problems: Sequence[ProblemBasis], *, all_parts: bool = False) -> list[dict[str, str | None]]:
    result: list[dict[str, str | None]] = []
    for problem in problems:
        if all_parts and problem.parts:
            result.extend({"problem_id": problem.problem_id, "part_id": part.part_id, "number": problem.number,
                           "part_number": part.number, "section": problem.section} for part in problem.parts)
        else:
            result.append({"problem_id": problem.problem_id, "part_id": None, "number": problem.number,
                           "part_number": "", "section": problem.section})
    return result


def _match(
    candidate: dict[str, Any], problems: Sequence[ProblemBasis],
    target_problem_id: str | None, target_part_id: str | None,
) -> None:
    printed = number_key(candidate["number"])
    if target_problem_id:
        pool = [problem for problem in problems if problem.problem_id == target_problem_id]
        if not pool:
            raise AnswerError(422, "answer_target_not_found", "识别目标题目不在快照中")
        # Explicit user target is reliable; a contradictory visible number is not.
        if printed and printed != number_key(pool[0].number):
            candidate["binding_options"] = _choices(pool, all_parts=True)
            candidate["binding_issue"] = "printed_number_mismatch"
            return
    elif printed:
        pool = [problem for problem in problems if number_key(problem.number) == printed]
    else:
        candidate["binding_options"] = _choices(problems, all_parts=True)
        candidate["binding_issue"] = "missing_printed_number"
        return
    if len(pool) != 1:
        candidate["match_status"] = "ambiguous" if pool else "unmatched"
        candidate["binding_options"] = _choices(pool or problems, all_parts=True)
        candidate["binding_issue"] = "duplicate_printed_number" if pool else "printed_number_not_found"
        return
    problem = pool[0]
    part_number = number_key(candidate["part_number"])
    part_id = None
    if target_part_id:
        parts = [part for part in problem.parts if part.part_id == target_part_id]
        if not parts:
            raise AnswerError(422, "answer_part_not_found", "识别目标小问不在快照中")
        if part_number and part_number != number_key(parts[0].number):
            candidate["binding_options"] = _choices(pool, all_parts=True)
            candidate["binding_issue"] = "printed_part_number_mismatch"
            return
        part_id = target_part_id
    elif problem.parts:
        parts = [part for part in problem.parts if part_number and number_key(part.number) == part_number]
        if len(parts) != 1:
            candidate["match_status"] = "ambiguous" if len(parts) > 1 or not part_number else "unmatched"
            candidate["binding_options"] = _choices(pool, all_parts=True)
            candidate["binding_issue"] = "duplicate_or_missing_part_number" if len(parts) > 1 or not part_number else "part_number_not_found"
            return
        part_id = parts[0].part_id
    elif part_number:
        candidate["binding_options"] = _choices(pool)
        candidate["binding_issue"] = "part_number_without_known_parts"
        return
    candidate.update(problem_id=problem.problem_id, part_id=part_id, match_status="matched",
                     content_revision=problem.content_revision, expected_revision=problem.revision,
                     answer_field_versions=dict(problem.answer_field_versions),
                     binding_options=[{"problem_id": problem.problem_id, "part_id": part_id}])


def normalize_candidates(
    payload: Mapping[str, Any], *, evidence_ids: Sequence[str], problems: Sequence[ProblemBasis],
    target_problem_id: str | None = None, target_part_id: str | None = None,
    id_factory: Callable[[], str] = lambda: uuid.uuid4().hex,
) -> tuple[list[dict[str, Any]], str]:
    if not isinstance(payload, Mapping):
        raise AnswerError(422, "invalid_ocr_response", "OCR 响应必须是 JSON 对象")
    raw_candidates = payload.get("candidates")
    if not isinstance(raw_candidates, list) or len(raw_candidates) > MAX_CANDIDATES:
        raise AnswerError(422, "invalid_ocr_response", "OCR 响应缺少有界候选列表")
    if target_part_id and not target_problem_id:
        raise AnswerError(422, "answer_part_requires_problem", "小问目标必须同时指定题目")
    if len({problem.problem_id for problem in problems}) != len(problems):
        raise AnswerError(422, "invalid_answer_basis", "目标题目 ID 重复")
    candidates: list[dict[str, Any]] = []
    transcript_chars = 0
    for raw in raw_candidates:
        if not isinstance(raw, Mapping):
            raise AnswerError(422, "invalid_ocr_candidate", "OCR 候选必须是 JSON 对象")
        evidence = _evidence(raw, evidence_ids)
        confidence = raw.get("confidence")
        if confidence is not None and (isinstance(confidence, bool) or not isinstance(confidence, (int, float))
                                       or not math.isfinite(confidence) or not 0 <= confidence <= 1):
            raise AnswerError(422, "invalid_ocr_confidence", "OCR 置信度必须为 null 或 0 到 1 的数值")
        candidate = {
            "candidate_id": id_factory(), "evidence_id": evidence[0] if len(evidence) == 1 else None,
            "evidence_ids": evidence, "problem_id": None, "part_id": None,
            "number": _text(raw, "number", limit=128), "section": _text(raw, "section", limit=256),
            "part_number": _text(raw, "part_number", limit=128), "answer_latex": _text(raw, "answer_latex"),
            "answer_text": _text(raw, "answer_text"), "confidence": confidence,
            "note": _text(raw, "note", limit=8192), "match_status": "unmatched",
            "content_revision": None, "expected_revision": None,
        }
        steps = _steps(raw)
        if steps is not None:
            candidate["steps"] = steps
        transcript_chars += sum(len(candidate[key]) for key in ("answer_latex", "answer_text", "note"))
        for step in steps or []:
            transcript_chars += len(step) if isinstance(step, str) else sum(len(v) for v in step.values() if isinstance(v, str))
        if transcript_chars > MAX_TRANSCRIPT_CHARS:
            raise AnswerError(422, "ocr_response_too_large", "OCR 转录文本总长度超限")
        _match(candidate, problems, target_problem_id, target_part_id)
        candidates.append(candidate)
    if len({item["candidate_id"] for item in candidates}) != len(candidates):
        raise AnswerError(422, "duplicate_candidate_id", "候选 ID 生成失败")
    # Multiple OCR fragments for one stable target need teacher resolution, not
    # last-write-wins or an implicit concatenate based on page/array order.
    counts = Counter((item["problem_id"], item["part_id"]) for item in candidates if item["match_status"] == "matched")
    for candidate in candidates:
        if candidate["match_status"] == "matched" and counts[(candidate["problem_id"], candidate["part_id"])] > 1:
            candidate.update(problem_id=None, part_id=None, match_status="ambiguous", content_revision=None,
                             expected_revision=None, binding_issue="multiple_candidates_for_target")
            candidate.pop("answer_field_versions", None)
        # Actual M0 DTO checks the response; unknown confidence stays None.
        RecognitionCandidateOut.model_validate(candidate)
    return candidates, _text(payload, "notes", limit=32 * 1024)


def snapshot_conflicts(saved: ProblemBasis, current: ProblemBasis, paths: Sequence[str]) -> list[str]:
    if saved.problem_id != current.problem_id or saved.content_revision != current.content_revision:
        return ["content_revision"]
    # Missing effective versions are not accepted as an invented zero snapshot.
    return [path for path in paths if path not in saved.answer_field_versions
            or path not in current.answer_field_versions
            or saved.answer_field_versions[path] != current.answer_field_versions[path]]


def plan_application(
    candidates: Sequence[Mapping[str, Any]], request: RecognitionApplyIn, *,
    saved_problems: Sequence[ProblemBasis], current_problems: Sequence[ProblemBasis],
    target_problem_id: str | None = None, target_part_id: str | None = None,
) -> list[ApplyPlan]:
    """All-or-nothing preflight. B1 must still fresh-read/guard the actual write."""
    candidate_map = {candidate["candidate_id"]: candidate for candidate in candidates}
    saved_map = {problem.problem_id: problem for problem in saved_problems}
    current_map = {problem.problem_id: problem for problem in current_problems}
    seen_candidates: set[str] = set()
    seen_targets: set[tuple[str, str | None]] = set()
    grouped: dict[str, dict[str, Any]] = {}
    for item in request.items:
        candidate = candidate_map.get(item.candidate_id)
        if candidate is None:
            raise AnswerError(404, "answer_candidate_not_found", "识别候选不存在")
        if candidate.get("match_status") in {"applied", "rejected", "stale"}:
            raise AnswerError(409, "answer_candidate_not_applicable", "候选已应用、拒绝或过期，请刷新")
        if item.candidate_id in seen_candidates or (item.problem_id, item.part_id) in seen_targets:
            raise AnswerError(422, "duplicate_answer_binding", "同一候选或同一目标不能在本次应用中重复绑定")
        seen_candidates.add(item.candidate_id)
        seen_targets.add((item.problem_id, item.part_id))
        saved, current = saved_map.get(item.problem_id), current_map.get(item.problem_id)
        if saved is None or current is None or target_problem_id and item.problem_id != target_problem_id:
            raise AnswerError(422, "answer_binding_out_of_scope", "只能绑定本次识别快照中的目标题目")
        if target_part_id and item.part_id != target_part_id:
            raise AnswerError(422, "answer_binding_out_of_scope", "只能绑定本次明确指定的小问")
        if current.revision != item.expected_revision:
            raise AnswerError(409, "revision_conflict", "题目已被修改，请保留候选并刷新后重试", current_revision=current.revision)
        if current.parts and item.part_id is None:
            raise AnswerError(422, "answer_part_binding_required", "多小问题必须明确绑定稳定 part_id，不能覆盖根汇总答案")
        if item.part_id is not None and item.part_id not in {part.part_id for part in saved.parts}:
            raise AnswerError(422, "answer_part_not_found", "小问不存在或不属于本次识别快照")
        fields: dict[str, Any] = {}
        answer = candidate.get("answer_latex") or candidate.get("answer_text")
        if answer:
            fields["answer"] = answer
        # Empty/model-default steps never clear an existing teacher solution.
        if candidate.get("steps"):
            fields["steps"] = deepcopy(candidate["steps"])
        if not fields:
            raise AnswerError(422, "empty_answer_candidate", "候选没有可应用的答案或步骤")
        paths = tuple(f"parts/{item.part_id}/{key}" if item.part_id else key for key in fields)
        conflicts = snapshot_conflicts(saved, current, paths)
        if conflicts:
            raise AnswerError(409, "answer_candidate_stale", "题干或目标答案字段已变化，旧候选不能覆盖新内容",
                              current_revision=current.revision, conflicting_paths=conflicts)
        group = grouped.setdefault(item.problem_id, {"revision": item.expected_revision, "payload": {}, "paths": [], "ids": [], "bindings": []})
        if group["revision"] != item.expected_revision:
            raise AnswerError(422, "inconsistent_answer_revision", "同一题目的应用版本必须一致")
        if item.part_id:
            group["payload"].setdefault("parts", []).append({"part_id": item.part_id, **fields})
        else:
            group["payload"].update(fields)
        group["paths"].extend(paths)
        group["ids"].append(item.candidate_id)
        group["bindings"].append((item.candidate_id, item.part_id))
    return [ApplyPlan(problem_id, group["revision"], group["payload"], tuple(group["paths"]),
                      tuple(group["ids"]), tuple(group["bindings"])) for problem_id, group in sorted(grouped.items())]
