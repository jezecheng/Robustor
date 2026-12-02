from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

from app.ingest.payload import read_payload
from app.ingest.uploads import create_batch, receive_file
from app.models import AiOperation, Document, Job
from app.schemas import UploadBatchCreateIn

AUTH = ("teacher", "test")


def _batch(client, files):
    response = client.post("/api/uploads/batches", auth=AUTH, json={"client_idempotency_key": "upload-click", "files": files})
    assert response.status_code == 201, response.text
    return response.json()["operation_id"]


def test_three_pdfs_three_documents_permanent_sources_and_dedup(uploads_api, pdf_bytes):
    client, factory, root, dispatched = uploads_api
    files = [{"file_client_id": f"file-{i}", "source_name": f"{subject}.pdf", "size_bytes": len(pdf_bytes)} for i, subject in enumerate(("math", "physics", "english"))]
    operation_id = _batch(client, files)
    responses = []
    for entry, subject in zip(files, ("math", "physics", "english")):
        response = client.post(f"/api/uploads/batches/{operation_id}/files", auth=AUTH, data={"file_client_id": entry["file_client_id"], "subject": subject}, files={"file": (entry["source_name"], pdf_bytes, "application/pdf")})
        assert response.status_code == 202, response.text
        responses.append(response.json())
    assert len({entry["document_id"] for entry in responses}) == 3
    assert len({entry["job_id"] for entry in responses}) == 3
    assert len(dispatched) == 3
    with factory() as session:
        assert session.query(AiOperation).count() == 1
        assert session.query(Document).count() == session.query(Job).count() == 3
        for entry, subject in zip(responses, ("math", "physics", "english")):
            document = session.get(Document, entry["document_id"])
            assert document.publication_status == "draft"
            assert document.subject == subject
            assert (root / document.original_file_path).read_bytes() == pdf_bytes
            assert not document.original_file_path.startswith("media/")
            assert document.source_ingest_job_id == entry["job_id"]
            meta, payload = read_payload(entry["job_id"])
            assert meta["document_id"] == document.id
            assert payload[0]["data"] == pdf_bytes
    # An already accepted client identity reuses its receipt even if the retry
    # body's bytes are empty; it does not rewrite source or enqueue work again.
    repeated = client.post(f"/api/uploads/batches/{operation_id}/files", auth=AUTH, data={"file_client_id": "file-0"}, files={"file": ("math.pdf", b"", "application/pdf")})
    assert repeated.status_code == 202
    assert repeated.json()["reused"] is True
    assert repeated.json()["document_id"] == responses[0]["document_id"]
    assert len(dispatched) == 3
    settled = client.post(f"/api/uploads/batches/{operation_id}/complete", auth=AUTH, json={"failed_file_client_ids": ["file-0"]})
    assert settled.status_code == 200
    assert settled.json()["submission_complete"]
    assert settled.json()["accepted_count"] == 3
    assert settled.json()["failed_count"] == 0
    assert settled.json()["status"] == "queued"  # HTTP settled, AI not finished.


def test_failure_receipt_retry_only_failed_file(uploads_api, pdf_bytes):
    client, factory, root, dispatched = uploads_api
    operation_id = _batch(client, [{"file_client_id": "good", "source_name": "good.pdf"}, {"file_client_id": "bad", "source_name": "bad.pdf"}])
    good = client.post(f"/api/uploads/batches/{operation_id}/files", auth=AUTH, data={"file_client_id": "good", "subject": "math"}, files={"file": ("good.pdf", pdf_bytes)})
    assert good.status_code == 202
    bad = client.post(f"/api/uploads/batches/{operation_id}/files", auth=AUTH, data={"file_client_id": "bad"}, files={"file": ("bad.pdf", b"not a PDF")})
    assert bad.status_code == 422
    assert bad.json()["code"] == "invalid_pdf"
    complete = client.post(f"/api/uploads/batches/{operation_id}/complete", auth=AUTH, json={"failed_file_client_ids": ["bad"]})
    assert complete.json()["accepted_count"] == complete.json()["failed_count"] == 1
    completed_at = complete.json()["submission_completed_at"]
    retry = client.post(f"/api/uploads/batches/{operation_id}/files", auth=AUTH, data={"file_client_id": "bad", "subject": "physics"}, files={"file": ("bad.pdf", pdf_bytes)})
    assert retry.status_code == 202
    receipt = client.get(f"/api/uploads/batches/{operation_id}", auth=AUTH)
    assert receipt.json()["accepted_count"] == 2
    assert receipt.json()["failed_count"] == 0
    assert receipt.json()["submission_completed_at"] == completed_at
    assert len(dispatched) == 2
    with factory() as session:
        assert session.query(Document).count() == 2


