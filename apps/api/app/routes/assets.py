"""Authenticated binaries; main must replace its broad /media static mount."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import User
from ..workflow.assets import resolve_asset, resolve_legacy_media, stream_asset
from .auth import get_current_user

router = APIRouter(prefix="/assets", tags=["assets"])
legacy_router = APIRouter(prefix="/media", tags=["assets"], include_in_schema=False)


@router.get("/{asset_id}/content")
def get_asset_content(
    asset_id: str, request: Request, user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    asset = resolve_asset(session, asset_id, admin=user.role == "admin")
    return stream_asset(asset, range_header=request.headers.get("range"))


@legacy_router.get("/{path:path}")
def get_legacy_media_content(
    path: str, request: Request, user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    asset = resolve_legacy_media(session, path, admin=user.role == "admin")
    return stream_asset(asset, range_header=request.headers.get("range"))
