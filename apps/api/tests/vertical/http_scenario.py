"""Reproducible sandbox HTTP scenario; never imported by production code."""

from __future__ import annotations

import base64
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import socket
import sys
import threading
import time

import httpx

TEACHER = ("admin", "admin123")
STUDENT = ("sandbox-student", "sandbox-password")


def read_json(path):
    return json.loads(Path(path).read_text())


def fixture(scenario):
    if scenario == "real_math_week4":
        directory = Path("/private/var/folders/ms/hth0clgn7m3fjszhn71m7t600000gn/T/opencode/v3-real-paper-fixtures/math/week4")
        provenance = read_json(directory / "provenance.json")
        pdf = Path(provenance["source"]["pdf_path"]).read_bytes()
        assert hashlib.sha256(pdf).hexdigest() == provenance["source"]["sha256"]
        pages = read_json(directory / "raw_pages.json")["pages"]
        sample = next(row for row in read_json(directory / "sample_analysis.json")["samples"] if row["number"] == "10")
        assert sample["verification"]["checks"][0]["computed_y"] == sample["verification"]["checks"][0]["printed_y"]
        return pdf, pages, sample["analysis"], sample["number"], 23
    from PIL import Image

    stream = io.BytesIO()
    Image.new("RGB", (100, 100), "white").save(stream, format="PDF")
    analysis = {"answer": "2", "steps": [{"content": "1 + 1 = 2", "reason": "加法"}],
        "thinking": {"key_conditions": ["1 + 1"], "problem_type": "加法", "method": "计算", "breakthrough": "相加"},
        "knowledge": {"direct": ["加法"], "prerequisites": ["整数"]}, "methods": ["计算"],
        "mistakes": [], "difficulty": {"level": "easy", "reason": "一位数加法"}, "parts": []}
    return stream.getvalue(), [{"problems": [{"number": "1", "section": "练习", "stem": "计算 1 + 1。"}]}], analysis, "1", 1


class FakeProviderHTTP:
    def __init__(self, pages, analysis):
        self.pages, self.analysis = pages, analysis
        self.calls = []
        self.extract_images = []
        self.generated = 0
        self.expected_stem = None
        self.before_response = None
        self.lock = threading.Lock()

    def __call__(self, url, *, json: dict, headers, timeout):
        from app.exam.prompts import get_profile
        from app.answers.prompts import RECOGNITION_SYSTEM, VERIFICATION_SYSTEM

        assert url.startswith("https://sandbox-provider.invalid/")
        assert json["model"] == "sandbox-context-model" and headers["Authorization"] == "Bearer sandbox-fake-only"
        profile = get_profile("math")
        system = json["messages"][0]["content"]
        content = json["messages"][1]["content"]
        user = content[0]["text"]
        with self.lock:
            if system == RECOGNITION_SYSTEM:
                assert len(content) == 2
                response_payload = {"candidates": [{"number": "1", "answer_latex": self.analysis["answer"]}], "notes": "fake HTTP transport test only"}
                scene = "recognize"
            elif system == VERIFICATION_SYSTEM:
                import json as codec
                targets = codec.loads(user.split("\n", 1)[1])["targets"]
                response_payload = {"opinions": [{"problem_id": target["problem_id"], "part_id": target["part_id"],
                    "code": code, "outcome": "pass", "detail": "fake opinion; not production quality proof"}
                    for target in targets for code in ("correctness", "completeness", "latex", "consistency")],
                    "summary": "Fake HTTP opinion receipt"}
                scene = "verify"
            elif system == profile["extract_system"]:
                index = len(self.extract_images)
                assert index < len(self.pages)
                assert user == profile["extract_user"].substitute(page_no=index + 1, page_count=len(self.pages))
                assert len(content) == 2
                image = base64.b64decode(content[1]["image_url"]["url"].split(",", 1)[1])
                self.extract_images.append(hashlib.sha256(image).hexdigest())
                response_payload = self.pages[index]
                scene = "extract"
            else:
                assert system == profile["analysis_system"]
                assert user == profile["analysis_user"].substitute(stem=self.expected_stem)
                response_payload = deepcopy(self.analysis)
                if self.generated:
                    # Adversarial test candidate, never an asserted official answer.
                    response_payload["answer"] = "此测试候选绝不能覆盖老师锁定答案"
                    response_payload["methods"] = ["未锁字段更新测试"]
                self.generated += 1
                scene = "generate"
            self.calls.append(scene)
        if self.before_response and scene == "generate":
            self.before_response()
        import json as codec

        return httpx.Response(200, json={"id": f"sandbox-fake-response-{len(self.calls)}",
            "choices": [{"finish_reason": "stop", "message": {"content": codec.dumps(response_payload, ensure_ascii=False)}}]},
            headers={"x-request-id": f"sandbox-fake-request-{len(self.calls)}"}, request=httpx.Request("POST", url))