def test_submission_missing_files_are_failed_and_completion_idempotent(uploads_api):
    client, factory, root, dispatched = uploads_api
    operation_id = _batch(client, [{"file_client_id": "missing", "source_name": "missing.pdf"}])
    first = client.post(f"/api/uploads/batches/{operation_id}/complete", auth=AUTH, json={})
    second = client.post(f"/api/uploads/batches/{operation_id}/complete", auth=AUTH, json={})
    assert first.json() == second.json()
    assert first.json()["failed_count"] == 1
    assert first.json()["status"] == "failed"
    assert not dispatched


def test_admin_required_and_manifest_identity_guard(uploads_api, pdf_bytes):
    client, factory, root, dispatched = uploads_api
    request = {"client_idempotency_key": "id"}
    assert client.post("/api/uploads/batches", json=request).status_code == 401
    assert client.post("/api/uploads/batches", auth=("student", "test"), json=request).status_code == 403
    operation_id = _batch(client, [{"file_client_id": "one", "source_name": "one.pdf"}])
    mismatch = client.post(f"/api/uploads/batches/{operation_id}/files", auth=AUTH, data={"file_client_id": "one"}, files={"file": ("different.pdf", pdf_bytes)})
    assert mismatch.status_code == 409
    assert not dispatched
    unknown = client.post(f"/api/uploads/batches/{operation_id}/files", auth=AUTH, data={"file_client_id": "other"}, files={"file": ("one.pdf", pdf_bytes)})
    assert unknown.status_code == 422
    assert client.get(f"/api/uploads/batches/{operation_id}").status_code == 401
    assert client.get(f"/api/uploads/batches/{operation_id}", auth=("student", "test")).status_code == 403


def test_atomic_same_file_racing_requests_make_one_document(uploads_api, pdf_bytes):
    client, factory, root, dispatched = uploads_api
    operation_id = _batch(client, [{"file_client_id": "one", "source_name": "one.pdf"}])
    barrier = threading.Barrier(4)

    def receive():
        barrier.wait()
        with factory() as session:
            return receive_file(session, operation_id, "teacher", file_client_id="one", name="one.pdf", content=pdf_bytes, subject="math")

    with ThreadPoolExecutor(max_workers=4) as pool:
        receipts = list(pool.map(lambda _: receive(), range(4)))
    assert len({item.document_id for item in receipts}) == 1
    assert sum(not item.reused for item in receipts) == 1
    assert len(dispatched) == 1
    with factory() as session:
        assert session.query(Document).count() == session.query(Job).count() == 1


def test_source_failure_creates_no_job_and_no_dispatch(uploads_api, pdf_bytes, monkeypatch):
    from app.ingest import uploads

    client, factory, root, dispatched = uploads_api
    operation_id = _batch(client, [{"file_client_id": "one", "source_name": "one.pdf"}])

    def unavailable(*args, **kwargs):
        raise OSError("private path / secrets must not reach the response")

    monkeypatch.setattr(uploads, "save_source", unavailable)
    response = client.post(f"/api/uploads/batches/{operation_id}/files", auth=AUTH, data={"file_client_id": "one"}, files={"file": ("one.pdf", pdf_bytes)})
    assert response.status_code == 503
    assert "secrets" not in response.text
    assert not dispatched
    with factory() as session:
        assert session.query(Document).count() == session.query(Job).count() == 0


def test_batch_click_idempotency_is_durable(uploads_api):
    client, factory, root, dispatched = uploads_api
    files = [{"file_client_id": "one", "source_name": "one.pdf"}]
    assert _batch(client, files) == _batch(client, files)
    conflict = client.post("/api/uploads/batches", auth=AUTH, json={"client_idempotency_key": "upload-click", "files": []})
    assert conflict.status_code == 409
    with factory() as session:
        assert session.query(AiOperation).count() == 1
