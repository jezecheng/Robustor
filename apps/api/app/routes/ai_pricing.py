"""Admin pricing configuration. Old attempts retain immutable currency/rate snapshots."""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import AiPricing
from ..observability.pricing import price_spec
from ..observability.redaction import redact_text
from ..observability.session import independent_factory
from ..schemas import AiPricingIn, AiPricingListOut, AiPricingOut
from .auth import require_admin

router = APIRouter(tags=["ai-pricing"], dependencies=[Depends(require_admin)])


@router.get("/ai-pricing", response_model=AiPricingListOut)
def get_pricing(provider_id: str | None = None, model: str | None = None, is_active: bool | None = None,
                page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=200),
                session: Session = Depends(get_session), response: Response = None):
    if response is not None:
        response.headers["Cache-Control"] = "no-store"
    query = session.query(AiPricing)
    for column, value in ((AiPricing.provider_id, provider_id), (AiPricing.model, model), (AiPricing.is_active, is_active)):
        if value is not None:
            query = query.filter(column == value)
    total = query.count()
    rows = query.order_by(AiPricing.updated_at.desc(), AiPricing.id.desc()).offset((page - 1) * size).limit(size).all()
    return {"items": rows, "total": total, "page": page, "size": size}


@router.put("/ai-pricing", response_model=AiPricingOut)
def put_pricing(body: AiPricingIn, session: Session = Depends(get_session)):
    values = body.model_dump(exclude={"expected_revision"})
    try:
        price_spec(values)  # Validate the explicit replacement-subset billing policy.
    except ValueError as exc:
        raise HTTPException(422, detail={"code": "invalid_pricing", "detail": str(exc)}) from exc
    # Numeric(20,8) must not silently round a tiny explicit price into "free".
    for name in ("input_per_million", "output_per_million", "cached_input_per_million", "reasoning_output_per_million"):
        value = values.get(name)
        if value is not None and (value >= Decimal("1000000000000") or value != value.quantize(Decimal("0.00000001"))):
            raise HTTPException(422, detail={"code": "pricing_precision", "detail": "费率须能精确存为 12 位整数、8 位小数，不会自动截断成 0"})
    values["provider_name"] = redact_text(values["provider_name"])[:128]
    with independent_factory(session)() as settings_session:
        if settings_session.get_bind().dialect.name == "sqlite":
            settings_session.connection().exec_driver_sql("BEGIN IMMEDIATE")
        row = settings_session.query(AiPricing).filter(AiPricing.provider_id == body.provider_id,
                                                       AiPricing.model == body.model,
                                                       AiPricing.currency == body.currency).with_for_update().first()
        if row is not None:
            if body.expected_revision != row.revision:
                raise HTTPException(409, detail={"code": "version_conflict", "detail": "价格配置已变化，请重新读取", "current_revision": row.revision})
            for name, value in values.items():
                setattr(row, name, value)
            row.revision += 1
        else:
            if body.expected_revision is not None:
                raise HTTPException(409, detail={"code": "version_conflict", "detail": "目标价格配置不存在，请按新配置提交"})
            row = AiPricing(**values, revision=1)
            settings_session.add(row)
        settings_session.flush()
        result = AiPricingOut.model_validate(row)
        settings_session.commit()
        return result
