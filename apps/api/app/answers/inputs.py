"""Multipart contract and streamed request bounds for the new answers route."""

from __future__ import annotations

import re
from dataclasses import dataclass

from pydantic import ValidationError
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException
from starlette.requests import Request
from starlette.concurrency import run_in_threadpool

from ..schemas import VerifyIn
from .errors import AnswerError
from .images import (
    MAX_DATA_URL_CHARS, MAX_IMAGE_BYTES, MAX_IMAGES, MAX_REQUEST_BYTES, MAX_TOTAL_BYTES,
    SafeImage, decode_data_url, validate_image, validate_image_batch,
)

_FIELDS = {"files", "data_urls", "document_id", "problem_id", "part_id", "expected_revision", "client_idempotency_key"}
_REVISION = re.compile(r"\A[0-9]+\Z")
_STREAM_LIMIT_MESSAGE = "answer_request_too_large"


@dataclass(frozen=True)
class RecognitionInput:
    target: VerifyIn
    images: tuple[SafeImage, ...]
    client_idempotency_key: str | None = None


def validate_target(target: VerifyIn) -> None:
    if not target.document_id and not target.problem_id:
        raise AnswerError(422, "answer_target_required", "必须指定 document_id 或 problem_id")
    if target.part_id and not target.problem_id:
        raise AnswerError(422, "answer_part_requires_problem", "part_id 必须同时指定 problem_id")
    for identity in (target.document_id, target.problem_id):
        if identity is not None and (not identity.strip() or identity != identity.strip() or len(identity) > 128):
            raise AnswerError(422, "invalid_answer_target", "目标题目或试卷 ID 无效")


def bounded_request(request: Request, *, limit: int = MAX_REQUEST_BYTES, multipart: bool = False) -> Request:
    """Limit bytes as they arrive, before the multipart parser can spool files."""
    length = request.headers.get("content-length")
    if length is not None:
        if len(length) > 20 or not _REVISION.fullmatch(length):
            raise AnswerError(422, "invalid_content_length", "Content-Length 无效")
        if int(length) > limit:
            raise AnswerError(413, "answer_request_too_large", "答案图片请求总大小超限")
    receive = request.receive
    total = 0

    async def limited_receive():
        nonlocal total
        message = await receive()
        if message["type"] == "http.request":
            total += len(message.get("body", b""))
            if total > limit:
                if multipart:
                    # Older supported Starlette parsers close spooled files only
                    # on MultiPartException. Convert back to our 413 below.
                    raise MultiPartException(_STREAM_LIMIT_MESSAGE)
                raise AnswerError(413, "answer_request_too_large", "答案图片请求总大小超限")
        return message

    return Request(request.scope, receive=limited_receive)


async def parse_recognition_form(request: Request) -> RecognitionInput:
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "multipart/form-data":
        raise AnswerError(422, "answer_multipart_required", "请使用 multipart/form-data，重复 files 或 data_urls 字段")
    try:
        async with bounded_request(request, multipart=True).form(
            max_files=MAX_IMAGES, max_fields=MAX_IMAGES + 5, max_part_size=MAX_DATA_URL_CHARS,
        ) as form:
            unknown = set(form.keys()) - _FIELDS
            if unknown:
                raise AnswerError(422, "unknown_answer_input_field", "答案请求包含未支持字段", fields=sorted(unknown))
            scalar: dict[str, str | int | None] = {}
            for name in ("document_id", "problem_id", "part_id", "expected_revision", "client_idempotency_key"):
                values = form.getlist(name)
                if len(values) > 1 or values and not isinstance(values[0], str):
                    raise AnswerError(422, "invalid_answer_input_field", f"{name} 必须是单个文本字段")
                scalar[name] = values[0] if values else None
            revision = scalar.pop("expected_revision")
            if not isinstance(revision, str) or len(revision) > 16 or not _REVISION.fullmatch(revision):
                raise AnswerError(422, "invalid_expected_revision", "expected_revision 必须是正整数")
            scalar["expected_revision"] = int(revision)
            key = scalar.pop("client_idempotency_key")
            if key is not None and (not isinstance(key, str) or not key.strip() or len(key) > 128):
                raise AnswerError(422, "invalid_idempotency_key", "client_idempotency_key 必须为 1 到 128 字符")
            try:
                target = VerifyIn.model_validate(scalar)
            except ValidationError as exc:
                raise AnswerError(422, "invalid_answer_target", "目标题目、小问或 expected_revision 无效") from exc
            validate_target(target)
            files, urls = form.getlist("files"), form.getlist("data_urls")
            if len(files) + len(urls) > MAX_IMAGES:
                raise AnswerError(422, "too_many_answer_images", "每次最多提交 12 张答案图片")
            images: list[SafeImage] = []
            total_bytes = 0
            for upload in files:
                if not isinstance(upload, UploadFile):
                    raise AnswerError(422, "invalid_answer_image_field", "files 必须是图片文件")
                chunks: list[bytes] = []
                file_bytes = 0
                while chunk := await upload.read(64 * 1024):
                    file_bytes += len(chunk)
                    total_bytes += len(chunk)
                    if file_bytes > MAX_IMAGE_BYTES or total_bytes > MAX_TOTAL_BYTES:
                        raise AnswerError(413, "answer_images_too_large", "答案图片超过单张或总大小限制")
                    chunks.append(chunk)
                images.append(await run_in_threadpool(validate_image, b"".join(chunks), upload.content_type or "", source_name=upload.filename or ""))
            for url in urls:
                if not isinstance(url, str):
                    raise AnswerError(422, "invalid_answer_data_url", "data_urls 必须是图片 data URL 文本")
                image = await run_in_threadpool(decode_data_url, url)
                total_bytes += len(image.data)
                if total_bytes > MAX_TOTAL_BYTES:
                    raise AnswerError(413, "answer_images_too_large", "答案图片总大小超限")
                images.append(image)
            validate_image_batch(images)
            return RecognitionInput(target, tuple(images), key)
    except AnswerError:
        raise
    except (StarletteHTTPException, MultiPartException) as exc:
        message = getattr(exc, "detail", getattr(exc, "message", None))
        if message == _STREAM_LIMIT_MESSAGE:
            raise AnswerError(413, "answer_request_too_large", "答案图片请求总大小超限") from exc
        if isinstance(message, str) and message.startswith("Part exceeded maximum size"):
            raise AnswerError(413, "answer_image_too_large", "粘贴图片字段超过单张大小限制") from exc
        raise AnswerError(422, "invalid_answer_multipart", "答案 multipart 格式、字段数量或字段大小无效") from exc
