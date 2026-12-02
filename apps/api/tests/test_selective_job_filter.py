import json

from app.db import SessionLocal
from app.models import Job


def test_selective_list_does_not_duplicate_ingest_before_document_creation(client, admin_auth):
    with SessionLocal() as session:
        ingest_job = Job(
            document_id="",
            job_kind="ingest",
            stage="extract",
            status="running",
            progress=0.7,
            detail_json=json.dumps({"type": "ingest", "source_name": "英语月考.pdf"}),
        )
        legacy_job = Job(
            document_id="",
            job_kind="",
            stage="extract",
            status="running",
            progress=0.7,
            detail_json=json.dumps({"type": "extract", "source_name": "旧版任务.pdf"}),
        )
        session.add_all([ingest_job, legacy_job])
        session.commit()
        ingest_id, legacy_id = ingest_job.id, legacy_job.id

    try:
        response = client.get("/api/exam/selective/jobs", auth=admin_auth)
        assert response.status_code == 200, response.text
        ids = {job["id"] for job in response.json()}
        assert ingest_id not in ids
        assert legacy_id in ids
    finally:
        with SessionLocal() as session:
            for job_id in (ingest_id, legacy_id):
                job = session.get(Job, job_id)
                if job:
                    session.delete(job)
            session.commit()
