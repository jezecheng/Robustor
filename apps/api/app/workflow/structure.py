"""Draft structural edits retain IDs, user references, notes and source answers."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Document, Problem, ProblemImage, Region, new_id, utcnow
from .audit import record_audit
from .content import flatten_content, iter_parts, new_part_id, normalize_content
from .errors import InvalidPatch, WorkflowError
from .guards import check_revision, ensure_draft, ensure_problem_draft
from .lifecycle import retained_problems
from .service import _check_manual_locks, _content, _invalidate_verifications, _sync_derived, _touch, read_analysis


def soft_delete_problem(
    session: Session, problem_id: str, *, expected_revision: int | None,
    actor_id: str | None,
) -> Problem:
    problem = ensure_problem_draft(session, problem_id, expected_revision=expected_revision)
    document = session.get(Document, problem.document_id)
    before = problem.revision
    problem.deleted_at = utcnow()
    problem.deleted_by = actor_id
    problem.revision = int(problem.revision or 0) + 1
    document.revision = int(document.revision or 0) + 1
    _invalidate_verifications(session, problem)
    record_audit(session, "problem.delete", actor_id=actor_id, document_id=document.id, problem_id=problem.id,
                 revision_before=before, revision_after=problem.revision,
                 detail={"soft_delete": True, "user_references_preserved": True})
    session.flush()
    return problem


def merge_problems(
    session: Session, source_id: str, target_id: str, *, expected_revision: int | None,
    actor_id: str | None, confirmed_locked_paths: Iterable[str] = (),
) -> Problem:
    """Content-only merge, never destructive answer/user-item concatenation.

    The source canonical answers remain on the soft-deleted source ID. The target
    receives source content/images and an explicit source-ID review warning; its
    confirmation becomes invalid. Source part IDs remain stable when transferred.
    """
    if source_id == target_id:
        raise WorkflowError(422, "self_merge", "不能合并题目到自身")
    target = ensure_problem_draft(session, target_id)
    source = ensure_problem_draft(session, source_id)
    if source.document_id != target.document_id:
        raise WorkflowError(422, "problem_document_mismatch", "只能合并同一份草稿试卷中的题目")
    document = session.get(Document, target.document_id)
    check_revision(document, expected_revision)
    _check_manual_locks(target, ("content.stem", "content.parts", "images"), False, confirmed_locked_paths)
    _check_manual_locks(source, ("content.stem", "content.parts", "images"), False, confirmed_locked_paths)
    before = _content(target)
    addition = _content(source)
    if {part["part_id"] for part in before["parts"]}.intersection(part["part_id"] for part in addition["parts"]):
        raise WorkflowError(409, "part_id_collision", "两题有相同小问 ID，需先人工核对，未合并任何内容")
    after = deepcopy(before)
    main_addition = deepcopy(addition)
    main_addition["parts"] = []
    after["stem"] = "\n\n".join(value for value in (str(before.get("stem") or "").strip(),
                                                     flatten_content(main_addition)) if value)
    after["parts"].extend(deepcopy(addition["parts"]))
    after["merged_source_ids"] = list(dict.fromkeys([*(after.get("merged_source_ids") or []), source.id]))
    target.content_json = after
    target.stem_latex = flatten_content(after)
    target.stem_text = target.stem_latex
    _touch(target, document, ("content.stem", "content.parts", "images"),
           source="manual", actor_id=actor_id, content_changed=True)
    _invalidate_verifications(session, target)
    target_images = list(session.scalars(select(ProblemImage).where(ProblemImage.problem_id == target.id)))
    next_sort = max((image.sort_order for image in target_images), default=-1) + 1
    for offset, image in enumerate(session.scalars(select(ProblemImage).where(ProblemImage.problem_id == source.id)
                                                  .order_by(ProblemImage.sort_order, ProblemImage.id))):
        image.problem_id = target.id
        image.sort_order = next_sort + offset
    for region in session.scalars(select(Region).where(Region.problem_id == source.id)):
        region.problem_id = target.id
    source.deleted_at = utcnow()
    source.deleted_by = actor_id
    source.merged_into_id = target.id
    source.revision = int(source.revision or 0) + 1
    _invalidate_verifications(session, source)
    # Do not delete or rewrite source Solution/ProblemTag/Review/UserWrongProblem.
    session.flush()
    _sync_derived(session, target, read_analysis(session, target))
    record_audit(session, "problem.merge", actor_id=actor_id, document_id=document.id, problem_id=target.id,
                 revision_after=target.revision,
                 detail={"source_id": source.id, "target_id": target.id,
                         "source_answers_preserved_on_problem_id": source.id,
                         "answers_require_review": True, "user_references_preserved": True})
    session.flush()
    return target


def add_problem_parts(
    session: Session, problem_id: str, parts: Iterable[Mapping[str, Any]], *,
    expected_revision: int | None, actor_id: str | None,
    confirmed_locked_paths: Iterable[str] = (),
) -> Problem:
    """Append new sub-questions, assigning fresh part IDs. Existing parts are untouched.

    Existing children keep their part_id, number, content, answers and locks. New
    children never collide with an existing ID; analysis for existing parts is left
    exactly as-is (only the new content versions bump, invalidating confirmation).
    """
    additions = [dict(part) for part in parts]
    if not additions:
        raise WorkflowError(422, "empty_parts", "新增小问列表不能为空")
    problem = ensure_problem_draft(session, problem_id, expected_revision=expected_revision)
    document = session.get(Document, problem.document_id)
    _check_manual_locks(problem, ("content.parts",), False, confirmed_locked_paths)
    before = _content(problem)
    existing_ids = {part["part_id"] for part in iter_parts(before)}
    after = deepcopy(before)
    appended: list[str] = []
    for raw in additions:
        if raw.get("part_id") is not None:
            raise WorkflowError(422, "part_id_not_allowed", "新增小问不能指定 part_id，服务端自动分配")
        payload = {key: value for key, value in raw.items() if value is not None}
        part_id = new_part_id()
        while part_id in existing_ids:
            part_id = new_part_id()
        payload["part_id"] = part_id
        existing_ids.add(part_id)
        after.setdefault("parts", []).append(payload)
        appended.append(part_id)
    try:
        after = normalize_content(after)
    except InvalidPatch as exc:
        raise WorkflowError(422, exc.code, str(exc)) from exc
    problem.content_json = after
    problem.stem_latex = flatten_content(after)
    problem.stem_text = problem.stem_latex
    _touch(problem, document, ("content.parts",), source="manual", actor_id=actor_id, content_changed=True)
    _invalidate_verifications(session, problem)
    _sync_derived(session, problem, read_analysis(session, problem))
    record_audit(session, "problem.parts.add", actor_id=actor_id, document_id=document.id, problem_id=problem.id,
                 revision_before=problem.revision - 1, revision_after=problem.revision,
                 detail={"added_part_ids": appended, "existing_parts_preserved": True})
    session.flush()
    return problem


def split_problem(
    session: Session, document_id: str, problem_id: str, children: Iterable[Mapping[str, Any]], *,
    expected_revision: int | None, actor_id: str | None,
    confirmed_locked_paths: Iterable[str] = (),
) -> list[Problem]:
    """Split one compound problem into several independent ones.

    Each new problem inherits content (its selected top-level parts, plus a stem it
    either overrides or inherits from the source) but its analysis is reset: no
    answer/tags are carried over, confirmation starts unset. The source keeps its ID,
    is soft-deleted and records split_into_ids; its answers/user references are not
    destroyed. A top-level part may be moved into at most one child.
    """
    specs = [dict(child) for child in children]
    if len(specs) < 2:
        raise WorkflowError(422, "invalid_split", "拆题至少要拆成两道独立题")
    problem = ensure_problem_draft(session, problem_id, expected_revision=expected_revision)
    if problem.document_id != document_id:
        raise WorkflowError(404, "problem_not_found", "题目不属于该试卷")
    document = session.get(Document, problem.document_id)
    _check_manual_locks(problem, ("content.stem", "content.parts"), False, confirmed_locked_paths)
    content = _content(problem)
    top_parts = {part["part_id"]: part for part in content.get("parts", []) or []}
    claimed: set[str] = set()
    for spec in specs:
        part_ids = list(spec.get("part_ids") or [])
        if len(part_ids) != len(set(part_ids)):
            raise WorkflowError(422, "duplicate_split_part", "同一道新题不能重复引用一个小问")
        for part_id in part_ids:
            if part_id not in top_parts:
                raise WorkflowError(422, "part_not_found", "拆题引用的小问不存在或不是顶层小问", part_id=part_id)
            if part_id in claimed:
                raise WorkflowError(409, "part_id_collision", "一个小问只能拆到一道新题", part_id=part_id)
            claimed.add(part_id)
    base_index = problem.order_index
    existing = retained_problems(session, document.id)
    tail_index = max((item.order_index for item in existing), default=-1) + 1
    created: list[Problem] = []
    for offset, spec in enumerate(specs):
        new_problem_id = new_id()
        child_content = deepcopy(content)
        selected = list(spec.get("part_ids") or [])
        child_content["parts"] = [deepcopy(top_parts[part_id]) for part_id in selected]
        if "stem" in spec and spec["stem"] is not None:
            child_content["stem"] = spec["stem"]
        child_content.pop("merged_source_ids", None)
        child_content["split_source_id"] = problem.id
        try:
            canonical = normalize_content(child_content)
        except InvalidPatch as exc:
            raise WorkflowError(422, exc.code, str(exc)) from exc
        child = Problem(
            id=new_problem_id, document_id=document.id, subject=problem.subject,
            source_key=f"split:{problem.id}:{new_problem_id}",
            section=str(spec.get("section") if spec.get("section") is not None else problem.section or ""),
            number=str(spec.get("number") if spec.get("number") is not None else problem.number or ""),
            order_index=base_index if offset == 0 else tail_index + offset - 1,
            content_json=canonical, stem_latex=flatten_content(canonical),
            stem_text=flatten_content(canonical), status="draft", content_revision=1,
            confirmed_content_revision=None, revision=0, field_meta_json={},
        )
        session.add(child)
        # Analysis is intentionally reset: no Solution rows are copied from the source.
        _touch(child, document, ("content.stem",), source="manual", actor_id=actor_id)
        created.append(child)
    source_before = problem.revision
    problem.deleted_at = utcnow()
    problem.deleted_by = actor_id
    problem.revision = int(problem.revision or 0) + 1
    document.revision = int(document.revision or 0) + 1
    _invalidate_verifications(session, problem)
    record_audit(session, "problem.split", actor_id=actor_id, document_id=document.id, problem_id=problem.id,
                 revision_before=source_before, revision_after=problem.revision,
                 detail={"source_id": problem.id, "new_problem_ids": [child.id for child in created],
                         "analysis_reset": True, "soft_delete": True,
                         "user_references_preserved": True})
    session.flush()
    return created


def reorder_problems(
    session: Session, document_id: str, problem_ids: Iterable[str], *,
    expected_revision: int | None, actor_id: str | None,
) -> list[Problem]:
    document = ensure_draft(session, document_id, expected_revision=expected_revision)
    ids = list(problem_ids)
    if not ids or len(ids) != len(set(ids)):
        raise WorkflowError(422, "invalid_reorder", "排序 ID 列表不能为空或重复")
    problems = retained_problems(session, document.id)
    by_id = {problem.id: problem for problem in problems}
    if set(ids) - by_id.keys():
        raise WorkflowError(422, "problem_document_mismatch", "排序题目必须属于该草稿试卷且未被删除")
    ordered = [by_id[key] for key in ids] + [problem for problem in problems if problem.id not in ids]
    changed = False
    for index, problem in enumerate(ordered):
        if problem.order_index != index:
            problem.order_index = index
            problem.revision = int(problem.revision or 0) + 1
            changed = True
        # Printed number/section and content confirmation are untouched.
    if changed:
        document.revision = int(document.revision or 0) + 1
        record_audit(session, "document.problems.reorder", actor_id=actor_id, document_id=document.id,
                     revision_after=document.revision, detail={"problem_ids": [problem.id for problem in ordered]})
        session.flush()
    return ordered