def wait_task(client, job_id):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        response = client.get(f"/api/tasks/{job_id}", auth=TEACHER)
        assert response.status_code == 200, response.text
        task = response.json()
        if task["status"] not in ("queued", "running", "cancel_requested"):
            return task
        time.sleep(0.03)
    raise AssertionError("Actual worker failed to reach a terminal TaskOut within 30 seconds")


def ok(response, expected=200):
    assert response.status_code == expected, response.text
    return response.json() if response.content else None


def run(scenario, report_path):
    pdf, pages, analysis, retained_number, original_count = fixture(scenario)
    fake = FakeProviderHTTP(pages, analysis)
    httpx.post = fake  # Injection exists only in this test process.

    def no_network(*args, **kwargs):
        raise AssertionError("Live network is forbidden in the vertical sandbox")

    socket.socket.connect = no_network
    socket.socket.connect_ex = no_network
    from fastapi.testclient import TestClient
    from app.main import app
    from app.db import SessionLocal
    from app.ingest.payload import data_path
    from app.models import AiUsageLog, Document, Job, JobRun, Page, Problem, Solution, UserWrongProblem

    with TestClient(app) as client:
        ok(client.post("/api/auth/users", auth=TEACHER, json={"username": STUDENT[0], "password": STUDENT[1]}))
        ok(client.post("/api/ai-providers", auth=TEACHER, json={"name": "Sandbox fake HTTP · context fixture replay",
            "base_url": "https://sandbox-provider.invalid/v1", "model": "sandbox-context-model", "api_key": "sandbox-fake-only"}), 201)
        assert client.get("/api/tasks").status_code == 401
        assert client.get("/api/tasks", auth=STUDENT).status_code == 403
        name = "sandbox-math.pdf"
        batch = ok(client.post("/api/uploads/batches", auth=TEACHER, json={"client_idempotency_key": "sandbox-upload",
            "files": [{"file_client_id": "paper", "source_name": name, "size_bytes": len(pdf)}]}), 201)
        op = batch["operation_id"]
        receipt = ok(client.post(f"/api/uploads/batches/{op}/files", auth=TEACHER, data={"file_client_id": "paper"},
            files={"file": (name, pdf, "application/pdf")}), 202)
        doc_id, ingest_id = receipt["document_id"], receipt["job_id"]
        recovered_receipt = ok(client.get(f"/api/operations/{op}", auth=TEACHER))
        assert recovered_receipt["upload_items"][0]["job_id"] == ingest_id
        ok(client.post(f"/api/uploads/batches/{op}/complete", auth=TEACHER, json={}))
        extracted = wait_task(client, ingest_id)
        assert extracted["status"] == "succeeded", extracted["error"]
        assert extracted["detail"]["extracted_problem_count"] == original_count
        assert extracted["detail"]["review_ready"] is True
        document = ok(client.get(f"/api/workflow/documents/{doc_id}", auth=TEACHER))
        assert document["publication_status"] == "draft" and document["counts"]["problem_count"] == original_count
        source_url = document["original_file_url"]
        assert client.get(source_url).status_code == 401
        assert client.get(source_url, auth=STUDENT).status_code == 404
        assert client.get(source_url, auth=TEACHER).content == pdf
        with SessionLocal() as session:
            assert data_path(session.get(Document, doc_id).original_file_path).read_bytes() == pdf
            stored_pages = session.query(Page).filter(Page.document_id == doc_id).order_by(Page.idx).all()
            assert len(stored_pages) == len(pages)
            assert fake.extract_images == [hashlib.sha256(data_path(page.cleaned_image_path).read_bytes()).hexdigest() for page in stored_pages]
        for problem in document["problems"]["items"]:
            if problem["number"] != retained_number:
                # Explicit teacher sandbox scope, not fake answers for the whole paper.
                assert client.delete(f"/api/workflow/problems/{problem['id']}", auth=TEACHER,
                                     params={"expected_revision": problem["revision"]}).status_code == 204
        document = ok(client.get(f"/api/workflow/documents/{doc_id}", auth=TEACHER))
        problem = document["problems"]["items"][0]
        pid = problem["id"]
        assert problem["number"] == retained_number
        assert client.post(f"/api/workflow/problems/{pid}/generate", auth=TEACHER,
                           json={"expected_revision": problem["revision"]}).status_code == 409
        problem = ok(client.post(f"/api/workflow/problems/{pid}/confirm-content", auth=TEACHER,
                                json={"expected_revision": problem["revision"]}))
        with SessionLocal() as session:
            fake.expected_stem = session.get(Problem, pid).stem_latex
        generated = ok(client.post(f"/api/workflow/problems/{pid}/generate", auth=TEACHER,
            json={"expected_revision": problem["revision"], "client_idempotency_key": "sandbox-generation"}), 202)
        task = wait_task(client, generated["job_id"])
        assert task["status"] == "succeeded", task["error"]
        problem = ok(client.get(f"/api/workflow/problems/{pid}", auth=TEACHER))
        assert problem["analysis"]["answer"] == analysis["answer"]
        count_before_replay = len(fake.calls)
        replay = ok(client.post(f"/api/workflow/problems/{pid}/generate", auth=TEACHER,
            json={"expected_revision": problem["revision"], "client_idempotency_key": "sandbox-generation"}), 202)
        assert replay["job_id"] == generated["job_id"] and len(fake.calls) == count_before_replay
        problem = ok(client.patch(f"/api/workflow/problems/{pid}/analysis", auth=TEACHER,
            json={"expected_revision": problem["revision"], "answer": analysis["answer"] + "（老师已独立核对）"}))
        locked_answer = problem["analysis"]["answer"]
        problem = ok(client.put(f"/api/workflow/problems/{pid}/locks", auth=TEACHER,
            json={"expected_revision": problem["revision"], "locks": {"answer": True}}))
        regenerated = ok(client.post(f"/api/workflow/problems/{pid}/generate", auth=TEACHER,
            json={"expected_revision": problem["revision"], "client_idempotency_key": "sandbox-regeneration"}), 202)
        assert wait_task(client, regenerated["job_id"])["status"] == "succeeded"
        problem = ok(client.get(f"/api/workflow/problems/{pid}", auth=TEACHER))
        assert problem["analysis"]["answer"] == locked_answer and problem["field_meta"]["answer"]["locked"]
        assert problem["analysis"]["methods"] == ["未锁字段更新测试"]
        count_before_locked = len(fake.calls)
        locked_only = client.post(f"/api/workflow/problems/{pid}/generate", auth=TEACHER,
            json={"expected_revision": problem["revision"], "update_paths": ["answer"]})
        assert locked_only.status_code == 409 and len(fake.calls) == count_before_locked
        if scenario == "controls":
            def manual_during_http():
                fresh = ok(client.get(f"/api/workflow/problems/{pid}", auth=TEACHER))
                ok(client.patch(f"/api/workflow/problems/{pid}/analysis", auth=TEACHER,
                    json={"expected_revision": fresh["revision"], "methods": ["老师在 HTTP 期间编辑"]}))
            fake.before_response = manual_during_http
            raced = ok(client.post(f"/api/workflow/problems/{pid}/generate", auth=TEACHER,
                json={"expected_revision": problem["revision"]}), 202)
            assert wait_task(client, raced["job_id"])["status"] in {"failed", "partial_failed"}
            problem = ok(client.get(f"/api/workflow/problems/{pid}", auth=TEACHER))
            assert problem["analysis"]["methods"] == ["老师在 HTTP 期间编辑"]
            assert problem["analysis"]["answer"] == locked_answer
            entered, release = threading.Event(), threading.Event()
            def wait_in_http():
                entered.set(); assert release.wait(5)
            fake.before_response = wait_in_http
            cancelled = ok(client.post(f"/api/workflow/problems/{pid}/generate", auth=TEACHER,
                json={"expected_revision": problem["revision"], "update_paths": ["steps"]}), 202)
            assert entered.wait(5)
            try:
                running = ok(client.get(f"/api/tasks/{cancelled['job_id']}", auth=TEACHER))
                time.sleep(0.25)  # Test the real periodic heartbeat during a blocked fake HTTP.
                live = ok(client.get(f"/api/tasks/{cancelled['job_id']}", auth=TEACHER))
                assert live["heartbeat_at"] != running["heartbeat_at"]
                intent = ok(client.post(f"/api/tasks/{cancelled['job_id']}/cancel", auth=TEACHER), 202)
                assert intent["status"] == "cancel_requested"
            finally:
                release.set()
            assert wait_task(client, cancelled["job_id"])["status"] == "cancelled"
            fake.before_response = None
        if scenario == "answers":
            from PIL import Image
            image = io.BytesIO(); Image.new("RGB", (24, 24), "white").save(image, format="PNG")
            recognized = ok(client.post("/api/answers/recognize", auth=TEACHER,
                data={"document_id": doc_id, "problem_id": pid, "expected_revision": str(problem["revision"]),
                      "client_idempotency_key": "sandbox-recognition"}, files={"files": ("answer.png", image.getvalue(), "image/png")}), 202)
            assert wait_task(client, recognized["job_id"])["status"] == "succeeded"
            recognized = ok(client.get(f"/api/answers/recognitions/{recognized['id']}", auth=TEACHER))
            assert ok(client.get(f"/api/workflow/problems/{pid}", auth=TEACHER))["analysis"]["answer"] == locked_answer
            evidence_url = recognized["evidence"][0]["image_url"]
            assert client.get(evidence_url, auth=TEACHER).content == image.getvalue()
            assert client.get(evidence_url, auth=STUDENT).status_code == 404
            candidate = recognized["candidates"][0]
            apply_body = {"items": [{"candidate_id": candidate["candidate_id"], "problem_id": pid, "expected_revision": problem["revision"]}]}
            assert client.post(f"/api/answers/recognitions/{recognized['id']}/apply", auth=TEACHER, json=apply_body).status_code == 409
            ok(client.post(f"/api/answers/recognitions/{recognized['id']}/apply", auth=TEACHER,
                json={**apply_body, "confirmed_locked_paths": ["answer"]}))
            problem = ok(client.get(f"/api/workflow/problems/{pid}", auth=TEACHER))
            assert problem["field_meta"]["answer"]["locked"] and problem["analysis"]["answer"] == analysis["answer"]
            document = ok(client.get(f"/api/workflow/documents/{doc_id}", auth=TEACHER))
            verification = ok(client.post("/api/answers/verify", auth=TEACHER,
                json={"document_id": doc_id, "expected_revision": document["revision"]}), 202)
            assert wait_task(client, verification["job_id"])["status"] == "succeeded"
            problem = ok(client.get(f"/api/workflow/problems/{pid}", auth=TEACHER))
            assert problem["verification"]["id"] == verification["id"] and problem["verification"]["problem_id"] is None
            assert problem["verification_status"] == "passed"
            problem = ok(client.patch(f"/api/workflow/problems/{pid}/analysis", auth=TEACHER,
                json={"expected_revision": problem["revision"], "steps": [{"content": "老师再次核对 1 + 1 = 2", "reason": "人工复核"}]}))
            assert problem["verification"]["is_stale"] and problem["verification_status"] == "not_requested"
            document = ok(client.get(f"/api/workflow/documents/{doc_id}", auth=TEACHER))
            before_skip = len(fake.calls)
            skipped = ok(client.post("/api/answers/verification/skip", auth=TEACHER,
                json={"document_id": doc_id, "expected_revision": document["revision"], "reason": "explicit teacher decision"}))
            assert skipped["status"] == "skipped" and len(fake.calls) == before_skip
            assert ok(client.get(f"/api/workflow/problems/{pid}", auth=TEACHER))["verification"]["id"] == skipped["id"]
        document = ok(client.get(f"/api/workflow/documents/{doc_id}", auth=TEACHER))
        assert document["capabilities"]["can_publish"] is True
        published = ok(client.post(f"/api/workflow/documents/{doc_id}/publish", auth=TEACHER,
            json={"expected_revision": document["revision"], "confirm_final_answers": True}))
        assert published["publication_status"] == "published"
        assert ok(client.get("/api/problems", auth=STUDENT))["total"] == 1
        assert client.get(source_url, auth=STUDENT).content == pdf
        for path, body in (("analysis", {"answer": "forbidden"}), ("content", {"stem": "forbidden"})):
            assert client.patch(f"/api/workflow/problems/{pid}/{path}", auth=TEACHER,
                json={"expected_revision": published["problems"]["items"][0]["revision"], **body}).status_code == 409
        assert client.post(f"/api/workflow/problems/{pid}/generate", auth=TEACHER,
            json={"expected_revision": published["problems"]["items"][0]["revision"]}).status_code == 409
        wrong = ok(client.post("/api/user/wrong-problems", auth=STUDENT, json={"problem_id": pid, "note": "保留学生私人笔记"}))
        withdrawn = ok(client.post(f"/api/workflow/documents/{doc_id}/withdraw", auth=TEACHER,
            json={"expected_revision": published["revision"], "reason": "sandbox withdrawal check"}))
        assert withdrawn["publication_status"] == "draft" and withdrawn["problems"]["items"][0]["id"] == pid
        assert client.get(f"/api/problems/{pid}", auth=STUDENT).status_code == 404
        assert client.get(source_url, auth=STUDENT).status_code == 404
        assert client.post("/api/export/preview", auth=STUDENT, json={"problem_ids": [pid]}).status_code == 404
        user_items = ok(client.get("/api/user/wrong-problems", auth=STUDENT))
        assert user_items[0]["note"] == "保留学生私人笔记"
        assert user_items[0]["problem"]["available"] is False
        requests = ok(client.get("/api/ai-usage/requests", auth=TEACHER, params={"operation_id": generated["operation_id"]}))
        assert requests["total"] == 1
        request = requests["items"][0]
        assert request["business_status"] == "succeeded" and request["application_status"] == "applied"
        assert request["total_tokens"] is None and request["estimated_cost"] is None
        events = ok(client.get(f"/api/tasks/{generated['job_id']}/events", auth=TEACHER,
                               params={"include_descendants": True, "after_id": 0}))
        assert events["next_seq"] is None and any(row["event_type"] == "finished" for row in events["items"])
        assert client.get(f"/api/ai-usage/requests/{request['id']}/debug.zip", auth=STUDENT).status_code == 403
        assert client.get(f"/api/ai-usage/requests/{request['id']}/debug.zip", auth=TEACHER).status_code == 200
        assert wait_task(client, ingest_id)["detail"]["extracted_problem_count"] == original_count
        with SessionLocal() as session:
            assert session.query(Problem).filter(Problem.document_id == doc_id).count() == original_count
            assert session.query(UserWrongProblem).one().id == wrong["id"]
            assert session.query(AiUsageLog).count() == len(fake.calls)
            assert all(row.usage_known is False and row.estimated_cost is None for row in session.query(AiUsageLog))
            assert session.query(Solution).filter(Solution.problem_id == pid, Solution.kind == "analysis").count() == 1
            report = {"scenario": scenario, "original_pages_extracted": len(pages), "original_questions_extracted": original_count,
                "published_retained_questions": 1, "retained_number": retained_number, "production_provider_http_calls": 0,
                "simulated_provider_http_attempts": session.query(AiUsageLog).count(), "actual_job_runs": session.query(JobRun).count(),
                "unknown_tokens_and_cost_remained_null": True, "lock_protected": True, "withdraw_preserved_user_note": True,
                "source_sha256_verified": True, "scope": "complete PDF extraction; teacher retained one independently analysed sandbox question"}
            if scenario == "controls":
                report.update(mid_call_manual_version_protected=True, cancel_acknowledged_after_http=True)
            if scenario == "answers":
                report["recognition_verify_skip_http_closed"] = True
    Path(report_path).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2])
