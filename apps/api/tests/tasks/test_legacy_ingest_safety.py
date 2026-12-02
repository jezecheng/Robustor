from __future__ import annotations

from app.models import Document, Job, Problem

AUTH = ("teacher", "test")


def test_single_ingest_uses_durable_upload_and_never_publishes(uploads_api, pdf_bytes):
    from app.routes.ingest import router

    client, factory, root, dispatched = uploads_api
    client.app.include_router(router, prefix="/api")
    response = client.post("/api/exam/ingest", auth=AUTH, data={"subject": "math"}, files={"file": ("test.pdf", pdf_bytes, "application/pdf")})
    assert response.status_code == 200, response.text
    job_id = response.json()["job_id"]
    with factory() as session:
        job = session.get(Job, job_id)
        document = session.get(Document, job.document_id)
        assert document.publication_status == "draft"
        assert (root / document.original_file_path).read_bytes() == pdf_bytes
        session.add(Problem(id="problem", document_id=document.id, status="draft", number="1", stem_latex="teacher edited"))
        session.commit()
    confirm = client.post(f"/api/exam/ingest/jobs/{job_id}/confirm", auth=AUTH, json={"problems": [{"page": 1, "number": "1", "section": "", "stem": "stale edit"}]})
    assert confirm.status_code == 409
    with factory() as session:
        assert session.get(Problem, "problem").stem_latex == "teacher edited"
        assert session.get(Problem, "problem").status == "draft"
        assert session.query(Document).one().publication_status == "draft"
    assert len(dispatched) == 1


def test_legacy_reads_and_writes_admin_only_and_delete_cannot_erase_history(uploads_api, pdf_bytes):
    from app.routes.ingest import router

    client, factory, root, dispatched = uploads_api
    client.app.include_router(router, prefix="/api")
    assert client.get("/api/exam/ingest/jobs").status_code == 401
    assert client.get("/api/exam/ingest/jobs", auth=("student", "test")).status_code == 403
    response = client.post("/api/exam/ingest", auth=AUTH, data={"subject": "math"}, files={"file": ("test.pdf", pdf_bytes)})
    job_id = response.json()["job_id"]
    deletion = client.delete(f"/api/exam/ingest/jobs/{job_id}?cascade=true", auth=AUTH)
    assert deletion.status_code == 409
    with factory() as session:
        assert session.get(Job, job_id)
        assert session.query(Document).count() == 1
