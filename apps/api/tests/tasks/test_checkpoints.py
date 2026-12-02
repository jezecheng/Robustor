from __future__ import annotations

import io

import pytest
from PIL import Image

from app.ingest.control import CancelledException
from app.ingest.checkpoints import read_checkpoint
from app.ingest.payload import atomic_bytes, cleanup_payload, data_path, save_payload_reference, save_source
from app.ingest.stages.base import StageContext
from app.ingest.stages.clean import CleanStage
from app.ingest.stages.draft import DraftStage
from app.ingest.stages.extract import ExtractStage
from app.ingest.stages.render import RenderStage
from app.models import Document, Job, Page, Problem, ProblemImage, Solution, utcnow


def _png(color):
    stream = io.BytesIO()
    with Image.new("RGB", (8, 8), color) as image:
        image.save(stream, format="PNG")
    return stream.getvalue()


def _context(factory, pdf_bytes, *, pages=1, cancelled=lambda: None):
    session = factory()
    document = Document(id="document", subject="math", source_name="test.pdf", source_ingest_job_id="job", publication_status="draft")
    job = Job(id="job", document_id=document.id, job_kind="ingest", status="queued")
    document.original_file_path = save_source(document.id, "test.pdf", pdf_bytes)
    session.add_all([document, job])
    session.commit()
    save_payload_reference(job.id, original_file_path=document.original_file_path, source_name="test.pdf", subject="math", extra={"document_id": document.id, "source_job_id": job.id})
    images = [{"global_index": index, "page_index": index, "file_name": "test.pdf", "data": _png("white")} for index in range(1, pages + 1)]
    meta = {"document_id": document.id, "source_job_id": job.id, "subject": "math", "page_images": images}
    return StageContext(job_id=job.id, document_id=document.id, session=session, meta=meta,
                        files=[{"name": "test.pdf", "data": pdf_bytes}], reporter=lambda *args: None, check_cancelled=cancelled)


def test_original_and_cleaned_pages_are_separate_and_reused(task_db, pdf_bytes, monkeypatch):
    from app.ingest.stages import clean

    factory, root = task_db
    ctx = _context(factory, pdf_bytes)
    original, cleaned = ctx.meta["page_images"][0]["data"], _png("blue")
    calls = []
    monkeypatch.setattr(clean, "_clean_page_data", lambda value: (calls.append(value) or cleaned, {"removed": 1, "filled": 1}))
    try:
        assert CleanStage().run(ctx).ok
        page = ctx.meta["page_images"][0]
        assert page["data"] == original
        assert page["cleaned_data"] == cleaned
        assert CleanStage().run(ctx).ok
        assert calls == [original]
        ctx.meta["extracted_pages"] = [{"global_index": 1, "problems": [{"number": "1", "stem": "x=1"}]}]
        assert DraftStage().run(ctx).ok
        stored = ctx.session.query(Page).one()
        assert data_path(stored.image_path).read_bytes() == original
        assert data_path(stored.cleaned_image_path).read_bytes() == cleaned
        assert stored.image_path != stored.cleaned_image_path
        first_page_id = stored.id
        assert DraftStage().run(ctx).ok
        assert ctx.session.query(Page).one().id == first_page_id
    finally:
        ctx.session.close()


