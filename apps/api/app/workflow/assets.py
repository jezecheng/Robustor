"""Owned binary assets, safe descriptor-based reads, and validated stem images.

No anonymous filesystem path grants access. The main integrator must replace the
old broad StaticFiles mount with routes.assets.legacy_router.
"""

from __future__ import annotations

import base64
import io
import os
import re
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, UnidentifiedImageError
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask
from starlette.responses import StreamingResponse

from .. import models
from ..config import DATA_DIR
from ..models import Document, Page, Problem, ProblemImage, new_id
from .errors import WorkflowError
from .guards import ensure_problem_draft, get_visible_document, get_visible_problem
from .service import _check_manual_locks, touch_content

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@dataclass(frozen=True)
class OwnedAsset:
    asset_id: str
    document_id: str | None
    problem_id: str | None
    stored_path: str
    filename: str
    private: bool = False


def asset_url(asset_id: str) -> str:
    return f"/api/assets/{asset_id}/content"


def _authorize(session: Session, asset: OwnedAsset, *, admin: bool) -> OwnedAsset:
    if asset.private and not admin:
        raise WorkflowError(404, "asset_not_found", "资源不存在或不可见")
    if asset.problem_id:
        if admin:
            problem = session.get(Problem, asset.problem_id, populate_existing=True)
            if problem is None:
                raise WorkflowError(404, "asset_not_found", "资源归属无效")
            get_visible_document(session, problem.document_id, admin=True)
        else:
            problem = get_visible_problem(session, asset.problem_id)
        if asset.document_id and asset.document_id != problem.document_id:
            raise WorkflowError(404, "asset_not_found", "资源归属无效")
    elif asset.document_id:
        get_visible_document(session, asset.document_id, admin=admin)
    elif not admin or not asset.private:
        raise WorkflowError(404, "asset_not_found", "资源归属无效")
    if not asset.stored_path:
        raise WorkflowError(404, "asset_not_found", "资源不存在")
    return asset


def resolve_asset(session: Session, asset_id: str, *, admin: bool) -> OwnedAsset:
    tokens = asset_id.split(":")
    if len(tokens) not in {2, 3} or not _ID.fullmatch(tokens[1]):
        raise WorkflowError(404, "asset_not_found", "资源不存在")
    kind, entity_id = tokens[:2]
    variant = tokens[2] if len(tokens) == 3 else None
    asset = None
    if kind == "document" and variant == "original":
        row = session.get(Document, entity_id, populate_existing=True)
        if row:
            asset = OwnedAsset(asset_id, row.id, None, row.original_file_path or "", row.source_name or "original.pdf")
    elif kind == "page" and variant in {"original", "cleaned"}:
        row = session.get(Page, entity_id, populate_existing=True)
        if row:
            path = row.image_path if variant == "original" else row.cleaned_image_path
            asset = OwnedAsset(asset_id, row.document_id, None, path or "", f"page-{row.idx}.jpg")
    elif kind == "image" and variant is None:
        row = session.get(ProblemImage, entity_id, populate_existing=True)
        if row:
            problem = session.get(Problem, row.problem_id, populate_existing=True)
            if problem:
                asset = OwnedAsset(asset_id, problem.document_id, problem.id, row.image_path, f"image-{row.id}.png")
    elif kind == "answer" and variant is None:
        model = getattr(models, "AnswerEvidence", None)
        row = session.get(model, entity_id, populate_existing=True) if model is not None else None
        if row:
            asset = OwnedAsset(asset_id, row.document_id, row.problem_id, row.image_path,
                               row.source_name or f"answer-{row.id}.png", private=True)
    if asset is None:
        raise WorkflowError(404, "asset_not_found", "资源不存在")
    return _authorize(session, asset, admin=admin)


def _relative_path(raw: str, *, root: Path = DATA_DIR, client_path: bool = False) -> str:
    if not raw or any(value in raw for value in ("\x00", "\\", "%", "?", "#")):
        raise WorkflowError(404, "asset_not_found", "资源路径无效")
    path = Path(raw)
    if path.is_absolute():
        if client_path:
            raise WorkflowError(404, "asset_not_found", "资源路径无效")
        try:
            path = path.relative_to(root)
        except ValueError as exc:
            raise WorkflowError(404, "asset_not_found", "资源路径无效") from exc
    # Check before Path normalises away dots/repeated separators.
    parts = str(path).split("/")
    if any(part in {"", ".", ".."} for part in raw.split("/")) and not Path(raw).is_absolute():
        raise WorkflowError(404, "asset_not_found", "资源路径无效")
    if any(part in {"", ".", ".."} for part in parts):
        raise WorkflowError(404, "asset_not_found", "资源路径无效")
    return "/".join(parts)


