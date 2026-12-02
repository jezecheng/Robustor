import io

import pytest
from PIL import Image

from app.answers import dependencies, registry
from app.models import AiOperation, AnswerEvidence, AnswerRecognition, AnswerVerification, Job


def picture():
    output = io.BytesIO()
    Image.new("RGB", (20, 20), "white").save(output, format="PNG")
    return output.getvalue()


def upload(client, *, revision=1, key=None, **fields):
    context = client.answer_context
    values = {"problem_id": context.problem_id, "expected_revision": str(revision), **fields}
    if key:
        values["client_idempotency_key"] = key
    return client.post("/api/answers/recognize", auth=("teacher", "test"), files=[
        *[(name, (None, value)) for name, value in values.items()],
        ("files", ("answer.png", picture(), "image/png")),
    ])


def test_real_owned_route_contract_is_m0_not_placeholder(answers_client):
    schema = answers_client.app.openapi()
    assert set(schema["paths"]) == {
        "/api/answers/recognize", "/api/answers/recognitions/{recognition_id}",
        "/api/answers/recognitions/{recognition_id}/apply", "/api/answers/verify", "/api/answers/verification/skip",
    }
    recognize = schema["paths"]["/api/answers/recognize"]["post"]
    assert recognize["responses"]["202"]["content"]["application/json"]["schema"]["$ref"].endswith("/RecognitionOut")
    assert "multipart/form-data" in recognize["requestBody"]["content"]
    assert "RecognitionCreateIn" not in schema["components"]["schemas"]
    assert schema["paths"]["/api/answers/verify"]["post"]["requestBody"]["content"]["application/json"]["schema"]["$ref"].endswith("/VerifyIn")


def test_registry_installs_into_supplied_pool_without_starting_it(answers_client):
    assert set(answers_client.answer_registered) == {"answer_recognize", "answer_verify"}
    assert registry.require_dispatcher().pool_name == "analysis"
    assert answers_client.answer_queued == []


@pytest.mark.parametrize("auth,status", [(None, 401), (("student", "test"), 403)])
@pytest.mark.parametrize("path,method", [
    ("/api/answers/recognize", "post"), ("/api/answers/recognitions/unknown", "get"),
    ("/api/answers/recognitions/unknown/apply", "post"), ("/api/answers/verify", "post"),
    ("/api/answers/verification/skip", "post"),
])
def test_non_teacher_cannot_read_or_write_answer_drafts(answers_client, path, method, auth, status):
    payload = {"problem_id": answers_client.answer_context.problem_id, "expected_revision": 1}
    if path.endswith("/apply"):
        payload = {"items": [{"candidate_id": "c", "problem_id": answers_client.answer_context.problem_id, "expected_revision": 1}]}
    response = getattr(answers_client, method)(path, auth=auth, **({"json": payload} if method == "post" else {}))
    assert response.status_code == status, response.text


def test_auth_rejection_does_not_parse_teacher_image_body(answers_client, monkeypatch):
    from app.routes import answers

    async def forbidden(request):
        pytest.fail("ordinary user must be rejected before parsing/spooling image bytes")

    monkeypatch.setattr(answers, "parse_recognition_form", forbidden)
    response = answers_client.post("/api/answers/recognize", auth=("student", "test"), files=[("files", ("a.png", picture(), "image/png"))])
    assert response.status_code == 403


def test_unsynchronized_workflow_returns_409_without_synthetic_job_or_answer(answers_client, monkeypatch):
    original = dependencies.import_module

    def missing(name):
        if name.startswith("app.workflow"):
            raise ImportError("test-controlled missing owner dependency")
        return original(name)

    monkeypatch.setattr(dependencies, "import_module", missing)
    response = upload(answers_client)
    assert response.status_code == 409 and response.json()["code"] == "answer_workflow_unavailable"
    with answers_client.answer_context.factory() as session:
        assert session.query(Job).count() == 0
        assert session.query(AiOperation).count() == 0
        assert session.query(AnswerEvidence).count() == 0
        assert session.query(AnswerRecognition).count() == 0
        assert session.query(AnswerVerification).count() == 0
    assert not list(answers_client.answer_context.data_dir.glob("private/answers/**/*.*"))


def test_registry_missing_is_explicit_not_an_unrunnable_success(answers_client, real_workflow, monkeypatch):
    monkeypatch.setattr(registry, "_binding", None)
    response = upload(answers_client)
    assert response.status_code == 409 and response.json()["code"] == "answer_dispatcher_unavailable"
    with answers_client.answer_context.factory() as session:
        assert session.query(Job).count() == 0
