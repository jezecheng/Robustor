"""Shared-schema workbench projections. Physical storage paths never leave here."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AnswerVerification, Document, Job, Page, Problem, ProblemImage, ProblemTag, Tag
from ..schemas import (
    AnalysisPayloadOut, PublishBlockerOut, VerificationOut, WorkflowCapabilitiesOut,
    WorkflowCountsOut, WorkflowDocumentOut, WorkflowImageOut, WorkflowPageOut,
    WorkflowProblemListOut, WorkflowProblemOut,
)
from ..tasks.state import execution_status
from ..textutil import normalize_name
from .analysis import analysis_tags, missing_answer_paths, reference_from_analysis
from .assets import asset_url
from .fields import candidate_update_paths, default_update_paths, field_version
from .guards import active_problem_ids, active_write_jobs, is_retained
from .lifecycle import publish_readiness, retained_problems
from .service import _content, _meta, read_analysis
from .content import iter_parts


def image_out(image: ProblemImage) -> WorkflowImageOut:
    asset_id = f"image:{image.id}"
    return WorkflowImageOut(id=image.id, problem_id=image.problem_id, region_id=image.region_id,
                            asset_id=asset_id, image_url=asset_url(asset_id), caption=image.caption or "",
                            sort_order=image.sort_order)


def _analysis_out(analysis: dict[str, Any], content: dict[str, Any]) -> AnalysisPayloadOut | None:
    if not analysis:
        return None
    value = deepcopy(analysis)
    known = {part["part_id"] for part in iter_parts(content)}
    unresolved = [part for part in value.get("parts", []) or [] if part.get("part_id") not in known]
    value["parts"] = [part for part in value.get("parts", []) or [] if part.get("part_id") in known]
    if unresolved:
        value["unmatched_parts"] = unresolved
    if content.get("parts"):
        value["answer"] = reference_from_analysis(value, content)
    return AnalysisPayloadOut.model_validate(value)


def canonical_tag_rows(session: Session, problem: Problem):
    """Names come from canonical strings when present; vocabulary is not an edit."""
    names = {(tag.type, normalize_name(tag.name)): tag.name
             for tag in analysis_tags(read_analysis(session, problem), _content(problem))}
    rows = session.execute(select(ProblemTag, Tag).join(Tag, Tag.id == ProblemTag.tag_id)
                           .where(ProblemTag.problem_id == problem.id).order_by(Tag.type, Tag.name)).all()
    return [dict(id=tag.id, type=tag.type, name=names.get((tag.type, tag.normalized_name), tag.name),
                 source=link.source, weight=link.weight) for link, tag in rows]


def _verification_out(session: Session, problem: Problem) -> VerificationOut | None:
    from ..answers.service import latest_verification_for_problem

    return latest_verification_for_problem(session, problem.id)


def problem_out(session: Session, problem: Problem, document: Document | None = None) -> WorkflowProblemOut:
    document = document or session.get(Document, problem.document_id)
    content = _content(problem)
    analysis = read_analysis(session, problem)
    active = problem.id in active_problem_ids(session, problem.document_id)
    editable = bool(document.publication_status == "draft" and is_retained(problem))
    confirmed = problem.confirmed_content_revision == problem.content_revision
    available, _, _ = candidate_update_paths(content, problem.field_meta_json, default_update_paths(content))
    verification = _verification_out(session, problem)
    meta = _meta(problem)
    meta = meta.get("fields", meta)
    return WorkflowProblemOut(
        id=problem.id, document_id=problem.document_id, subject=problem.subject,
        section=problem.section, number=problem.number, source_key=problem.source_key,
        order_index=problem.order_index, publication_status=document.publication_status,
        revision=problem.revision, content_revision=problem.content_revision,
        confirmed_content_revision=problem.confirmed_content_revision, content=content,
        analysis=_analysis_out(analysis, content), field_meta={key: value for key, value in meta.items() if isinstance(value, dict)},
        images=[image_out(image) for image in session.scalars(select(ProblemImage).where(
            ProblemImage.problem_id == problem.id).order_by(ProblemImage.sort_order, ProblemImage.id))],
        reference_answer=reference_from_analysis(analysis, content) or None,
        tags=canonical_tag_rows(session, problem), content_confirmed=confirmed,
        answer_complete=not missing_answer_paths(analysis, content),
        verification=verification,
        verification_status=verification.status if verification and not verification.is_stale and verification.part_id is None else "not_requested",
        capabilities=WorkflowCapabilitiesOut(can_edit=editable, can_confirm_content=editable,
                                              can_generate=editable and confirmed and bool(available) and not active,
                                              can_manage_images=editable),
        deleted_at=problem.deleted_at, deleted_by=problem.deleted_by, merged_into_id=problem.merged_into_id,
        created_at=problem.created_at, updated_at=problem.updated_at,
    )


def _blockers_out(rows) -> list[PublishBlockerOut]:
    result: list[PublishBlockerOut] = []
    for row in rows:
        if row.get("paths"):
            for path in row["paths"]:
                result.append(PublishBlockerOut(code=row["code"], detail=row["detail"], problem_id=row.get("problem_id"),
                                               part_id=path.split("/")[1] if path.startswith("parts/") else None, path=path))
        elif row.get("job_ids"):
            result.extend(PublishBlockerOut(code=row["code"], detail=row["detail"], job_id=job_id) for job_id in row["job_ids"])
        else:
            result.append(PublishBlockerOut.model_validate(row))
    return result


def extraction_ready(session: Session, document: Document, problems: list[Problem]) -> bool:
    if not problems:
        return False
    if document.source_ingest_job_id:
        source = session.get(Job, document.source_ingest_job_id)
        return bool(source and execution_status(source.status) in {"succeeded", "partial_failed"})
    if any(job.job_kind in {"extract", "import", "ingest", ""} for job in active_write_jobs(session, document.id)):
        return False
    pages = list(session.scalars(select(Page).where(Page.document_id == document.id)))
    return not pages or all(page.status == "ready" for page in pages)


def document_out(
    session: Session, document: Document, *, detail: bool = True, problem_page: int = 1, problem_size: int = 200,
) -> WorkflowDocumentOut:
    readiness = publish_readiness(session, document)
    problems = retained_problems(session, document.id)
    active = active_write_jobs(session, document.id)
    editable = document.publication_status == "draft"
    pages = []
    if detail:
        for page in session.scalars(select(Page).where(Page.document_id == document.id).order_by(Page.idx, Page.id)):
            image_id = f"page:{page.id}:original" if page.image_path else None
            cleaned_id = f"page:{page.id}:cleaned" if page.cleaned_image_path else None
            pages.append(WorkflowPageOut(id=page.id, document_id=page.document_id, idx=page.idx,
                                         image_asset_id=image_id, cleaned_image_asset_id=cleaned_id,
                                         image_url=asset_url(image_id) if image_id else None,
                                         cleaned_image_url=asset_url(cleaned_id) if cleaned_id else None,
                                         width=page.width, height=page.height, rotation=page.rotation, status=page.status))
    original_id = f"document:{document.id}:original" if document.original_file_path else None
    start = (problem_page - 1) * problem_size
    items = [problem_out(session, problem, document) for problem in problems[start:start + problem_size]] if detail else []
    has_generate_scope = any(candidate_update_paths(_content(problem), _meta(problem), default_update_paths(_content(problem)))[0]
                             for problem in problems)
    return WorkflowDocumentOut(
        id=document.id, subject=document.subject, source_name=document.source_name, page_count=document.page_count,
        publication_status=document.publication_status, revision=document.revision,
        created_by=document.created_by, created_at=document.created_at, updated_at=document.updated_at,
        published_at=document.published_at, withdrawn_at=document.withdrawn_at, import_mode=document.import_mode,
        archived_at=getattr(document, "archived_at", None), archived_by=getattr(document, "archived_by", None),
        source_ingest_job_id=document.source_ingest_job_id, original_file_asset_id=original_id,
        original_file_url=asset_url(original_id) if original_id else None,
        extraction_ready=extraction_ready(session, document, problems),
        counts=WorkflowCountsOut(problem_count=readiness.problem_count, confirmed_content_count=readiness.confirmed_count,
                                 answer_complete_count=readiness.answer_complete_count, active_task_count=len(active),
                                 deleted_problem_count=session.query(Problem).filter(
                                     Problem.document_id == document.id, Problem.deleted_at.is_not(None)).count()),
        capabilities=WorkflowCapabilitiesOut(can_edit=editable, can_confirm_content=editable,
                                              can_generate=editable and readiness.problem_count > 0
                                              and readiness.confirmed_count == readiness.problem_count and not active and has_generate_scope,
                                              can_publish=editable and readiness.can_publish,
                                              can_withdraw=not editable and not active, can_manage_images=editable),
        publish_blockers=_blockers_out(readiness.blockers), warnings=_blockers_out(readiness.warnings), pages=pages,
        problems=WorkflowProblemListOut(items=items, total=len(problems), page=problem_page, size=problem_size),
    )