def test_retry_reuses_successful_page_and_preserves_edited_problem_images_solutions(task_db, pdf_bytes, monkeypatch):
    from app.exam import vlm

    factory, root = task_db
    ctx = _context(factory, pdf_bytes, pages=2)
    calls = []
    fail = True

    class FakeVLM:
        def __init__(self, *args, **kwargs):
            pass

        def complete_json(self, system, user, **kwargs):
            calls.append(user)
            if len(calls) == 2 and fail:
                raise RuntimeError("fake transport failure")
            return {"problems": [{"number": "1", "section": "选择题", "stem": "x+1=2"}]}

    monkeypatch.setattr(vlm, "ExamVLM", FakeVLM)
    try:
        first = ExtractStage().run(ctx)
        assert first.stats["pages_failed"] == 1
        assert len(calls) == 2
        assert DraftStage().run(ctx).stats["problems_created"] == 1
        source = ctx.session.query(Problem).one()
        original_id, source_key = source.id, source.source_key
        source.stem_latex = "teacher edited the question"
        source.content_json = {**source.content_json, "stem": "teacher edited the question"}
        source.revision += 1
        source.content_revision += 1
        ctx.session.add_all([
            ProblemImage(id="manual-image", problem_id=source.id, image_path="sources/manual.png"),
            Solution(id="manual-answer", problem_id=source.id, kind="analysis", latex='{"answer":"teacher"}'),
        ])
        ctx.session.commit()
        fail = False
        second = ExtractStage().run(ctx)
        assert second.stats["pages_reused"] == 1
        assert second.stats["pages_failed"] == 0
        assert len(calls) == 3
        assert DraftStage().run(ctx).stats["problems_created"] == 1
        assert ctx.session.query(Document).count() == 1
        assert ctx.session.query(Problem).count() == 2  # Duplicate printed labels are NOT identities.
        edited = ctx.session.get(Problem, original_id)
        assert edited.source_key == source_key
        assert edited.stem_latex == "teacher edited the question"
        assert ctx.session.get(ProblemImage, "manual-image")
        assert ctx.session.get(Solution, "manual-answer").latex == '{"answer":"teacher"}'
        assert ctx.meta["draft_candidates"][0]["problem_id"] == original_id
        # Every later replay is a local response/source reuse, no new charge.
        ExtractStage().run(ctx)
        DraftStage().run(ctx)
        assert len(calls) == 3
        assert ctx.session.query(Problem).count() == 2
    finally:
        ctx.session.close()


def test_soft_deleted_source_slot_is_not_recreated(task_db, pdf_bytes):
    factory, root = task_db
    ctx = _context(factory, pdf_bytes)
    ctx.meta["extracted_pages"] = [{"global_index": 1, "problems": [{"number": "1", "stem": "x=1"}]}]
    try:
        DraftStage().run(ctx)
        problem = ctx.session.query(Problem).one()
        problem.deleted_at = utcnow()
        ctx.session.commit()
        assert DraftStage().run(ctx).stats["problems_created"] == 0
        assert ctx.session.query(Problem).count() == 1
        assert ctx.session.query(Problem).one().deleted_at
        assert ctx.session.query(Document).one().publication_status == "draft"
    finally:
        ctx.session.close()


def test_response_is_durable_before_cancellation_and_not_swallowed(task_db, pdf_bytes, monkeypatch):
    from app.exam import vlm

    factory, root = task_db
    checks = 0

    def cancelled():
        nonlocal checks
        checks += 1
        if checks == 3:
            raise CancelledException("test cancellation after response")

    ctx = _context(factory, pdf_bytes, cancelled=cancelled)

    class FakeVLM:
        def __init__(self, *args, **kwargs):
            pass

        def complete_json(self, *args, **kwargs):
            return {"problems": [{"number": "1", "stem": "x=1"}]}

    monkeypatch.setattr(vlm, "ExamVLM", FakeVLM)
    try:
        with pytest.raises(CancelledException):
            ExtractStage().run(ctx)
        assert read_checkpoint(ctx.job_id, "extract-1")["status"] == "succeeded"
        assert read_checkpoint(ctx.job_id, "extract-1")["payload"]["problems"]
        assert ctx.session.query(Problem).count() == 0
    finally:
        ctx.session.close()


def test_render_reuses_original_page_checkpoint(task_db, pdf_bytes, monkeypatch):
    from app.ingest.stages import render

    factory, root = task_db
    ctx = _context(factory, pdf_bytes)
    calls = []
    image = _png("red")
    monkeypatch.setattr(render, "_render_file", lambda *args, **kwargs: calls.append(True) or [image])
    try:
        assert RenderStage().run(ctx).ok
        assert RenderStage().run(ctx).ok
        assert calls == [True]
        assert ctx.meta["page_images"][0]["data"] == image
        assert data_path(ctx.meta["page_images"][0]["image_path"]).read_bytes() == image
    finally:
        ctx.session.close()


def test_cleanup_never_deletes_original_and_stored_paths_are_bounded(task_db, pdf_bytes):
    factory, root = task_db
    ctx = _context(factory, pdf_bytes)
    try:
        cleanup_payload(ctx.job_id)
        document = ctx.session.get(Document, ctx.document_id)
        assert data_path(document.original_file_path).read_bytes() == pdf_bytes
        with pytest.raises(ValueError):
            data_path("../private")
        with pytest.raises(ValueError):
            data_path("/absolute/private")
    finally:
        ctx.session.close()
