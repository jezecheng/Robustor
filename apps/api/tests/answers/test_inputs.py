import asyncio
import base64
import io

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from PIL import Image

from app.answers.errors import AnswerError
from app.answers.inputs import bounded_request, parse_recognition_form, validate_target
from app.schemas import VerifyIn


def picture():
    output = io.BytesIO()
    Image.new("RGB", (20, 20), "white").save(output, format="PNG")
    return output.getvalue()


@pytest.fixture
def parser_client():
    """Parser-only harness, NOT a claim that production /answers is connected."""
    app = FastAPI()

    @app.exception_handler(AnswerError)
    async def error_handler(request, error):
        return JSONResponse(error.as_dict(), status_code=error.status_code)

    @app.post("/parse")
    async def parse(request: Request):
        value = await parse_recognition_form(request)
        return {"target": value.target.model_dump(mode="json"), "count": len(value.images),
                "key": value.client_idempotency_key, "names": [image.source_name for image in value.images]}

    with TestClient(app) as client:
        yield client


def fields(**kwargs):
    return [("expected_revision", (None, "1")), ("problem_id", (None, "p1")),
            *[(key, (None, value)) for key, value in kwargs.items()]]


def test_multipart_multiple_files_and_pasted_data_url(parser_client):
    data = picture()
    response = parser_client.post("/parse", files=[
        *fields(document_id="d1", part_id="part-a", client_idempotency_key="request-1"),
        ("files", ("answer-one.png", data, "image/png")),
        ("files", ("answer-two.png", data, "image/png")),
        ("data_urls", (None, "data:image/png;base64," + base64.b64encode(data).decode())),
    ])
    assert response.status_code == 200, response.text
    assert response.json()["count"] == 3
    assert response.json()["target"] == {"expected_revision": 1, "document_id": "d1", "problem_id": "p1", "part_id": "part-a"}
    assert response.json()["names"] == ["answer-one.png", "answer-two.png", "pasted-answer"]


def test_data_url_only_is_supported(parser_client):
    response = parser_client.post("/parse", files=[*fields(),
        ("data_urls", (None, "data:image/png;base64," + base64.b64encode(picture()).decode())),
    ])
    assert response.status_code == 200 and response.json()["count"] == 1


@pytest.mark.parametrize("files,code", [
    (fields(), "answer_images_required"),
    ([*fields(force="true")], "unknown_answer_input_field"),
    ([*fields(), ("expected_revision", (None, "1"))], "invalid_answer_input_field"),
    ([("expected_revision", (None, "1")), ("part_id", (None, "part-a"))], "answer_target_required"),
    ([("expected_revision", (None, "1")), ("document_id", (None, "d1")), ("part_id", (None, "part-a"))], "answer_part_requires_problem"),
    ([*fields(), ("data_urls", (None, "http://internal.invalid/private"))], "invalid_answer_data_url"),
    ([*fields(), ("files", (None, "not an uploaded file"))], "invalid_answer_image_field"),
    ([*fields(), ("files", ("fake.png", b"<svg/>", "image/png"))], "invalid_answer_image"),
])
def test_invalid_multipart_inputs(parser_client, files, code):
    response = parser_client.post("/parse", files=files)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == code


@pytest.mark.parametrize("revision", ["", "true", "1.0", "+1", "-1", "0", "１２", "9" * 40])
def test_revision_is_real_positive_integer(parser_client, revision):
    response = parser_client.post("/parse", files=[("expected_revision", (None, revision)), ("problem_id", (None, "p1"))])
    assert response.status_code == 422


def test_too_many_images_before_decode(parser_client):
    response = parser_client.post("/parse", files=[*fields(), *[("data_urls", (None, "not decoded")) for _ in range(13)]])
    assert response.status_code == 422 and response.json()["code"] == "too_many_answer_images"


def test_json_not_a_silently_different_shared_dto(parser_client):
    response = parser_client.post("/parse", json={"expected_revision": 1, "problem_id": "p1", "data_urls": []})
    assert response.status_code == 422 and response.json()["code"] == "answer_multipart_required"


def request_scope(headers=()):
    return {"type": "http", "method": "POST", "path": "/", "headers": list(headers)}


def test_content_length_limit_before_reading_body():
    async def receive():
        pytest.fail("oversized Content-Length must be rejected before reading")

    with pytest.raises(AnswerError) as caught:
        bounded_request(Request(request_scope([(b"content-length", b"21")]), receive=receive), limit=20)
    assert caught.value.status_code == 413


def test_chunked_and_false_content_length_still_bounded():
    async def run():
        messages = iter([{"type": "http.request", "body": b"x" * 10, "more_body": True},
                         {"type": "http.request", "body": b"x" * 11, "more_body": False}])

        async def receive():
            return next(messages)

        request = bounded_request(Request(request_scope([(b"content-length", b"1")]), receive=receive), limit=20)
        with pytest.raises(AnswerError) as caught:
            await request.body()
        assert caught.value.status_code == 413

    asyncio.run(run())


def test_multipart_stream_overflow_converts_to_413(monkeypatch):
    from app.answers import inputs
    original = inputs.bounded_request
    monkeypatch.setattr(inputs, "bounded_request", lambda request, **kwargs: original(request, limit=80, **kwargs))

    async def run():
        chunks = iter([b"--boundary\r\nContent-Disposition: form-data; name=\"files\"; filename=\"a.png\"\r\n",
                       b"Content-Type: image/png\r\n\r\n" + picture() + b"\r\n--boundary--\r\n"])

        async def receive():
            return {"type": "http.request", "body": next(chunks), "more_body": True}

        request = Request(request_scope([(b"content-type", b"multipart/form-data; boundary=boundary")]), receive=receive)
        with pytest.raises(AnswerError) as caught:
            await parse_recognition_form(request)
        assert caught.value.status_code == 413

    asyncio.run(run())


def test_target_schema_reused_without_shared_contract_modification():
    validate_target(VerifyIn(expected_revision=1, document_id="d1"))
    validate_target(VerifyIn(expected_revision=1, problem_id="p1", part_id="part-a"))
    with pytest.raises(AnswerError):
        validate_target(VerifyIn(expected_revision=1, problem_id=" p1 "))
