"""The analysis Solution JSON is the only editable global answer source."""

from __future__ import annotations

import unicodedata
from collections import Counter
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .content import iter_parts, part_labels, merge_object, validate_part_id
from .errors import InvalidPatch


@dataclass(frozen=True)
class PartMatchIssue:
    index: int
    code: str
    number: str
    candidate: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {"index": self.index, "code": self.code, "number": self.number,
                "candidate": deepcopy(self.candidate)}


def _number(value: Any) -> str:
    value = str(value or "").strip()
    for index, circle in enumerate("①②③④⑤⑥⑦⑧⑨⑩", start=1):
        value = value.replace(circle, f"circled{index}")
    value = unicodedata.normalize("NFKC", value)
    return value.strip("() .、")


def adapt_legacy_analysis_fields(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Read/merge adapter for the original V1 solution shape, without new truth."""
    result = deepcopy(dict(payload))
    if "knowledge" not in result and isinstance(result.get("knowledge_points"), list):
        result["knowledge"] = {"direct": deepcopy(result["knowledge_points"]), "prerequisites": []}
    if "thinking" not in result and "thinking_path" in result:
        result["thinking"] = deepcopy(result["thinking_path"])
    if "mistakes" not in result and "common_mistakes" in result:
        result["mistakes"] = deepcopy(result["common_mistakes"])
    if isinstance(result.get("parts"), list):
        result["parts"] = [adapt_legacy_analysis_fields(part) if isinstance(part, Mapping) else part for part in result["parts"]]
    return result


def adapt_analysis_candidate(
    payload: Mapping[str, Any], content: Mapping[str, Any]
) -> tuple[dict[str, Any], tuple[PartMatchIssue, ...]]:
    """Bind original prompt numbers only when the match is unique.

    Never match by array position. Unknown/ambiguous children are returned as
    review candidates rather than silently overwriting a similarly numbered one.
    """
    result = adapt_legacy_analysis_fields(payload)
    if "parts" not in result:
        return result, ()
    raw_parts = result["parts"]
    if not isinstance(raw_parts, list):
        raise InvalidPatch("invalid_parts", "解析的小问必须是对象数组")
    known = {part["part_id"]: part for part in iter_parts(content)
             if isinstance(part, Mapping) and part.get("part_id")}
    number_ids: dict[str, list[str]] = {}
    for part_id, part in known.items():
        if key := _number(part.get("number")):
            number_ids.setdefault(key, []).append(part_id)
    direct_ids: dict[str, list[str]] = {}
    for part in content.get("parts", []) or []:
        direct_ids.setdefault(_number(part.get("number")), []).append(part["part_id"])
    matches: list[tuple[int, dict[str, Any], str | None, str | None]] = []
    for index, raw in enumerate(raw_parts):
        if not isinstance(raw, Mapping):
            raise InvalidPatch("invalid_parts", "解析的小问必须是对象数组")
        candidate = deepcopy(dict(raw))
        part_id = candidate.get("part_id")
        code = None
        if part_id:
            if part_id not in known:
                code = "part_not_found"
        else:
            key = _number(candidate.get("number"))
            ids = direct_ids.get(key) or number_ids.get(key, [])
            if len(ids) == 1:
                part_id = ids[0]
            else:
                code = "ambiguous_part_number" if len(ids) > 1 else "unmatched_part_number"
        matches.append((index, candidate, part_id, code))
    counts = Counter(part_id for _, _, part_id, code in matches if part_id and code is None)
    bound: list[dict[str, Any]] = []
    issues: list[PartMatchIssue] = []
    for index, candidate, part_id, code in matches:
        if code is None and counts[part_id] > 1:
            code = "duplicate_part_candidate"
        if code:
            issues.append(PartMatchIssue(index, code, str(candidate.get("number") or ""), candidate))
        else:
            candidate["part_id"] = part_id
            candidate["number"] = str(known[part_id].get("number") or "")
            children = candidate.pop("parts", candidate.pop("sub_questions", [])) or []
            bound.append(candidate)
            if children:
                nested, nested_issues = adapt_analysis_candidate({"parts": children}, known[part_id])
                bound.extend(nested.get("parts") or [])
                issues.extend(nested_issues)
    result["parts"] = bound
    return result, tuple(issues)


def patch_analysis(
    existing: Mapping[str, Any], patch: Mapping[str, Any], content: Mapping[str, Any]
) -> dict[str, Any]:
    """Deep field PATCH; untouched children and unknown compatibility keys survive."""
    if {"id", "problem_id", "status", "publication_status", "source_key"}.intersection(patch):
        raise InvalidPatch("immutable_identity", "解析 PATCH 不能修改题目身份或发布状态")
    if content.get("parts") and "answer" in patch and not any(
        isinstance(part, Mapping) and "answer" in part for part in patch.get("parts", []) or []
    ):
        raise InvalidPatch("part_answers_required", "多小问答案请按稳定 part_id 编辑，顶层摘要由已保存小问派生")
    rest = deepcopy({key: value for key, value in patch.items() if key != "parts"})
    for key in ("answer",):
        if key in rest and rest[key] is None:
            rest[key] = ""
    for key in ("steps", "methods", "mistakes"):
        if key in rest and rest[key] is None:
            rest[key] = []
    if "knowledge" in rest:
        if rest["knowledge"] is None:
            rest["knowledge"] = {"direct": [], "prerequisites": []}
        elif isinstance(rest["knowledge"], Mapping):
            rest["knowledge"] = {key: [] if value is None else value for key, value in rest["knowledge"].items()}
    if isinstance(rest.get("thinking"), Mapping):
        rest["thinking"] = {key: ([] if key == "key_conditions" else "") if value is None else value
                            for key, value in rest["thinking"].items()}
    if isinstance(rest.get("difficulty"), Mapping):
        rest["difficulty"] = {key: "" if value is None else value for key, value in rest["difficulty"].items()}
    result = merge_object(existing, rest)
    if "parts" not in patch:
        return result
    edits = patch["parts"] or []
    if not isinstance(edits, list) or any(not isinstance(part, Mapping) for part in edits):
        raise InvalidPatch("invalid_parts", "解析的小问 PATCH 必须是对象数组")
    parts = deepcopy(result.get("parts") or [])
    if not isinstance(parts, list):
        raise InvalidPatch("invalid_parts", "原解析小问格式无效，需要人工复核")
    known = {part["part_id"]: part for part in iter_parts(content)
             if isinstance(part, Mapping) and part.get("part_id")}
    baseline = deepcopy(result)
    existing_ids = {part.get("part_id") for part in parts if isinstance(part, Mapping)}
    seen: set[str] = set()
    for edit in edits:
        part_id = validate_part_id(edit.get("part_id"))
        if part_id in seen:
            raise InvalidPatch("duplicate_part_id", "同一 PATCH 中不能多次修改一个小问")
        seen.add(part_id)
        if part_id not in known:
            raise InvalidPatch("part_not_found", "解析必须绑定当前内容中的稳定小问 ID")
        if known[part_id].get("parts") and "answer" in edit:
            raise InvalidPatch("part_answers_required", "含嵌套小问的答案摘要不可替代叶小问答案，请按叶小问稳定 ID 编辑")
        if "_delete" in edit:
            raise InvalidPatch("invalid_parts", "解析 PATCH 不能删除小问结构；请显式清空对应字段")
        if part_id in existing_ids:
            index = next(i for i, part in enumerate(parts)
                         if isinstance(part, Mapping) and part.get("part_id") == part_id)
            parts[index] = patch_analysis(parts[index], {key: value for key, value in edit.items() if key != "part_id"}, {"parts": []})
        else:
            index = len(parts)
            parts.append(patch_analysis({}, {key: value for key, value in edit.items() if key != "part_id"}, {"parts": []}))
            parts[index]["part_id"] = part_id
        parts[index]["number"] = str(known[part_id].get("number") or "")
    result["parts"] = parts
    if content.get("parts") and any("answer" in edit for edit in edits):
        by_id = {part["part_id"]: part for part in parts}
        for parent in iter_parts(content):
            if parent.get("parts"):
                value = by_id.get(parent["part_id"])
                if value is None:
                    value = {"part_id": parent["part_id"], "number": parent.get("number", "")}
                    parts.append(value)
                    by_id[parent["part_id"]] = value
                value["answer"] = reference_from_analysis(result, parent)
        result["answer"] = reference_from_analysis(result, content)
    for path in ("knowledge.direct", "knowledge.prerequisites", "methods"):
        root, _, child = path.partition(".")
        if content.get("parts") and any(root in edit and (not child or child in (edit.get(root) or {})) for edit in edits):
            summary = multipart_tag_summary(result, baseline, content, path)
            if child:
                result.setdefault(root, {})[child] = summary
            else:
                result[root] = summary
    return result


def reference_from_analysis(analysis: Mapping[str, Any], content: Mapping[str, Any]) -> str:
    """A per-child edit also updates the compatibility answer, not a stale summary."""
    children = content.get("parts") or []
    if not children:
        return str(analysis.get("answer") or "").strip()
    by_id = {part.get("part_id"): part for part in analysis.get("parts", []) or []
             if isinstance(part, Mapping) and part.get("part_id")}
    lines: list[str] = []
    for child, number in part_labels(content):
        part = by_id.get(child.get("part_id"), {})
        answer = str(part.get("answer") or "").strip()
        if answer:
            lines.append(f"{number} {answer}" if number else answer)
    return "\n\n".join(lines)


def multipart_tag_summary(
    analysis: Mapping[str, Any], baseline: Mapping[str, Any], content: Mapping[str, Any], path: str,
) -> list[str]:
    """Keep genuinely global tags, replace child-derived tags with merged children.

    In particular, an old root aggregate must not retain an overwritten unlocked
    child's old tag, nor import a locked child's rejected raw-AI tag.
    """
    tokens = path.split(".")

    def names(data: Mapping[str, Any]) -> list[str]:
        value: Any = data
        for key in tokens:
            value = value.get(key) if isinstance(value, Mapping) else None
        return [item for item in value or [] if isinstance(item, str) and item.strip()] if isinstance(value, list) else []

    old_child_names = {name for part in baseline.get("parts", []) or []
                       if isinstance(part, Mapping) for name in names(part)}
    result = [name for name in names(baseline) if name not in old_child_names]
    known = {part["part_id"] for part in iter_parts(content)}
    for part in analysis.get("parts", []) or []:
        if isinstance(part, Mapping) and part.get("part_id") in known:
            result.extend(names(part))
    return list(dict.fromkeys(result))


def missing_answer_paths(analysis: Mapping[str, Any], content: Mapping[str, Any]) -> list[str]:
    children = content.get("parts") or []
    if not children:
        return [] if str(analysis.get("answer") or "").strip() else ["answer"]
    by_id = {part.get("part_id"): part for part in analysis.get("parts", []) or []
             if isinstance(part, Mapping) and part.get("part_id")}
    return [f"parts/{child['part_id']}/answer" for child in iter_parts(content, leaves_only=True)
            if not str(by_id.get(child["part_id"], {}).get("answer") or "").strip()]


@dataclass(frozen=True)
class DerivedTag:
    type: str
    name: str
    weight: float
    path: str


def analysis_tags(analysis: Mapping[str, Any], content: Mapping[str, Any]) -> list[DerivedTag]:
    tags: list[DerivedTag] = []

    def add(data: Mapping[str, Any], prefix: str, direct: float, prerequisite: float, method: float):
        knowledge = data.get("knowledge") or {}
        if isinstance(knowledge, Mapping):
            for key, weight in (("direct", direct), ("prerequisites", prerequisite)):
                values = knowledge.get(key) or []
                if isinstance(values, list):
                    for name in values:
                        if isinstance(name, str) and name.strip():
                            tags.append(DerivedTag("knowledge", name.strip(), weight, f"{prefix}knowledge.{key}"))
        if isinstance(data.get("methods"), list):
            for name in data["methods"]:
                if isinstance(name, str) and name.strip():
                    tags.append(DerivedTag("method", name.strip(), method, f"{prefix}methods"))

    add(analysis, "", 1.0, 0.6, 1.0)
    known = {part["part_id"] for part in iter_parts(content) if part.get("part_id")}
    for part in analysis.get("parts", []) or []:
        if isinstance(part, Mapping) and part.get("part_id") in known:
            add(part, f"parts/{part['part_id']}/", 0.8, 0.5, 0.8)
    return tags
