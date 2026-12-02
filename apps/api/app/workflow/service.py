"""Unified writes: canonical content/analysis, explicit locks, derived read models.

All functions operate on a short caller-owned transaction and only flush. The
worker must call apply_ai_candidate in a fresh Session after its model response,
not reuse the objects it read before sending the request.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from copy import deepcopy
from datetime import timezone
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from ..models import Document, Problem, ProblemTag, Solution, Tag, new_id, utcnow
from .. import models
from ..textutil import normalize_name
from .analysis import adapt_analysis_candidate, adapt_legacy_analysis_fields, analysis_tags, patch_analysis, reference_from_analysis
from .audit import record_audit
from .content import flatten_content, iter_parts, normalize_content, patch_content
from .errors import InvalidPatch, WorkflowError
from .fields import (
    AiSnapshot, CandidateMerge, canonical_path, changed_paths, default_update_paths,
    is_locked, make_snapshot, merge_ai_candidate, path_tokens, validate_ai_paths,
    effective_part_meta,
)
from .guards import ensure_problem_draft, lock_problem
from .snapshot import input_basis_for_problem


def _content(problem: Problem) -> dict[str, Any]:
    try:
        def migration_required():
            raise InvalidPatch("content_migration_required", "旧小问缺少稳定 ID，需先执行显式内容迁移")
        content = normalize_content(problem.content_json or {}, stem_latex=problem.stem_latex or "",
                                    id_factory=migration_required)
        content.setdefault("text_mode", "plain" if problem.subject == "english" else "latex")
        return content
    except InvalidPatch as exc:
        raise WorkflowError(409, "invalid_stored_content", "原题内容格式需要人工复核", reason=exc.code) from exc


def _solution_rows(session: Session, problem_id: str, kind: str) -> list[Solution]:
    for row in (*session.dirty, *session.new):
        if isinstance(row, Solution) and row.problem_id == problem_id and row.kind == kind:
            if row in session.new or session.is_modified(row):
                raise WorkflowError(409, "pending_workflow_changes", "存在未完成的解析事务，不能用新鲜读取丢弃当前修改")
    with session.no_autoflush:
        return list(session.scalars(select(Solution).where(
            Solution.problem_id == problem_id, Solution.kind == kind)
            .order_by(Solution.id).execution_options(populate_existing=True)))


def read_analysis(session: Session, problem: Problem) -> dict[str, Any]:
    """Read-only legacy adapter; no analysis means old ai/reference is a fallback."""
    rows = _solution_rows(session, problem.id, "analysis")
    if rows:
        try:
            payload = json.loads(rows[0].latex or "{}")
        except (TypeError, ValueError) as exc:
            raise WorkflowError(409, "invalid_stored_analysis", "原解析 JSON 无效，需要人工复核") from exc
        if not isinstance(payload, dict):
            raise WorkflowError(409, "invalid_stored_analysis", "原解析不是 JSON 对象，需要人工复核")
        # Unique number adaptation is only for legacy reads. Stable IDs, once
        # present, are never rematched when a teacher changes printed numbers.
        try:
            adapted, unmatched = adapt_analysis_candidate(payload, _content(problem))
        except InvalidPatch as exc:
            raise WorkflowError(409, "invalid_stored_analysis", "原解析小问格式需要人工复核", reason=exc.code) from exc
        if unmatched:
            adapted["parts"].extend(deepcopy(issue.candidate) for issue in unmatched)
        return adapted
    for kind in ("ai", "reference"):
        legacy = _solution_rows(session, problem.id, kind)
        if legacy:
            try:
                payload = json.loads(legacy[0].latex)
            except (TypeError, ValueError):
                payload = None
            if isinstance(payload, dict):
                adapted, unmatched = adapt_analysis_candidate(adapt_legacy_analysis_fields(payload), _content(problem))
                if unmatched:
                    adapted["parts"].extend(deepcopy(issue.candidate) for issue in unmatched)
                return adapted
            return {"answer": legacy[0].latex or ""}
    return {}


def _meta(problem: Problem) -> dict[str, Any]:
    meta = deepcopy(problem.field_meta_json or {})
    if not isinstance(meta, dict):
        raise WorkflowError(409, "invalid_field_metadata", "字段版本或锁元信息无效")
    fields = meta.get("fields", meta)
    if not isinstance(fields, dict):
        raise WorkflowError(409, "invalid_field_metadata", "字段版本或锁元信息无效")
    for path, entry in fields.items():
        known = path == "images" or path.startswith(("content.", "parts/")) or path.split(".")[0] in {
            "answer", "steps", "thinking", "knowledge", "methods", "mistakes", "difficulty", "confidence",
        }
        if not known:
            continue  # Preserve unrelated historical envelope information.
        if not isinstance(entry, dict):
            raise WorkflowError(409, "invalid_field_metadata", "字段版本或锁元信息无效", path=path)
        version = entry.get("version", 0)
        if isinstance(version, bool) or not isinstance(version, int) or version < 0:
            raise WorkflowError(409, "invalid_field_metadata", "字段版本无效，未覆盖任何内容", path=path)
        if "locked" in entry and not isinstance(entry["locked"], bool):
            raise WorkflowError(409, "invalid_field_metadata", "字段锁元信息无效，未覆盖任何内容", path=path)
    return meta


def _fields(meta: dict[str, Any]) -> dict[str, Any]:
    return meta["fields"] if isinstance(meta.get("fields"), dict) else meta


def _touch(
    problem: Problem, document: Document, paths: Iterable[str], *,
    source: str, actor_id: str | None, content_changed: bool = False,
    operation_id: str | None = None, call_id: str | None = None,
) -> None:
    revision = int(problem.revision or 0) + 1
    now = utcnow().replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
    meta = _meta(problem)
    fields = _fields(meta)
    versions = [entry.get("version", 0) for entry in fields.values() if isinstance(entry, dict)]
    field_revision = max(revision, max((value for value in versions if isinstance(value, int) and not isinstance(value, bool)), default=0) + 1)
    for path in paths:
        path = canonical_path(path)
        entry = deepcopy(fields.get(path) or {})
        if not isinstance(entry, dict):
            entry = {}
        entry.update(version=field_revision, source=source, actor_id=actor_id, updated_at=now,
                     source_operation_id=operation_id, source_call_id=call_id)
        entry.setdefault("locked", False)
        fields[path] = entry
    problem.field_meta_json = meta
    problem.revision = revision
    document.revision = int(document.revision or 0) + 1
    if content_changed:
        problem.content_revision = int(problem.content_revision or 0) + 1
        problem.confirmed_content_revision = None
    # Never set Problem.status or Document.publication_status here.


def _invalidate_verifications(session: Session, problem: Problem) -> None:
    model = getattr(models, "AnswerVerification", None)
    if model is not None:
        session.execute(update(model).where(or_(
            model.problem_id == problem.id,
            (model.document_id == problem.document_id) & model.problem_id.is_(None),
        )).values(is_stale=True).execution_options(synchronize_session=False))


def touch_content(
    session: Session, problem: Problem, *, paths: Iterable[str] = ("images",), actor_id: str | None = None,
) -> None:
    """For guarded image/region writes performed in this same transaction."""
    paths = tuple(paths)
    document = session.get(Document, problem.document_id)
    if document is None or document.publication_status != "draft":
        raise WorkflowError(409, "document_published", "已发布试题只读，请先整卷退回")
    _touch(problem, document, paths, source="manual", actor_id=actor_id, content_changed=True)
    _invalidate_verifications(session, problem)
    record_audit(session, "problem.content.patch", actor_id=actor_id, document_id=document.id,
                 problem_id=problem.id, revision_before=problem.revision - 1, revision_after=problem.revision,
                 detail={"paths": list(paths)})
    session.flush()


def _check_manual_locks(
    problem: Problem, paths: Iterable[str], edit_locked: bool,
    confirmed_locked_paths: Iterable[str] = (),
) -> None:
    confirmed = {canonical_path(path) for path in confirmed_locked_paths}
    locked = []
    changed = tuple(paths)
    for path, entry in _fields(_meta(problem)).items():
        if isinstance(entry, dict) and entry.get("locked") and any(is_locked(effective_part_meta({path: entry}, _content(problem)), p) for p in changed):
            if canonical_path(path) not in confirmed:
                locked.append(path)
    if locked and not edit_locked:
        raise WorkflowError(409, "locked_field_confirmation_required", "请明确确认编辑锁定字段；编辑后锁仍保留",
                            current_revision=int(problem.revision or 0), paths=locked)


def patch_problem_content(
    session: Session, problem_id: str, patch: Mapping[str, Any], *,
    expected_revision: int | None, actor_id: str | None, edit_locked: bool = False,
    confirmed_locked_paths: Iterable[str] = (),
) -> Problem:
    problem = ensure_problem_draft(session, problem_id, expected_revision=expected_revision)
    before = _content(problem)
    try:
        after = patch_content(before, patch)
    except InvalidPatch as exc:
        raise WorkflowError(422, exc.code, str(exc)) from exc
    paths = changed_paths(before, after, prefix="content.")
    _check_manual_locks(problem, paths, edit_locked, confirmed_locked_paths)
    if paths:
        problem.content_json = after
        problem.stem_latex = flatten_content(after)
        problem.stem_text = problem.stem_latex
        for key in ("section", "number"):
            if key in patch:
                setattr(problem, key, str(after.get(key) or ""))
        document = session.get(Document, problem.document_id)
        _touch(problem, document, paths, source="manual", actor_id=actor_id, content_changed=True)
        _invalidate_verifications(session, problem)
        _sync_derived(session, problem, read_analysis(session, problem))
        record_audit(session, "problem.content.patch", actor_id=actor_id, document_id=document.id,
                     problem_id=problem.id, revision_before=problem.revision - 1, revision_after=problem.revision,
                     detail={"paths": list(paths)})
        session.flush()
    return problem


def _confidence(value: Any) -> float:
    try:
        number = float(value)
        return min(1.0, max(0.0, number)) if math.isfinite(number) else 0.9
    except (TypeError, ValueError):
        return 0.9


def _save_canonical(session: Session, problem: Problem, analysis: Mapping[str, Any]) -> None:
    rows = _solution_rows(session, problem.id, "analysis")
    if len(rows) > 1:
        raise WorkflowError(409, "duplicate_canonical_analysis", "存在多个旧解析记录，需要先核对迁移，不能静默覆盖")
    row = rows[0] if rows else Solution(problem_id=problem.id, kind="analysis", ink_role="print")
    row.latex = json.dumps(dict(analysis), ensure_ascii=False)
    row.confidence = _confidence(analysis.get("confidence"))
    session.add(row)
    session.flush()


def _source_for_path(problem: Problem, path: str) -> str:
    from .fields import paths_overlap

    candidates: list[tuple[int, str]] = []
    for key, entry in _fields(_meta(problem)).items():
        if not isinstance(entry, dict):
            continue
        try:
            if paths_overlap(key, path):
                candidates.append((int(entry.get("version") or 0), str(entry.get("source") or "analysis")))
        except (InvalidPatch, TypeError, ValueError):
            continue
    return max(candidates)[1] if candidates else "analysis"


def _sync_derived(session: Session, problem: Problem, analysis: Mapping[str, Any]) -> None:
    content = _content(problem)
    answer = reference_from_analysis(analysis, content)
    references = _solution_rows(session, problem.id, "reference")
    if len(references) > 1:
        raise WorkflowError(409, "duplicate_reference_solution", "存在多个旧标准答案记录，需要先核对迁移")
    if references or answer:
        reference = references[0] if references else Solution(problem_id=problem.id, kind="reference", ink_role="print")
        reference.latex = answer
        reference.confidence = _confidence(analysis.get("confidence"))
        session.add(reference)

    wanted: dict[str, tuple[Tag, float, str]] = {}
    for derived in analysis_tags(analysis, content):
        normalized = normalize_name(derived.name)
        if not normalized:
            continue
        tag = session.scalar(select(Tag).where(Tag.type == derived.type, Tag.normalized_name == normalized))
        if tag is None:
            tag = Tag(id=new_id(), type=derived.type, name=derived.name, normalized_name=normalized,
                      subject=problem.subject, status="pending")
            session.add(tag)
            session.flush()
        prior = wanted.get(tag.id)
        source = _source_for_path(problem, derived.path)
        if prior is None:
            wanted[tag.id] = (tag, derived.weight, source)
        else:
            priority = {"manual": 3, "ocr": 2, "ai": 1}
            chosen_source = source if priority.get(source, 0) > priority.get(prior[2], 0) else prior[2]
            wanted[tag.id] = (tag, max(derived.weight, prior[1]), chosen_source)
    links = {link.tag_id: link for link in session.scalars(select(ProblemTag).where(
        ProblemTag.problem_id == problem.id).execution_options(populate_existing=True))}
    for tag_id, link in links.items():
        if tag_id not in wanted:
            session.delete(link)
    for tag_id, (_, weight, source) in wanted.items():
        link = links.get(tag_id) or ProblemTag(problem_id=problem.id, tag_id=tag_id)
        link.weight = weight
        link.source = source
        session.add(link)
    problem.analysis_status = "done" if analysis else "pending"
    fields = _fields(_meta(problem))
    sources = {entry.get("source") for path, entry in fields.items() if isinstance(entry, Mapping)
               and not path.startswith("content.") and "/content." not in path and path != "images"
               and entry.get("source") in {"manual", "ai", "ocr"}}
    problem.analysis_source = "manual" if sources.intersection({"manual", "ocr"}) else "ai" if analysis else ""
    session.flush()


def patch_problem_analysis(
    session: Session, problem_id: str, patch: Mapping[str, Any], *,
    expected_revision: int | None, actor_id: str | None, edit_locked: bool = False,
    confirmed_locked_paths: Iterable[str] = (),
) -> Problem:
    problem = ensure_problem_draft(session, problem_id, expected_revision=expected_revision)
    before = read_analysis(session, problem)
    try:
        after = patch_analysis(before, patch, _content(problem))
    except InvalidPatch as exc:
        raise WorkflowError(422, exc.code, str(exc)) from exc
    paths = changed_paths(before, after)
    _check_manual_locks(problem, paths, edit_locked, confirmed_locked_paths)
    if paths:
        document = session.get(Document, problem.document_id)
        _touch(problem, document, paths, source="manual", actor_id=actor_id)
        _save_canonical(session, problem, after)
        _sync_derived(session, problem, after)
        _invalidate_verifications(session, problem)
        record_audit(session, "problem.analysis.patch", actor_id=actor_id, document_id=document.id,
                     problem_id=problem.id, revision_before=problem.revision - 1, revision_after=problem.revision,
                     detail={"paths": list(paths)})
        problem.analyzed_at = utcnow()
        session.flush()
    return problem


def set_problem_locks(
    session: Session, problem_id: str, locks: Mapping[str, bool], *,
    expected_revision: int | None, actor_id: str | None,
) -> Problem:
    problem = ensure_problem_draft(session, problem_id, expected_revision=expected_revision)
    meta = _meta(problem)
    fields = _fields(meta)
    changed = False
    content = _content(problem)
    for raw_path, locked in locks.items():
        if not isinstance(locked, bool):
            raise WorkflowError(422, "invalid_lock", "锁值必须是布尔值")
        try:
            path = canonical_path(raw_path)
            if path_tokens(path)[0] == "parts" and path_tokens(path)[2] == "content":
                if path_tokens(path)[1] not in {p["part_id"] for p in iter_parts(content)}:
                    raise InvalidPatch("part_not_found", "锁路径的小问不存在")
            elif not path.startswith("content.") and path != "images":
                validate_ai_paths([path], content)
        except InvalidPatch as exc:
            raise WorkflowError(422, exc.code, str(exc)) from exc
        entry = deepcopy(fields.get(path) or {})
        if not isinstance(entry, dict):
            entry = {}
        if bool(entry.get("locked", False)) != locked:
            entry.update(locked=locked, locked_at=utcnow().replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z") if locked else None,
                         locked_by=actor_id if locked else None)
            entry.setdefault("version", 0)
            fields[path] = entry
            changed = True
    if changed:
        problem.field_meta_json = meta
        problem.revision = int(problem.revision or 0) + 1
        document = session.get(Document, problem.document_id)
        document.revision = int(document.revision or 0) + 1
        record_audit(session, "problem.locks.patch", actor_id=actor_id, document_id=document.id,
                     problem_id=problem.id, revision_before=problem.revision - 1, revision_after=problem.revision,
                     detail={"locks": dict(locks)})
        session.flush()
    return problem


def build_ai_snapshot(
    session: Session, problem_id: str, update_paths: Iterable[str] | None = None, *,
    input_basis: Mapping[str, Any] | None = None,
) -> AiSnapshot:
    """Queue-time snapshot under the document lock, before creating the Job."""
    problem = ensure_problem_draft(session, problem_id)
    document = session.get(Document, problem.document_id)
    content = _content(problem)
    try:
        paths = validate_ai_paths(default_update_paths(content) if update_paths is None else update_paths, content)
    except InvalidPatch as exc:
        raise WorkflowError(422, exc.code, str(exc)) from exc
    return make_snapshot(problem_id=problem.id, document_id=problem.document_id,
                         content_revision=int(problem.content_revision or 0), field_meta=problem.field_meta_json,
                         update_paths=paths, document_revision=int(document.revision or 0),
                         input_basis=input_basis_for_problem(session, problem, content, input_basis))


def apply_ai_candidate(
    session: Session, problem_id: str, payload: Mapping[str, Any],
    snapshot: AiSnapshot | Mapping[str, Any], update_paths: Iterable[str], *,
    source: str = "ai", actor_id: str | None = None,
    operation_id: str | None = None, call_id: str | None = None, job_id: str | None = None,
) -> CandidateMerge:
    """Fresh-read, lock/version-aware application. No force or implicit publish.

    Return applied/skipped/conflicts even when the document was published or the
    content became stale. Retain the original response in the worker's candidate
    audit, especially when unmatched_parts/conflicts are nonempty.
    """
    if source not in {"ai", "ocr"}:
        raise WorkflowError(422, "invalid_candidate_source", "自动候选来源必须是 ai 或 ocr")
    problem, document = lock_problem(session, problem_id, include_deleted=True)
    _meta(problem)  # Invalid current versions/locks are never treated as zero/unlocked.
    before = read_analysis(session, problem)
    try:
        result = merge_ai_candidate(before, payload, content=_content(problem), snapshot=snapshot,
                                    field_meta=problem.field_meta_json,
                                    content_revision=int(problem.content_revision or 0),
                                    publication_status=document.publication_status,
                                    problem_id=problem.id, document_id=problem.document_id,
                                    update_paths=update_paths,
                                    deleted=bool(problem.deleted_at or problem.merged_into_id))
    except InvalidPatch as exc:
        raise WorkflowError(422, exc.code, str(exc)) from exc
    if result.applied:
        _touch(problem, document, result.applied, source=source, actor_id=actor_id,
               operation_id=operation_id, call_id=call_id)
        _save_canonical(session, problem, result.value)
        _sync_derived(session, problem, result.value)
        _invalidate_verifications(session, problem)
        record_audit(session, "problem.candidate.apply", actor_id=actor_id, document_id=document.id,
                     problem_id=problem.id, revision_before=problem.revision - 1, revision_after=problem.revision,
                     operation_id=operation_id, job_id=job_id,
                     detail={"source": source, "applied": list(result.applied),
                             "call_id": call_id,
                             "skipped": [issue.as_dict() for issue in result.skipped],
                             "conflicts": [issue.as_dict() for issue in result.conflicts],
                             "unmatched_part_count": len(result.unmatched_parts)})
        problem.analyzed_at = utcnow()
        session.flush()
    return result


def sync_derived(session: Session, problem_id: str) -> Problem:
    """Derive only from the persisted canonical JSON; never accepts a replacement."""
    problem = ensure_problem_draft(session, problem_id)
    _sync_derived(session, problem, read_analysis(session, problem))
    return problem
