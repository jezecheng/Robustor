"""Bounded image input and byte-for-byte private evidence storage.

No remote URLs, SVG, multi-frame images, cleanup, cropping, or re-encoding.
Filename/MIME supplied by the caller never determine a filesystem path.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import os
import re
import stat
import warnings
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from .errors import AnswerError

MAX_IMAGES = 12
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 40 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
MAX_TOTAL_PIXELS = 80_000_000
MAX_IMAGE_EDGE = 12_000
# Accommodates base64 form inputs, but bounds multipart parsing itself too.
MAX_REQUEST_BYTES = 60 * 1024 * 1024
MAX_DATA_URL_CHARS = 4 * ((MAX_IMAGE_BYTES + 2) // 3) + 64

_FORMATS = {"PNG": ("image/png", ".png"), "JPEG": ("image/jpeg", ".jpg"), "WEBP": ("image/webp", ".webp")}
_MIMES = {item[0] for item in _FORMATS.values()}
_DATA_URL = re.compile(r"\Adata:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/]*={0,2})\Z", re.IGNORECASE)
_ID = re.compile(r"\A[a-f0-9]{32}\Z")


@dataclass(frozen=True)
class SafeImage:
    data: bytes
    mime_type: str
    suffix: str
    width: int
    height: int
    sha256: str
    source_name: str


def safe_source_name(name: str) -> str:
    """Display-only filename: strip either platform's directory/control bytes."""
    name = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    return "".join(char for char in name if char.isprintable()).strip()[:255] or "answer-image"


def validate_image(data: bytes, mime_type: str, *, source_name: str = "") -> SafeImage:
    if not isinstance(data, bytes) or not data:
        raise AnswerError(422, "invalid_answer_image", "答案图片为空或格式无效")
    if len(data) > MAX_IMAGE_BYTES:
        raise AnswerError(413, "answer_image_too_large", "单张答案图片不得超过 10 MiB")
    mime = (mime_type or "").strip().lower()
    if mime not in _MIMES:
        raise AnswerError(422, "unsupported_answer_image_type", "仅支持 PNG、JPEG、WebP 答案图片")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                actual = _FORMATS.get(image.format or "")
                if actual is None or actual[0] != mime:
                    raise AnswerError(422, "answer_image_type_mismatch", "声明类型与真实答案图片格式不一致")
                width, height = image.size
                if width <= 0 or height <= 0:
                    raise AnswerError(422, "invalid_answer_image", "答案图片尺寸无效")
                if max(width, height) > MAX_IMAGE_EDGE or width * height > MAX_IMAGE_PIXELS:
                    raise AnswerError(413, "answer_image_pixels_exceeded", "答案图片尺寸或像素数超限")
                if getattr(image, "n_frames", 1) != 1:
                    raise AnswerError(422, "animated_answer_image", "请将多帧或动画图片转换为独立静态图片")
                image.verify()
            # verify checks the container; load also rejects corrupt/truncated pixels.
            with Image.open(io.BytesIO(data)) as image:
                image.load()
    except AnswerError:
        raise
    except (Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise AnswerError(413, "answer_image_pixels_exceeded", "答案图片像素数超限") from exc
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, EOFError) as exc:
        raise AnswerError(422, "invalid_answer_image", "无法解码答案图片，请检查图片是否完整") from exc
    return SafeImage(data, mime, actual[1], width, height, hashlib.sha256(data).hexdigest(), safe_source_name(source_name))


