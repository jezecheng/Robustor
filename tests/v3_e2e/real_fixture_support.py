"""Private context-model fixtures: direct replay, never a Provider HTTP attempt.

No paper text, images, PDF paths or answers are embedded in this repository.
The loader unwraps the observed fixture envelopes; it does not repair content,
translate continuation flags, replace raw output with merged_expected, or bill it.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


@dataclass
class Paper:
    name: str
    subject: str
    directory: Path
    pdf: Path
    source_sha256: str
    raw: dict
    expected: dict
    analysis: dict
    provenance: dict
    hashes: dict

    @property
    def payloads(self):
        # English: pages[].payload. Math/Physics: pages[] is the raw payload.
        return [copy.deepcopy(page["payload"] if "payload" in page else page) for page in self.raw["pages"]]

    @property
    def page_count(self):
        return len(self.raw["pages"])

    @property
    def problems(self):
        return self.expected["extract_result"]["problems"] if self.subject == "english" else self.expected["problems"]

    @property
    def samples(self):
        key = "payload" if self.subject == "english" else "analysis"
        return [sample[key] for sample in self.analysis["samples"]]

    def verify_unchanged(self):
        assert digest(self.pdf.read_bytes()) == self.source_sha256, "Original PDF changed"
        for name, sha in self.hashes.items():
            assert digest((self.directory / name).read_bytes()) == sha, f"Private fixture changed: {name}"


def load_paper(root: Path, name: str, subject: str) -> Paper:
    directory = (root / name).resolve()
    assert directory.is_relative_to(root.resolve()), "Private fixture path escaped its root"
    names = ("raw_pages.json", "merged_expected.json", "sample_analysis.json", "provenance.json")
    values = [read_json(directory / file) for file in names]
    raw, expected, analysis, provenance = values
    source = provenance["source"]
    if subject == "english":
        assert provenance["origin"] == "context_model_visual_read"
        assert provenance["production_vlm_http_output"] is False
        # English provenance intentionally supplies only a private location hint.
        # The caller must explicitly provide its already-authorized local PDF.
        pdf_value = os.environ.get("RB_V3_REAL_ENGLISH_PDF")
        assert pdf_value, "Set RB_V3_REAL_ENGLISH_PDF to the authorized local English PDF"
        pdf = Path(pdf_value).expanduser().resolve()
        assert pdf.name == source["file_name"]
        assert raw["subject"] == expected["subject"] == analysis["subject"] == subject
        assert len(expected["extract_result"]["problems"]) == 9
        assert expected["expected_leaf_numbers"] == [str(number) for number in range(21, 68)]
    elif subject == "math":
        assert provenance["generation"]["backend_vlm_http_called"] is False
        assert raw["paper_id"] == expected["paper_id"] == provenance["paper_id"]
        pdf = Path(source["pdf_path"]).expanduser().resolve()
        assert expected["expected_original_problem_count"] == len(expected["problems"]) == 23
    elif subject == "physics":
        assert provenance["method"] == "context_model_visual_read"
        assert provenance["model_and_provider"]["production_vlm_http_provider_invoked"] is False
        pdf = Path(source["path"]).expanduser().resolve()
        assert len(expected["problems"]) == provenance["counts"]["merged_parents"] == 9
    else:
        raise AssertionError("Unsupported private fixture subject")
    assert pdf.is_file(), "Authorized source PDF is not available locally; do not fetch it"
    source_sha = source["sha256"]
    assert digest(pdf.read_bytes()) == source_sha, "Source PDF does not match provenance"
    assert len(raw["pages"]) == source.get("page_count", source.get("pages"))
    if "page_count" in raw:
        assert raw["page_count"] == len(raw["pages"])
    assert all(isinstance(payload.get("problems"), list) for payload in (page.get("payload", page) for page in raw["pages"]))
    hashes = {file: digest((directory / file).read_bytes()) for file in names}
    return Paper(name, subject, directory, pdf, source_sha, raw, expected, analysis, provenance, hashes)


def child_nodes(value):
    children = value.get("parts") if "parts" in value else value.get("sub_questions", [])
    for child in children or []:
        yield child
        yield from child_nodes(child)


def children_projection(value, *, descriptions=False):
    children = value.get("parts") if "parts" in value else value.get("sub_questions", [])
    result = []
    for child in children or []:
        row = {"number": child.get("number"), "stem": child.get("stem", ""), "options": child.get("options", [])}
        if descriptions:
            row.update(has_figure=bool(child.get("has_figure")), figure_desc=child.get("figure_desc"))
        row["children"] = children_projection(child, descriptions=descriptions)
        result.append(row)
    return result


def parent_projection(value, *, descriptions=False):
    result = {key: value.get(key) for key in ("number", "section", "title", "letter", "stem")}
    result["options"] = value.get("options", [])
    result["children"] = children_projection(value, descriptions=descriptions)
    if descriptions:
        result.update(has_figure=bool(value.get("has_figure")), figure_desc=value.get("figure_desc"))
    return result


def difference_paths(expected, actual, path=""):
    """Keep private full values in tmp; return only structural paths to pytest."""
    if type(expected) is not type(actual):
        return [path + ":type"]
    if isinstance(expected, dict):
        result = []
        for key in sorted(expected.keys() | actual.keys()):
            current = path + "/" + str(key)
            if key not in expected or key not in actual:
                result.append(current + ":missing")
            else:
                result.extend(difference_paths(expected[key], actual[key], current))
        return result
    if isinstance(expected, list):
        result = [path + f":length({len(expected)}!={len(actual)})"] if len(expected) != len(actual) else []
        for index, (left, right) in enumerate(zip(expected, actual)):
            result.extend(difference_paths(left, right, path + f"/{index}"))
        return result
    return [path] if expected != actual else []


class Replay:
    def __init__(self, paper: Paper, output: Path, patch):
        from app import config
        from app.db import SessionLocal, init_db
        from app.exam import vlm
        from app.exam.prompts import get_profile
        from app.ingest.payload import save_payload_reference, save_source
        from app.models import Document, Job, new_id

        self.paper, self.output = paper, output
        self.calls = []
        self.output.mkdir(parents=True, exist_ok=False)
        self.product_hashes = {name: digest((config.API_DIR / "app" / name).read_bytes()) for name in (
            "ingest/worker.py", "ingest/structure.py", "ingest/stages/render.py",
            "ingest/stages/clean.py", "ingest/stages/extract.py", "ingest/stages/draft.py",
        )}
        init_db()
        self.document_id, self.job_id = new_id(), new_id()
        original = save_source(self.document_id, paper.pdf.name, paper.pdf.read_bytes())
        with SessionLocal() as session:
            session.add(Document(id=self.document_id, subject=paper.subject, source_name=paper.pdf.name,
                                 original_file_path=original, source_ingest_job_id=self.job_id, publication_status="draft"))
            session.add(Job(id=self.job_id, document_id=self.document_id, job_kind="ingest", status="queued"))
            session.commit()
        save_payload_reference(self.job_id, original_file_path=original, source_name=paper.pdf.name, subject=paper.subject,
                               extra={"document_id": self.document_id, "source_job_id": self.job_id,
                                      "qa_replay": {"origin": "context_model_visual_fixture", "transport": "direct_function_mock",
                                                    "provider_http_output": False, "billing_observed": False}})
        replay = self
        payloads = paper.payloads
        profile = get_profile(paper.subject)

        class DirectReplayVLM:
            def __init__(self, *_args, **_kwargs):
                # Deliberately never construct a Provider or look up its Key.
                pass

            def complete_json(self, system, user, *, scene, images, **_kwargs):
                index = len(replay.calls)
                assert index < len(payloads), "Unexpected additional model call"
                assert system == profile["extract_system"] and scene == "exam_extract"
                assert len(images) == 1 and images[0][0] == "image/png"
                variables = {"page_no": index + 1, "page_count": len(payloads)}
                context = []
                if paper.subject == "english":
                    marker = "__QA_CONTEXT_BOUNDARY__"
                    before, after = profile["extract_user"].substitute(**variables, previous_context=marker).split(marker)
                    assert user.startswith(before) and user.endswith(after)
                    context = json.loads(user[len(before):len(user) - len(after)] if after else user[len(before):])
                    for parent in payloads[index]["problems"]:
                        if parent.get("continued"):
                            assert any(item["number"] == parent["number"] and item.get("letter") == parent.get("letter") for item in context)
                else:
                    assert user == profile["extract_user"].substitute(**variables)
                payload = vlm._parse_lenient(json.dumps(payloads[index], ensure_ascii=False))
                assert payload == payloads[index], "Production JSON parser altered the raw model payload"
                replay.calls.append({"page": index + 1, "subject": paper.subject, "image_sha256": digest(images[0][1]),
                                     "system_sha256": digest(system.encode()), "previous_context_parents": len(context)})
                return payload

        patch.setattr(vlm, "ExamVLM", DirectReplayVLM)
        self.run()

    def run(self):
        from app.db import SessionLocal
        from app.ingest.payload import read_payload
        from app.ingest.stages import run_stages
        from app.ingest.worker import _persist_extract_result
        from app.models import Job

        # Execute the real stage chain, not unbound generation/JobRun/publish
        # orchestration. Do not synthesize a successful terminal Job status.
        messages = []
        with SessionLocal() as session:
            job = session.get(Job, self.job_id)
            meta, files = read_payload(self.job_id)
            self.stages = run_stages(session=session, job=job, meta=meta, files=files,
                                     reporter=lambda message, level="info": messages.append({"level": level, "message": message}),
                                     check_cancelled=lambda: None)
            _persist_extract_result(session, self.job_id, meta)
        self.snapshot = self.read_snapshot()
        write_json(self.output / "actual.json", self.snapshot)
        write_json(self.output / "calls.json", self.calls)
        write_json(self.output / "stage-messages.json", messages)

    def read_snapshot(self):
        from app.db import SessionLocal
        from app.ingest.payload import data_path, read_meta
        from app.models import AiUsageLog, Document, Job, Page, Problem, Solution

        meta = read_meta(self.job_id)
        with SessionLocal() as session:
            document, job = session.get(Document, self.document_id), session.get(Job, self.job_id)
            rows = session.query(Problem).filter(Problem.document_id == self.document_id).order_by(Problem.order_index, Problem.id).all()
            extracted = {item["problem_id"]: item for page in meta.get("extracted_pages", []) for item in page.get("problems", [])}
            problems = []
            for row in rows:
                content = row.content_json or {}
                problems.append({"id": row.id, "source_key": row.source_key, "number": row.number, "section": row.section,
                                 "subject": row.subject, "status": row.status, "confirmed_content_revision": row.confirmed_content_revision,
                                 "stem_latex": row.stem_latex, "content": content,
                                 "has_figure": extracted.get(row.id, {}).get("has_figure", False)})
            pages = [{"id": page.id, "idx": page.idx, "original_path": page.image_path, "cleaned_path": page.cleaned_image_path,
                      "original_sha256": digest(data_path(page.image_path).read_bytes()),
                      "cleaned_sha256": digest(data_path(page.cleaned_image_path).read_bytes()) if page.cleaned_image_path else None}
                     for page in session.query(Page).filter(Page.document_id == self.document_id).order_by(Page.idx)]
            return {"stage_results": self.stages, "job_status": job.status, "job_error": job.error, "document_id": document.id,
                    "publication_status": document.publication_status, "source_sha256": digest(data_path(document.original_file_path).read_bytes()),
                    "problems": problems, "pages": pages, "meta": meta, "ai_usage_rows": session.query(AiUsageLog).count(),
                    "solution_rows": session.query(Solution).count()}

    def retry(self):
        from app.db import SessionLocal
        from app.models import Job

        with SessionLocal() as session:
            session.get(Job, self.job_id).status = "queued"
            session.commit()
        self.run()

    def verify_sources(self):
        from app import config

        self.paper.verify_unchanged()
        assert self.product_hashes == {name: digest((config.API_DIR / "app" / name).read_bytes()) for name in self.product_hashes}, "Stopped product snapshot changed during replay"
