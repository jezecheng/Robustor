"""Teacher-only legacy region edits, with draft and content-revision guards."""

from __future__ import annotations

import math

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import Mark, ProblemImage, Region, User
from ..schemas import RegionMergeIn, RegionOut, RegionPatch
from ..workflow.audit import record_audit
from ..workflow.errors import WorkflowError
from ..workflow.guards import ensure_draft, ensure_problem_draft
from ..workflow.service import _check_manual_locks, touch_content
from .auth import require_admin

router = APIRouter(tags=["regions"], dependencies=[Depends(require_admin)])


def _get_region(session: Session, region_id: str) -> Region:
    region = session.get(Region, region_id)
    if region is None:
        raise WorkflowError(404, "region_not_found", "区域不存在")
    return region


def _touch_region(session: Session, region: Region, admin: User) -> None:
    if region.problem_id:
        problem = ensure_problem_draft(session, region.problem_id)
        _check_manual_locks(problem, ("images",), False)
        touch_content(session, problem, paths=("images",), actor_id=admin.id)
    else:
        document = ensure_draft(session, region.document_id)
        document.revision += 1
        record_audit(session, "region.patch", actor_id=admin.id, document_id=document.id,
                     revision_after=document.revision, detail={"region_id": region.id})
        session.flush()


@router.patch("/regions/{region_id}", response_model=RegionOut)
def patch_region(
    region_id: str, payload: RegionPatch, expected_revision: int | None = Query(None, ge=1),
    admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> RegionOut:
    region = _get_region(session, region_id)
    ensure_draft(session, region.document_id, expected_revision=expected_revision)
    if payload.bbox is not None:
        if len(payload.bbox) != 4 or any(not math.isfinite(value) or value < 0 or value > 1 for value in payload.bbox):
            raise WorkflowError(422, "invalid_bbox", "bbox 必须是四个 0–1 范围的有限数值")
        region.bbox = list(payload.bbox)
    if payload.block_type is not None:
        region.block_type = payload.block_type
    if payload.page_start is not None:
        region.page_start = payload.page_start
    if payload.page_end is not None:
        region.page_end = payload.page_end
    if region.page_start < 1 or region.page_end < region.page_start:
        raise WorkflowError(422, "invalid_page_range", "页码范围无效")
    _touch_region(session, region, admin)
    session.commit()
    return RegionOut.model_validate(region)


@router.post("/regions/merge", response_model=list[RegionOut])
def merge_regions(
    payload: RegionMergeIn, expected_revision: int | None = Query(None, ge=1),
    admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> list[RegionOut]:
    ids = list(dict.fromkeys(payload.region_ids))
    regions = list(session.scalars(select(Region).where(Region.id.in_(ids))))
    if len(regions) != len(ids):
        raise WorkflowError(404, "region_not_found", "存在无效的区域 ID")
    if len({region.document_id for region in regions}) != 1 or len({region.page_id for region in regions}) != 1:
        raise WorkflowError(422, "region_document_mismatch", "只能合并同一页的区域")
    ensure_draft(session, regions[0].document_id, expected_revision=expected_revision)
    if len({region.problem_id for region in regions if region.problem_id}) > 1:
        raise WorkflowError(409, "ambiguous_region_binding", "区域属于不同题目，请先按稳定题目 ID 合并")
    if any(len(region.bbox or []) != 4 for region in regions):
        raise WorkflowError(422, "invalid_bbox", "区域 bbox 数据不完整")
    survivor = min(regions, key=lambda region: (region.order_idx, region.id))
    left = min(float(region.bbox[0]) for region in regions)
    top = min(float(region.bbox[1]) for region in regions)
    right = max(float(region.bbox[0]) + float(region.bbox[2]) for region in regions)
    bottom = max(float(region.bbox[1]) + float(region.bbox[3]) for region in regions)
    survivor.bbox = [left, top, min(1.0, right) - left, min(1.0, bottom) - top]
    survivor.block_type = "stem"
    survivor.page_start = min(region.page_start for region in regions)
    survivor.page_end = max(region.page_end for region in regions)
    survivor.problem_id = next((region.problem_id for region in regions if region.problem_id), None)
    removed = [region.id for region in regions if region.id != survivor.id]
    for mark in session.scalars(select(Mark).where(Mark.region_id.in_(removed))):
        mark.region_id = survivor.id
    for image in session.scalars(select(ProblemImage).where(ProblemImage.region_id.in_(removed))):
        image.region_id = survivor.id
    for region in regions:
        if region is not survivor:
            session.delete(region)
    _touch_region(session, survivor, admin)
    session.commit()
    return [RegionOut.model_validate(survivor)]


@router.delete("/regions/{region_id}", status_code=204)
def delete_region(
    region_id: str, expected_revision: int | None = Query(None, ge=1),
    admin: User = Depends(require_admin), session: Session = Depends(get_session),
) -> None:
    region = _get_region(session, region_id)
    ensure_draft(session, region.document_id, expected_revision=expected_revision)
    for mark in session.scalars(select(Mark).where(Mark.region_id == region.id)):
        mark.region_id = None
    for image in session.scalars(select(ProblemImage).where(ProblemImage.region_id == region.id)):
        image.region_id = None
    _touch_region(session, region, admin)
    session.delete(region)
    session.commit()
