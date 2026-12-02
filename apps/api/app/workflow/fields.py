"""Pure path-level locks, version snapshots and conservative AI result merging."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from .analysis import adapt_analysis_candidate, multipart_tag_summary, reference_from_analysis
from .content import iter_parts, validate_part_id
from .errors import InvalidPatch

ANALYSIS_BLOCKS = (
    "answer", "steps", "thinking", "knowledge.direct", "knowledge.prerequisites",
    "methods", "mistakes", "difficulty",
)
_THINKING_KEYS = {"key_conditions", "problem_type", "method", "breakthrough"}
_DIFFICULTY_KEYS = {"level", "reason"}
_MISSING = object()


def path_tokens(path: str) -> tuple[str, ...]:
    if not isinstance(path, str) or not path or path != path.strip():
        raise InvalidPatch("invalid_field_path", "字段路径无效")
    tokens = tuple(path.replace("/", ".").split("."))
    if any(not token or token in {"*", ".."} for token in tokens):
        raise InvalidPatch("invalid_field_path", "字段路径不能包含空段或通配符")
    if len(tokens) >= 4 and tokens[:2] == ("content", "parts"):
        tokens = ("parts", tokens[2], "content", *tokens[3:])
    if tokens[0] == "parts":
        if len(tokens) < 3:
            raise InvalidPatch("invalid_field_path", "小问路径必须包含 part_id 和字段")
        validate_part_id(tokens[1])
    return tokens


def canonical_path(path: str) -> str:
    tokens = path_tokens(path)
    if tokens[0] == "parts":
        return f"parts/{tokens[1]}/" + ".".join(tokens[2:])
    return ".".join(tokens)


def paths_overlap(left: str, right: str) -> bool:
    a, b = path_tokens(left), path_tokens(right)
    if a == ("content", "parts") and b[0] == "parts" and b[2] == "content":
        return True
    if b == ("content", "parts") and a[0] == "parts" and a[2] == "content":
        return True
    return a[:len(b)] == b or b[:len(a)] == a


def _covers(parent: str, child: str) -> bool:
    a, b = path_tokens(parent), path_tokens(child)
    return b[:len(a)] == a


def _module_covers(parent: str, child: str) -> bool:
    """A root module lock/version also protects that module in every child.

    A child path is NOT a lock on its siblings. Aggregate dependencies are
    handled separately below so raw root summaries cannot bypass child locks.
    """
    a, b = path_tokens(parent), path_tokens(child)
    if a[0] == "parts" or b[0] != "parts":
        return False
    return b[2:][:len(a)] == a


def validate_ai_paths(paths: Iterable[str], content: Mapping[str, Any]) -> tuple[str, ...]:
    known = {part["part_id"] for part in iter_parts(content) if part.get("part_id")}
    result: list[str] = []
    for raw in paths:
        path = canonical_path(raw)
        tokens = path_tokens(path)
        if tokens[0] == "parts":
            if tokens[1] not in known:
                raise InvalidPatch("part_not_found", "生成路径必须绑定当前内容中的稳定小问 ID")
            tokens = tokens[2:]
        root = tokens[0]
        valid = root in {"answer", "steps", "methods", "mistakes", "confidence"} and len(tokens) == 1
        valid |= root == "thinking" and (len(tokens) == 1 or len(tokens) == 2 and tokens[1] in _THINKING_KEYS)
        valid |= root == "difficulty" and (len(tokens) == 1 or len(tokens) == 2 and tokens[1] in _DIFFICULTY_KEYS)
        valid |= root == "knowledge" and (len(tokens) == 1 or len(tokens) == 2 and tokens[1] in {"direct", "prerequisites"})
        if not valid:
            raise InvalidPatch("invalid_update_path", "AI 只能更新明确允许的解析字段")
        if path not in result:
            result.append(path)
    return tuple(result)


def default_update_paths(content: Mapping[str, Any]) -> tuple[str, ...]:
    paths = list(ANALYSIS_BLOCKS)
    for part in iter_parts(content):
        paths.extend(f"parts/{part['part_id']}/{path}" for path in ANALYSIS_BLOCKS)
    return tuple(paths)


def _meta_fields(meta: Mapping[str, Any] | None) -> Mapping[str, Any]:
    # Accept the frozen flat path map and old snapshots wrapped in {fields: ...}.
    meta = meta or {}
    return meta["fields"] if isinstance(meta.get("fields"), Mapping) else meta


def effective_part_meta(meta: Mapping[str, Any] | None, content: Mapping[str, Any]) -> dict[str, Any]:
    """A nested parent module protects its descendants, never its siblings.

    This is a read-only guard projection; original metadata/snapshot versions are
    not rewritten, unlocked or rebased in the canonical row.
    """
    result = deepcopy(dict(_meta_fields(meta)))
    known = {part["part_id"]: part for part in iter_parts(content)}
    for path, entry in list(_meta_fields(meta).items()):
        try:
            tokens = path_tokens(path)
        except InvalidPatch:
            continue
        if tokens[0] != "parts" or tokens[1] not in known:
            continue
        for child in iter_parts(known[tokens[1]]):
            target = f"parts/{child['part_id']}/" + ".".join(tokens[2:])
            current = result.get(target, {})
            inherited_version = entry.get("version", 0) if isinstance(entry, Mapping) else entry
            own_version = current.get("version", 0) if isinstance(current, Mapping) else current
            version = max(inherited_version, own_version)
            if isinstance(entry, Mapping) or isinstance(current, Mapping):
                value = deepcopy(dict(current)) if isinstance(current, Mapping) else {}
                value.update(version=version, locked=bool((entry.get("locked") if isinstance(entry, Mapping) else False)
                                                         or (current.get("locked") if isinstance(current, Mapping) else False)))
                result[target] = value
            else:
                result[target] = version
    return result


def _dependencies(content: Mapping[str, Any], path: str) -> list[str]:
    tokens = path_tokens(path)
    if tokens[0] == "parts":
        parent = next((part for part in iter_parts(content) if part["part_id"] == tokens[1]), {})
        children, module = iter_parts(parent), ".".join(tokens[2:])
    else:
        children, module = iter_parts(content), path
    return [f"parts/{child['part_id']}/{module}" for child in children]


def field_version(meta: Mapping[str, Any] | None, path: str) -> int:
    versions = [0]
    for key, entry in _meta_fields(meta).items():
        try:
            if not paths_overlap(key, path) and not _module_covers(key, path):
                continue
        except InvalidPatch:
            continue  # Unrecognised historical metadata is retained, not trusted.
        value = entry.get("version", 0) if isinstance(entry, Mapping) else entry
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            versions.append(value)
    return max(versions)


def is_locked(meta: Mapping[str, Any] | None, path: str) -> bool:
    for key, entry in _meta_fields(meta).items():
        if not isinstance(entry, Mapping) or not entry.get("locked", False):
            continue
        try:
            if paths_overlap(key, path) or _module_covers(key, path):
                return True
        except InvalidPatch:
            continue
    return False


def unlocked_update_paths(meta: Mapping[str, Any] | None, paths: Iterable[str]) -> tuple[str, ...]:
    """A nested lock does not unnecessarily disable unrelated siblings."""
    result: list[str] = []
    for path in paths:
        tokens = path_tokens(path)
        prefix = f"parts/{tokens[1]}/" if tokens[0] == "parts" else ""
        field_tokens = tokens[2:] if prefix else tokens
        root = field_tokens[0]
        children = (
            sorted(_THINKING_KEYS) if root == "thinking" and len(field_tokens) == 1 else
            sorted(_DIFFICULTY_KEYS) if root == "difficulty" and len(field_tokens) == 1 else
            ["direct", "prerequisites"] if root == "knowledge" and len(field_tokens) == 1 else None
        )
        candidates = [f"{prefix}{root}.{child}" for child in children] if children else [canonical_path(path)]
        for candidate in candidates:
            if not is_locked(meta, candidate) and candidate not in result:
                result.append(candidate)
    return tuple(result)


def candidate_update_paths(
    content: Mapping[str, Any], meta: Mapping[str, Any] | None, paths: Iterable[str],
    snapshot: AiSnapshot | None = None,
) -> tuple[tuple[str, ...], tuple[PathIssue, ...], tuple[PathIssue, ...]]:
    """Actual applicable scopes, before paying for a full original prompt.

    Raw multipart summaries/overviews cannot bypass protected child dependencies.
    Filtering these here also prevents a charge when every actual child scope is
    locked but its derived root summary happens to be unlocked.
    """
    available: list[str] = []
    skipped: list[PathIssue] = []
    conflicts: list[PathIssue] = []
    meta = effective_part_meta(meta, content)
    snapshot_meta = effective_part_meta(snapshot.field_versions, content) if snapshot else {}
    requested = tuple(paths)
    expanded = unlocked_update_paths({}, requested)
    for path in expanded:
        if is_locked(meta, path):
            skipped.append(PathIssue(path, "field_locked"))
            continue
        if snapshot and not any(_covers(scope, path) for scope in snapshot.update_paths):
            conflicts.append(PathIssue(path, "not_in_snapshot"))
            continue
        if snapshot and field_version(meta, path) != field_version(snapshot_meta, path):
            conflicts.append(PathIssue(path, "field_version_conflict"))
            continue
        children = _dependencies(content, path)
        if children:
            if path == "answer" or path.endswith("/answer"):
                skipped.append(PathIssue(path, "derived_multipart_summary"))
                continue
            if any(is_locked(meta, child) for child in children):
                skipped.append(PathIssue(path, "aggregate_dependency_locked"))
                continue
            if snapshot and any(field_version(meta, child) != field_version(snapshot_meta, child) for child in children):
                conflicts.append(PathIssue(path, "aggregate_dependency_conflict"))
                continue
        available.append(path)
    return tuple(available), tuple(skipped), tuple(conflicts)


@dataclass(frozen=True)
class AiSnapshot:
    problem_id: str
    document_id: str
    content_revision: int
    update_paths: tuple[str, ...]
    field_versions: dict[str, int] = field(default_factory=dict)
    document_revision: int | None = None
    input_basis: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"problem_id": self.problem_id, "document_id": self.document_id,
                "content_revision": self.content_revision, "update_paths": list(self.update_paths),
                "field_versions": dict(self.field_versions), "document_revision": self.document_revision,
                "input_basis": deepcopy(self.input_basis)}

    @classmethod
    def from_value(cls, value: AiSnapshot | Mapping[str, Any]) -> AiSnapshot:
        if isinstance(value, cls):
            return value
        try:
            revision = value["content_revision"]
            versions = dict(value["field_versions"])
            paths = tuple(canonical_path(path) for path in value["update_paths"])
            basis = value.get("input_basis") or {}
            if not isinstance(basis, Mapping):
                raise ValueError
            if not isinstance(revision, int) or isinstance(revision, bool) or revision < 0:
                raise ValueError
            if any(not isinstance(version, int) or isinstance(version, bool) or version < 0
                   for version in versions.values()):
                raise ValueError
            return cls(problem_id=str(value["problem_id"]), document_id=str(value["document_id"]),
                       content_revision=revision, update_paths=paths, field_versions=versions,
                       document_revision=value.get("document_revision"),
                       input_basis=deepcopy(dict(basis)))
        except (KeyError, TypeError, ValueError) as exc:
            raise InvalidPatch("invalid_ai_snapshot", "AI 结果缺少可靠的排队版本快照") from exc


def make_snapshot(
    *, problem_id: str, document_id: str, content_revision: int,
    field_meta: Mapping[str, Any] | None, update_paths: Iterable[str],
    document_revision: int | None = None, input_basis: Mapping[str, Any] | None = None,
) -> AiSnapshot:
    paths = tuple(canonical_path(path) for path in update_paths)
    # Store actual metadata versions, not aggregate parent versions: otherwise an
    # edit to thinking.method would incorrectly conflict with its other siblings.
    versions: dict[str, int] = {}
    for path, entry in _meta_fields(field_meta).items():
        try:
            if path.startswith("parts/") or any(paths_overlap(path, allowed) or _module_covers(path, allowed) or _module_covers(allowed, path)
                   for allowed in paths):
                version = entry.get("version", 0) if isinstance(entry, Mapping) else entry
                if isinstance(version, int) and not isinstance(version, bool) and version >= 0:
                    versions[canonical_path(path)] = version
        except InvalidPatch:
            continue
    return AiSnapshot(problem_id, document_id, content_revision, paths, versions,
                      document_revision, deepcopy(dict(input_basis or {})))


def _leaf_values(data: Mapping[str, Any], prefix: str = "", *, include_part_number: bool = False) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for key, value in data.items():
        if key == "part_id" or key == "number" and prefix.startswith("parts/") and not include_part_number:
            continue
        path = f"{prefix}{key}"
        if key == "parts" and not prefix:
            for part in value or []:
                if isinstance(part, Mapping) and part.get("part_id"):
                    values.update(_leaf_values(part, f"parts/{part['part_id']}/", include_part_number=include_part_number))
        elif isinstance(value, Mapping) and value:
            values.update(_leaf_values(value, f"{path}.", include_part_number=include_part_number))
        else:
            values[path] = deepcopy(value)
    return values


def changed_paths(before: Mapping[str, Any], after: Mapping[str, Any], *, prefix: str = "") -> tuple[str, ...]:
    old = _leaf_values(before, include_part_number=True)
    new = _leaf_values(after, include_part_number=True)
    changed = [canonical_path(f"{prefix}{path}") for path in sorted(old.keys() | new.keys())
               if old.get(path, _MISSING) != new.get(path, _MISSING)]
    # A content child add/remove/reorder changes the structure even when it has no
    # text yet. This is a content revision, not a printed-number rewrite.
    old_ids = [p.get("part_id") for p in before.get("parts", []) or [] if isinstance(p, Mapping)]
    new_ids = [p.get("part_id") for p in after.get("parts", []) or [] if isinstance(p, Mapping)]
    if old_ids != new_ids:
        changed.append("content.parts" if prefix == "content." else "parts_structure")
    return tuple(dict.fromkeys(changed))


def _read_path(data: Mapping[str, Any], path: str) -> Any:
    tokens = path_tokens(path)
    current: Any = data
    if tokens[0] == "parts":
        current = next((p for p in data.get("parts", []) or []
                        if isinstance(p, Mapping) and p.get("part_id") == tokens[1]), {})
        tokens = tokens[2:]
    for token in tokens:
        if not isinstance(current, Mapping) or token not in current:
            return _MISSING
        current = current[token]
    return current


def _write_path(data: dict[str, Any], path: str, value: Any, content: Mapping[str, Any]) -> None:
    tokens = path_tokens(path)
    current = data
    if tokens[0] == "parts":
        parts = data.setdefault("parts", [])
        part = next((p for p in parts if isinstance(p, dict) and p.get("part_id") == tokens[1]), None)
        if part is None:
            child = next(p for p in iter_parts(content) if p["part_id"] == tokens[1])
            part = {"part_id": tokens[1], "number": str(child.get("number") or "")}
            parts.append(part)
        current = part
        tokens = tokens[2:]
    for token in tokens[:-1]:
        if not isinstance(current.get(token), dict):
            current[token] = {}
        current = current[token]
    current[tokens[-1]] = deepcopy(value)


@dataclass(frozen=True)
class PathIssue:
    path: str
    code: str
    detail: str = ""

    def as_dict(self) -> dict[str, str]:
        return {"path": self.path, "code": self.code, "detail": self.detail}


@dataclass(frozen=True)
class CandidateMerge:
    value: dict[str, Any]
    applied: tuple[str, ...] = ()
    skipped: tuple[PathIssue, ...] = ()
    conflicts: tuple[PathIssue, ...] = ()
    unmatched_parts: tuple[dict[str, Any], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {"applied": list(self.applied), "skipped": [item.as_dict() for item in self.skipped],
                "conflicts": [item.as_dict() for item in self.conflicts],
                "unmatched_parts": deepcopy(list(self.unmatched_parts))}


def merge_ai_candidate(
    existing: Mapping[str, Any], payload: Mapping[str, Any], *,
    content: Mapping[str, Any], snapshot: AiSnapshot | Mapping[str, Any],
    field_meta: Mapping[str, Any] | None, content_revision: int,
    publication_status: str, problem_id: str, document_id: str,
    update_paths: Iterable[str], deleted: bool = False,
) -> CandidateMerge:
    """No force option exists. Every accepted path has a queue-time input basis."""
    snap = AiSnapshot.from_value(snapshot)
    requested = tuple(canonical_path(path) for path in update_paths)
    current = deepcopy(dict(existing))
    field_meta = effective_part_meta(field_meta, content)
    snapshot_meta = effective_part_meta(snap.field_versions, content)
    global_code = (
        "problem_deleted" if deleted else
        "document_published" if publication_status != "draft" else
        "snapshot_identity_mismatch" if (snap.problem_id, snap.document_id) != (problem_id, document_id) else
        "content_revision_conflict" if snap.content_revision != content_revision else None
    )
    if global_code:
        return CandidateMerge(current, conflicts=tuple(PathIssue(path, global_code) for path in requested))
    allowed = validate_ai_paths(requested, content)
    adapted, unmatched = adapt_analysis_candidate(payload, content)
    values = _leaf_values(adapted)
    applied: list[str] = []
    skipped: list[PathIssue] = []
    conflicts: list[PathIssue] = []
    for raw_path, value in values.items():
        path = canonical_path(raw_path)
        try:
            validate_ai_paths([path], content)
        except InvalidPatch:
            skipped.append(PathIssue(path, "unsupported_candidate_field"))
            continue
        if not any(_covers(scope, path) for scope in allowed):
            skipped.append(PathIssue(path, "outside_update_paths"))
            continue
        if not any(_covers(scope, path) for scope in snap.update_paths):
            conflicts.append(PathIssue(path, "not_in_snapshot"))
            continue
        dependencies = _dependencies(content, path)
        if dependencies and (path == "answer" or path.endswith("/answer")):
            # The original prompt's multipart summary may contain hallucinated
            # replacements for a locked child. Never save that raw summary.
            skipped.append(PathIssue(path, "derived_multipart_summary"))
            continue
        if is_locked(field_meta, path):
            skipped.append(PathIssue(path, "field_locked"))
            continue
        if dependencies:
            if any(is_locked(field_meta, child) for child in dependencies):
                skipped.append(PathIssue(path, "aggregate_dependency_locked"))
                continue
            if any(field_version(field_meta, child) != field_version(snapshot_meta, child)
                   for child in dependencies):
                conflicts.append(PathIssue(path, "aggregate_dependency_conflict"))
                continue
        if field_version(field_meta, path) != field_version(snapshot_meta, path):
            conflicts.append(PathIssue(path, "field_version_conflict"))
            continue
        if _read_path(current, path) == value:
            skipped.append(PathIssue(path, "unchanged"))
            continue
        _write_path(current, path, value, content)
        applied.append(path)
    if any(path.startswith("parts/") and path.endswith("/answer") for path in applied):
        for parent in iter_parts(content):
            if parent.get("parts"):
                summary = reference_from_analysis(current, parent)
                path = f"parts/{parent['part_id']}/answer"
                if _read_path(current, path) != summary:
                    _write_path(current, path, summary, content)
                    applied.append(path)
        summary = reference_from_analysis(current, content)
        if current.get("answer") != summary:
            current["answer"] = summary
            applied.append("answer")
    for aggregate in ("knowledge.direct", "knowledge.prerequisites", "methods"):
        if content.get("parts") and any(path == aggregate or path.endswith(f"/{aggregate}") for path in applied):
            baseline = adapted if aggregate in applied else existing
            summary = multipart_tag_summary(current, baseline, content, aggregate)
            if _read_path(current, aggregate) != summary:
                _write_path(current, aggregate, summary, content)
                if aggregate not in applied:
                    applied.append(aggregate)
    for scope in allowed:
        if not any(_covers(scope, path) for path in values):
            skipped.append(PathIssue(scope, "candidate_field_missing"))
    return CandidateMerge(current, tuple(applied), tuple(skipped), tuple(conflicts),
                          tuple(issue.as_dict() for issue in unmatched))