def validated_asset_path(raw: str, *, root: Path = DATA_DIR) -> Path:
    rel = _relative_path(raw, root=root)
    path = root / rel
    try:
        resolved = path.resolve(strict=True)
        resolved.relative_to(root.resolve())
        if not resolved.is_file():
            raise ValueError
    except (OSError, ValueError) as exc:
        raise WorkflowError(404, "asset_not_found", "资源不存在或路径无效") from exc
    return path


def resolve_legacy_media(session: Session, raw_path: str, *, admin: bool) -> OwnedAsset:
    rel = _relative_path(raw_path, client_path=True)
    rel = rel if rel.startswith("media/") else f"media/{rel}"
    values = (rel, str(DATA_DIR / rel))
    assets: list[OwnedAsset] = []
    for row in session.scalars(select(Document).where(Document.original_file_path.in_(values))):
        assets.append(OwnedAsset(f"document:{row.id}:original", row.id, None, row.original_file_path, row.source_name))
    for row in session.scalars(select(Page).where(Page.image_path.in_(values))):
        assets.append(OwnedAsset(f"page:{row.id}:original", row.document_id, None, row.image_path, f"page-{row.idx}.jpg"))
    for row in session.scalars(select(Page).where(Page.cleaned_image_path.in_(values))):
        assets.append(OwnedAsset(f"page:{row.id}:cleaned", row.document_id, None, row.cleaned_image_path, f"page-{row.idx}.jpg"))
    for row in session.scalars(select(ProblemImage).where(ProblemImage.image_path.in_(values))):
        problem = session.get(Problem, row.problem_id)
        if problem:
            assets.append(OwnedAsset(f"image:{row.id}", problem.document_id, problem.id, row.image_path, f"image-{row.id}.png"))
    evidence_model = getattr(models, "AnswerEvidence", None)
    if evidence_model is not None:
        for row in session.scalars(select(evidence_model).where(evidence_model.image_path.in_(values))):
            assets.append(OwnedAsset(f"answer:{row.id}", row.document_id, row.problem_id, row.image_path,
                                     row.source_name, private=True))
    if not assets:
        # No filesystem fallback, including debug, answer sheets and crops without
        # an explicit registered owning resource.
        raise WorkflowError(404, "asset_not_found", "资源不存在或没有受控归属")
    for asset in assets:
        _authorize(session, asset, admin=admin)
    return assets[0]


