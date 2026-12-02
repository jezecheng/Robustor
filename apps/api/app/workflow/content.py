"""Canonical content adapters. Printed numbers are never database identities.

The flattening format deliberately retains the existing English passage/title/
letter/sub-question format, and leaves mathematical LaTeX untouched. No prompt
text or template parameter is changed here.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping
from copy import deepcopy
from typing import Any

from .errors import InvalidPatch

JsonObject = dict[str, Any]
IdFactory = Callable[[], str]
PART_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
IDENTITY_FIELDS = frozenset({"id", "document_id", "source_key", "publication_status", "status"})


def new_part_id() -> str:
    return uuid.uuid4().hex


def _text(value: Any) -> str:
    return str(value or "").strip()


def validate_part_id(value: Any) -> str:
    if not isinstance(value, str) or not PART_ID_RE.fullmatch(value):
        raise InvalidPatch("invalid_part_id", "小问 ID 无效")
    return value


def _normal_part(raw: Mapping[str, Any], id_factory: IdFactory) -> JsonObject:
    part = deepcopy(dict(raw))
    part["part_id"] = validate_part_id(part.get("part_id") or id_factory())
    if "stem" not in part:
        part["stem"] = _text(part.get("stem_latex"))
    if part["stem"] is None:
        part["stem"] = ""
    if not isinstance(part["stem"], str):
        raise InvalidPatch("invalid_content", "小问题干必须是字符串")
    part.setdefault("number", "")
    part["number"] = str(part.get("number") or "")
    part.setdefault("options", [])
    if part["options"] is None:
        part["options"] = []
    if not isinstance(part["options"], (list, dict)):
        raise InvalidPatch("invalid_options", "选项必须是数组或对象")
    if isinstance(part["options"], dict) or any(not isinstance(item, str) for item in part["options"]):
        part["options"] = option_lines(part["options"])
    children = part.get("parts", part.get("sub_questions", [])) or []
    if not isinstance(children, list) or any(not isinstance(child, Mapping) for child in children):
        raise InvalidPatch("invalid_parts", "嵌套小问必须是对象数组")
    if children or "parts" in part or "sub_questions" in part:
        part["parts"] = [_normal_part(child, id_factory) for child in children]
    part.pop("sub_questions", None)
    return part


def iter_parts(content: Mapping[str, Any], *, leaves_only: bool = False):
    """Stable part IDs are unique across a Problem, including nested descendants."""
    for part in content.get("parts", []) or []:
        if not isinstance(part, Mapping):
            continue
        children = part.get("parts") or []
        if not leaves_only or not children:
            yield part
        yield from iter_parts(part, leaves_only=leaves_only)


def part_labels(content: Mapping[str, Any], prefix: str = ""):
    for part in content.get("parts", []) or []:
        label = prefix + str(part.get("number") or "")
        if part.get("parts"):
            yield from part_labels(part, label)
        else:
            yield part, label


def normalize_content(
    raw: Mapping[str, Any] | None,
    *,
    stem_latex: str = "",
    id_factory: IdFactory = new_part_id,
) -> JsonObject:
    """Adapt an extraction result once; persist the returned IDs with the problem.

    Calling this on canonical content is idempotent. Old extraction-only keys
    (bbox, figure descriptions, etc.) are retained, not rebuilt from a form.
    """
    content = deepcopy(dict(raw or {}))
    if "stem" not in content:
        content["stem"] = _text(content.get("stem_latex") or stem_latex)
    if content["stem"] is None:
        content["stem"] = ""
    if not isinstance(content["stem"], str):
        raise InvalidPatch("invalid_content", "题干必须是字符串")
    content.setdefault("options", [])
    if content["options"] is None:
        content["options"] = []
    if not isinstance(content["options"], (list, dict)):
        raise InvalidPatch("invalid_options", "选项必须是数组或对象")
    if isinstance(content["options"], dict) or any(not isinstance(item, str) for item in content["options"]):
        content["options"] = option_lines(content["options"])
    raw_parts = content.get("parts", content.get("sub_questions", [])) or []
    if not isinstance(raw_parts, list) or any(not isinstance(p, Mapping) for p in raw_parts):
        raise InvalidPatch("invalid_parts", "小问必须是对象数组")
    parts = [_normal_part(part, id_factory) for part in raw_parts]
    ids = [part["part_id"] for part in iter_parts({"parts": parts})]
    if len(set(ids)) != len(ids):
        raise InvalidPatch("duplicate_part_id", "小问 ID 不能重复")
    content["parts"] = parts
    # This is an input alias, not a second editable copy of the children.
    content.pop("sub_questions", None)
    return content


def merge_object(existing: Mapping[str, Any], patch: Mapping[str, Any]) -> JsonObject:
    """Missing is unchanged; explicit null/empty values clear that field only."""
    result = deepcopy(dict(existing))
    for key, value in patch.items():
        if isinstance(value, Mapping) and isinstance(result.get(key), Mapping):
            result[key] = merge_object(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


def patch_content(
    existing: Mapping[str, Any],
    patch: Mapping[str, Any],
    *,
    id_factory: IdFactory = new_part_id,
) -> JsonObject:
    """PATCH children by part_id; an empty array does not delete other children.

    New children have no part_id and are assigned one. Removal is explicit:
    {"parts": [{"part_id": "...", "_delete": true}]}. Number/title edits never
    select a different child. The parent problem/source identity is immutable.
    """
    if IDENTITY_FIELDS.intersection(patch):
        raise InvalidPatch("immutable_identity", "题目身份或发布状态不能通过内容 PATCH 修改")
    if "part_id" in patch or "sub_questions" in patch:
        raise InvalidPatch("invalid_content_patch", "请通过 parts 和稳定 part_id 修改小问")
    result = normalize_content(existing, id_factory=id_factory)
    rest = {key: value for key, value in patch.items() if key not in {"parts", "remove_part_ids"}}
    result = merge_object(result, rest)
    if "parts" in patch:
        edits = patch["parts"] or []
        if not isinstance(edits, list) or any(not isinstance(p, Mapping) for p in edits):
            raise InvalidPatch("invalid_parts", "小问 PATCH 必须是对象数组")
        parts = deepcopy(result["parts"])
        by_id = {part["part_id"]: part for part in iter_parts({"parts": parts})}
        seen: set[str] = set()
        for raw_edit in edits:
            edit = deepcopy(dict(raw_edit))
            part_id = edit.pop("part_id", None)
            removing = edit.pop("_delete", False)
            if not isinstance(removing, bool):
                raise InvalidPatch("invalid_parts", "_delete 必须是布尔值")
            if part_id is None:
                if removing:
                    raise InvalidPatch("part_id_required", "删除小问需要稳定 ID")
                if IDENTITY_FIELDS.intersection(edit):
                    raise InvalidPatch("immutable_identity", "不能设置小问题目身份")
                new_part = _normal_part(edit, id_factory)
                if new_part["part_id"] in by_id:
                    raise InvalidPatch("duplicate_part_id", "小问 ID 不能重复")
                parts.append(new_part)
                by_id[new_part["part_id"]] = new_part
                continue
            part_id = validate_part_id(part_id)
            if part_id in seen:
                raise InvalidPatch("duplicate_part_id", "同一 PATCH 中不能多次修改一个小问")
            seen.add(part_id)
            if part_id not in by_id:
                raise InvalidPatch("part_not_found", "小问不存在；新增小问不要指定 ID")
            if IDENTITY_FIELDS.intersection(edit):
                raise InvalidPatch("immutable_identity", "不能修改小问题目身份")
            if removing:
                if edit:
                    raise InvalidPatch("invalid_parts", "删除小问不能同时修改内容")
                parts = [part for part in parts if part["part_id"] != part_id]
                del by_id[part_id]
            else:
                updated = merge_object(by_id[part_id], edit)
                by_id[part_id].clear()
                by_id[part_id].update(updated)
        result["parts"] = parts
    if "remove_part_ids" in patch:
        remove_ids = patch["remove_part_ids"]
        if not isinstance(remove_ids, list):
            raise InvalidPatch("invalid_parts", "remove_part_ids 必须是稳定小问 ID 数组")
        remove_ids = {validate_part_id(value) for value in remove_ids}
        if remove_ids - {part["part_id"] for part in result["parts"]}:
            raise InvalidPatch("part_not_found", "要删除的小问不存在")
        result["parts"] = [part for part in result["parts"] if part["part_id"] not in remove_ids]
    if existing.get("parts_embedded_in_stem"):
        old = {part["part_id"]: part for part in iter_parts(existing)}
        new = {part["part_id"]: part for part in iter_parts(result)}
        text = result.get("stem") or ""
        for part_id, part in new.items():
            prior = old.get(part_id)
            if not prior or part.get("parts"):
                continue
            before = str(prior.get("stem") or "")
            after = str(part.get("stem") or "")
            if before != after:
                if not before or text.count(before) != 1:
                    raise InvalidPatch("embedded_content_sync_required", "小问与完整题干的对应位置不唯一，请同时核对完整题干；未覆盖内容")
                text = text.replace(before, after, 1)
                for ancestor in new.values():
                    if ancestor.get("parts") and str(ancestor.get("stem") or "").count(before) == 1:
                        ancestor["stem"] = ancestor["stem"].replace(before, after, 1)
        if any(str(part.get("stem") or "") not in text for part in iter_parts(result, leaves_only=True)):
            raise InvalidPatch("embedded_content_sync_required", "完整题干与保留小问不一致，请同时核对；未覆盖任何内容")
        result["stem"] = text
    return normalize_content(result, id_factory=id_factory)


def option_lines(options: Any) -> list[str]:
    if isinstance(options, Mapping):
        return [f"{key}. {_text(value)}" for key, value in options.items() if _text(value)]
    if isinstance(options, list):
        lines: list[str] = []
        for option in options:
            if isinstance(option, Mapping):
                label = _text(option.get("label") or option.get("key"))
                value = _text(option.get("text") or option.get("content"))
                line = f"{label}. {value}" if label and value else value or label
            else:
                line = _text(option)
            if line:
                lines.append(line)
        return lines
    return []


def flatten_content(content: Mapping[str, Any]) -> str:
    """Preserve the established subject prompt input semantics, without IDs."""
    stem = _text(content.get("stem", content.get("stem_latex")))
    title = _text(content.get("title"))
    letter = _text(content.get("letter"))
    blocks: list[str] = []
    if letter:
        blocks.append(f"({letter})")
    if title:
        blocks.append(title)
    main_lines = ([stem] if stem else []) + option_lines(content.get("options"))
    if main_lines:
        blocks.append("\n".join(main_lines))
    for part in ([] if content.get("parts_embedded_in_stem") else content.get("parts", content.get("sub_questions", []))) or []:
        if not isinstance(part, Mapping):
            continue
        number = _text(part.get("number"))
        child_stem = _text(part.get("stem", part.get("stem_latex")))
        heading = (
            f"{number}. {child_stem}"
            if number and child_stem
            else f"{number}." if number else child_stem
        )
        lines = ([heading] if heading else []) + option_lines(part.get("options"))
        if lines:
            blocks.append("\n".join(lines))
    return "\n\n".join(block for block in blocks if block)


def content_has_stem(content: Mapping[str, Any]) -> bool:
    return bool(_text(content.get("stem")) or any(
        _text(part.get("stem")) for part in content.get("parts", [])
        if isinstance(part, Mapping)
    ))
