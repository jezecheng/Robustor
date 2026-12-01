from app.db import SessionLocal
from app.ingest.payload import payload_dir, save_payload
from app.models import Job


def test_cancelled_ingest_job_can_be_deleted(client):
    with SessionLocal() as session:
        job = Job(
            document_id="",
            job_kind="ingest",
            status="cancelled",
            progress=0.0,
        )
        session.add(job)
        session.commit()
        job_id = job.id

    save_payload(
        job_id,
        files=[("cancelled.pdf", b"test payload")],
        source_name="cancelled.pdf",
        subject="english",
    )

    response = client.delete(f"/api/exam/ingest/jobs/{job_id}")
    assert response.status_code == 200, response.text
    assert response.json()["success"] is True

    with SessionLocal() as session:
        assert session.get(Job, job_id) is None
    assert not payload_dir(job_id).exists()