def _open_asset(raw: str, root: Path = DATA_DIR):
    rel = _relative_path(raw, root=root)
    components = rel.split("/")
    directory_fd = None
    try:
        directory_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        for component in components[:-1]:
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = child
        fd = os.open(components[-1], os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory_fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            os.close(fd)
            raise OSError("not a regular file")
        return os.fdopen(fd, "rb"), info.st_size
    except OSError as exc:
        raise WorkflowError(404, "asset_not_found", "资源不存在或路径无效") from exc
    finally:
        if directory_fd is not None:
            os.close(directory_fd)


def _mime(prefix: bytes) -> str:
    if prefix.startswith(b"%PDF-"):
        return "application/pdf"
    if prefix.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if prefix.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if prefix[:4] == b"RIFF" and prefix[8:12] == b"WEBP":
        return "image/webp"
    if prefix[:6] in {b"GIF87a", b"GIF89a"}:
        return "image/gif"
    raise WorkflowError(415, "unsupported_asset_type", "资源不是受支持的 PDF 或图片")


def stream_asset(asset: OwnedAsset, *, range_header: str | None = None) -> StreamingResponse:
    from urllib.parse import quote

    handle, size = _open_asset(asset.stored_path)
    try:
        mime = _mime(handle.read(16))
        start, end = 0, size - 1
        status_code = 200
        if range_header:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header)
            if not match or not any(match.groups()):
                raise WorkflowError(416, "invalid_asset_range", "无效的字节范围")
            left, right = match.groups()
            if not left:
                length = int(right)
                if length <= 0:
                    raise WorkflowError(416, "invalid_asset_range", "无效的字节范围")
                start = max(0, size - length)
            else:
                start = int(left)
                end = min(int(right), size - 1) if right else size - 1
            if start >= size or end < start:
                raise WorkflowError(416, "invalid_asset_range", "字节范围超出资源大小")
            status_code = 206
        handle.seek(start)
        filename = Path(asset.filename).name.replace("\r", "").replace("\n", "") or "asset"
        headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                   "Accept-Ranges": "bytes", "Content-Length": str(end - start + 1),
                   "Content-Disposition": f"inline; filename*=UTF-8''{quote(filename, safe='')}"}
        if status_code == 206:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"

        def chunks():
            try:
                remaining = end - start + 1
                while remaining:
                    chunk = handle.read(min(64 * 1024, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk
            finally:
                handle.close()

        return StreamingResponse(chunks(), status_code=status_code, media_type=mime, headers=headers,
                                 background=BackgroundTask(handle.close))
    except Exception:
        handle.close()
        raise


def decode_image_data(image_data: str) -> bytes:
    if len(image_data) > (MAX_IMAGE_BYTES * 4 // 3 + 1024):
        raise WorkflowError(413, "image_too_large", "配图不能超过 10 MB")
    encoded = image_data
    if image_data.startswith("data:"):
        try:
            header, encoded = image_data.split(",", 1)
        except ValueError as exc:
            raise WorkflowError(422, "invalid_image", "无效的图片数据") from exc
        if header not in {"data:image/png;base64", "data:image/jpeg;base64", "data:image/jpg;base64", "data:image/webp;base64"}:
            raise WorkflowError(415, "unsupported_image_type", "只支持 PNG、JPEG、WebP 配图")
    try:
        return base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as exc:
        raise WorkflowError(422, "invalid_image", "无效的 Base64 图片数据") from exc


def validated_image_bytes(data: bytes) -> bytes:
    if len(data) > MAX_IMAGE_BYTES:
        raise WorkflowError(413, "image_too_large", "配图不能超过 10 MB")
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in {"PNG", "JPEG", "WEBP"}:
                raise WorkflowError(415, "unsupported_image_type", "只支持 PNG、JPEG、WebP 配图")
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise WorkflowError(413, "image_too_many_pixels", "配图像素数过大")
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            clean = image.convert("RGBA" if "A" in image.getbands() else "RGB")
            output = io.BytesIO()
            clean.save(output, format="PNG")
            return output.getvalue()
    except WorkflowError:
        raise
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise WorkflowError(422, "invalid_image", "图片内容损坏或并非真实图片") from exc


@event.listens_for(Session, "after_rollback")
def _cleanup_new_images(session: Session) -> None:
    for path in session.info.pop("workflow_new_images", []):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


@event.listens_for(Session, "after_commit")
def _retain_committed_images(session: Session) -> None:
    session.info.pop("workflow_new_images", None)


def add_problem_image(
    session: Session, problem_id: str, data: bytes, *, expected_revision: int | None,
    actor_id: str | None, caption: str = "", confirmed_locked_paths: Iterable[str] = (),
) -> ProblemImage:
    problem = ensure_problem_draft(session, problem_id, expected_revision=expected_revision)
    _check_manual_locks(problem, ("images",), False, confirmed_locked_paths)
    if len(caption) > 255:
        raise WorkflowError(422, "invalid_image_caption", "配图说明不能超过 255 个字符")
    data = validated_image_bytes(data)
    image_id = new_id()
    rel = f"media/figures/{problem.id}/{image_id}.png"
    path = DATA_DIR / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as handle:
        handle.write(data)
    session.info.setdefault("workflow_new_images", []).append(path)
    sort_orders = session.scalars(select(ProblemImage.sort_order).where(ProblemImage.problem_id == problem.id))
    image = ProblemImage(id=image_id, problem_id=problem.id, image_path=rel, caption=caption,
                         sort_order=max(sort_orders, default=-1) + 1)
    session.add(image)
    touch_content(session, problem, actor_id=actor_id)
    session.flush()
    return image


def delete_problem_image(
    session: Session, problem_id: str, image_id: str, *, expected_revision: int | None,
    actor_id: str | None, confirmed_locked_paths: Iterable[str] = (),
) -> None:
    problem = ensure_problem_draft(session, problem_id, expected_revision=expected_revision)
    _check_manual_locks(problem, ("images",), False, confirmed_locked_paths)
    image = session.get(ProblemImage, image_id)
    if image is None or image.problem_id != problem.id:
        raise WorkflowError(404, "image_not_found", "配图不存在")
    session.delete(image)
    # Retain old bytes for an explicit audited garbage-collection policy. Since
    # the owning row is gone, neither assets nor legacy media can serve them.
    touch_content(session, problem, actor_id=actor_id)
    session.flush()