def decode_data_url(value: str, *, source_name: str = "pasted-answer") -> SafeImage:
    if not isinstance(value, str):
        raise AnswerError(422, "invalid_answer_data_url", "粘贴内容必须是图片 data URL")
    # Bound the encoded input BEFORE decoding or matching a potentially large string.
    if len(value) > MAX_DATA_URL_CHARS:
        raise AnswerError(413, "answer_image_too_large", "粘贴的答案图片超过单张大小限制")
    match = _DATA_URL.fullmatch(value.strip())
    if match is None:
        raise AnswerError(422, "invalid_answer_data_url", "仅接受 PNG、JPEG、WebP 的 base64 data URL，不读取外部链接")
    try:
        data = base64.b64decode(match.group(2), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AnswerError(422, "invalid_answer_data_url", "图片 base64 内容无效") from exc
    return validate_image(data, match.group(1), source_name=source_name)


def validate_image_batch(images: list[SafeImage]) -> None:
    if not images:
        raise AnswerError(422, "answer_images_required", "请上传或粘贴至少一张答案图片")
    if len(images) > MAX_IMAGES:
        raise AnswerError(422, "too_many_answer_images", "每次最多提交 12 张答案图片")
    if sum(len(image.data) for image in images) > MAX_TOTAL_BYTES:
        raise AnswerError(413, "answer_images_too_large", "答案图片总大小不得超过 40 MiB")
    if sum(image.width * image.height for image in images) > MAX_TOTAL_PIXELS:
        raise AnswerError(413, "answer_images_pixels_exceeded", "答案图片总像素数超限")


def _private_path(data_dir: Path, recognition_id: str, evidence_id: str, suffix: str) -> tuple[Path, str]:
    if not _ID.fullmatch(recognition_id) or not _ID.fullmatch(evidence_id) or suffix not in {item[1] for item in _FORMATS.values()}:
        raise AnswerError(422, "invalid_answer_evidence_path", "答案证据标识无效")
    root = Path(data_dir).resolve()
    path = root / "private" / "answers" / recognition_id / f"{evidence_id}{suffix}"
    # Reject symlink components even when they point elsewhere inside data_dir.
    for parent in (path, *path.parents):
        if parent == root:
            break
        if parent.is_symlink():
            raise AnswerError(409, "unsafe_answer_evidence_path", "答案证据存储路径不可用")
    if not path.resolve().is_relative_to(root / "private" / "answers"):
        raise AnswerError(409, "unsafe_answer_evidence_path", "答案证据存储路径不可用")
    return path, path.relative_to(root).as_posix()


def save_original(data_dir: Path, recognition_id: str, evidence_id: str, image: SafeImage) -> str:
    path, relative = _private_path(data_dir, recognition_id, evidence_id, image.suffix)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Exclusive creation never overwrites another recognition's or user's bytes.
    with path.open("xb") as output:
        try:
            os.fchmod(output.fileno(), 0o600)
            output.write(image.data)
            output.flush()
        except BaseException:
            # We created this exact file exclusively; never remove pre-existing bytes.
            path.unlink(missing_ok=True)
            raise
    return relative


def remove_created_original(data_dir: Path, recognition_id: str, evidence_id: str, suffix: str) -> None:
    """Rollback only the exact private file created by this request, never a tree."""
    path, _ = _private_path(data_dir, recognition_id, evidence_id, suffix)
    path.unlink(missing_ok=True)


def read_original(
    data_dir: Path, recognition_id: str, evidence_id: str, suffix: str, *, sha256: str | None = None,
) -> bytes:
    """Worker-only descriptor read of this package's recorded private original."""
    _, relative = _private_path(data_dir, recognition_id, evidence_id, suffix)
    directory_fd = None
    try:
        directory_fd = os.open(Path(data_dir).resolve(), os.O_RDONLY | os.O_DIRECTORY)
        parts = relative.split("/")
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = child
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory_fd)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_IMAGE_BYTES:
                raise AnswerError(409, "answer_evidence_unavailable", "答案原图不可用或大小已变化")
            data = handle.read(MAX_IMAGE_BYTES + 1)
    except OSError as exc:
        raise AnswerError(409, "answer_evidence_unavailable", "答案原图不存在或存储路径不可用") from exc
    finally:
        if directory_fd is not None:
            os.close(directory_fd)
    if len(data) > MAX_IMAGE_BYTES or sha256 is not None and hashlib.sha256(data).hexdigest() != sha256:
        raise AnswerError(409, "answer_evidence_changed", "答案原图内容已变化，不能使用旧证据调用模型")
    return data
