"""M0 ORM/DTO 与仅加法 schema 契约；显式历史内容迁移在下一轮扩展。

所有 SQLite/文件位于 pytest 的隔离临时目录；不使用真实 AI 或启动 Worker。
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import tomllib

import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app import schemas
from app.db import V3_COLUMNS, V3_SCHEMA_VERSION, ensure_v3_schema
from app.models import (
    AiOperation,
    AiPricing,
    AiUsageLog,
    AnswerEvidence,
    AnswerRecognition,
    AnswerVerification,
    AuditEvent,
    Base,
    Document,
    Job,
    JobRun,
    MigrationVersion,
    Page,
    Problem,
    ProblemImage,
    Solution,
    User,
    UserWrongProblem,
)


@pytest.fixture()
def contract_engine(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'contract.db'}")
    yield engine
    engine.dispose()


def test_fresh_schema_and_legacy_constructor_defaults(contract_engine):
    ensure_v3_schema(contract_engine)
    with Session(contract_engine) as session:
        document = Document(subject="math", source_name="original.pdf")
        session.add(document)
        session.flush()
        problem = Problem(document_id=document.id, status="confirmed", stem_latex="1+1")
        session.add(problem)
        session.flush()
        page = Page(document_id=document.id, image_path="pages/original.png")
        image = ProblemImage(problem_id=problem.id, image_path="crops/figure.png")
        null_job = Job(document_id=None, job_kind="import", stage="render")
        empty_job = Job(document_id="", job_kind="extract", stage="extract")
        session.add_all([page, image, null_job, empty_job])
        session.commit()

        assert document.publication_status == "draft"
        assert document.revision == problem.revision == problem.content_revision == 1
        assert document.created_at.tzinfo is None  # ORM 仍然 naive UTC
        assert problem.confirmed_content_revision is None
        assert problem.source_key is None
        assert problem.content_json == problem.field_meta_json == {}
        assert page.image_path == "pages/original.png"
        assert page.cleaned_image_path is None
        assert image.sort_order == 0
        assert null_job.document_id is None
        assert empty_job.document_id == ""  # 不暗中改写旧值

    assert inspect(contract_engine).get_columns("job")[1]["nullable"] is True
    assert not any("document_id" in fk["constrained_columns"] for fk in inspect(contract_engine).get_foreign_keys("job"))
    assert {
        "ai_operation", "job_run", "answer_recognition", "answer_evidence",
        "answer_verification", "ai_pricing", "migration_version", "audit_event",
    }.issubset(inspect(contract_engine).get_table_names())


def _create_legacy_tables(engine):
    statements = [
        """CREATE TABLE document (
            id VARCHAR(32) PRIMARY KEY, subject VARCHAR(32) NOT NULL DEFAULT 'math',
            source_name VARCHAR(255) NOT NULL DEFAULT '', page_count INTEGER NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL, import_mode VARCHAR(16) NOT NULL DEFAULT 'legacy')""",
        """CREATE TABLE problem (
            id VARCHAR(32) PRIMARY KEY, document_id VARCHAR(32) NOT NULL,
            subject VARCHAR(32) NOT NULL DEFAULT 'math', section VARCHAR(128) NOT NULL DEFAULT '',
            number VARCHAR(16) NOT NULL DEFAULT '', stem_latex TEXT NOT NULL DEFAULT '',
            stem_text TEXT NOT NULL DEFAULT '', status VARCHAR(16) NOT NULL DEFAULT 'draft',
            is_wrong BOOLEAN NOT NULL DEFAULT 0, created_at DATETIME NOT NULL,
            analysis_status VARCHAR(16) NOT NULL DEFAULT 'pending', analysis_source VARCHAR(16) NOT NULL DEFAULT '',
            analysis_queued_at DATETIME, review_status VARCHAR(16) NOT NULL DEFAULT 'unreviewed',
            analyzed_at DATETIME, reviewed_at DATETIME)""",
        """CREATE TABLE page (
            id VARCHAR(32) PRIMARY KEY, document_id VARCHAR(32) NOT NULL, idx INTEGER NOT NULL DEFAULT 1,
            image_path VARCHAR(512) NOT NULL DEFAULT '', width INTEGER NOT NULL DEFAULT 0,
            height INTEGER NOT NULL DEFAULT 0, rotation FLOAT NOT NULL DEFAULT 0,
            ink_profile_id VARCHAR(32), status VARCHAR(16) NOT NULL DEFAULT 'pending')""",
        """CREATE TABLE problem_image (
            id VARCHAR(32) PRIMARY KEY, problem_id VARCHAR(32) NOT NULL, region_id VARCHAR(32),
            image_path VARCHAR(512) NOT NULL DEFAULT '', caption VARCHAR(255) NOT NULL DEFAULT '')""",
        """CREATE TABLE job (
            id VARCHAR(32) PRIMARY KEY, document_id VARCHAR(32) NOT NULL REFERENCES document(id),
            parent_job_id VARCHAR(32), job_kind VARCHAR(32) NOT NULL DEFAULT '',
            stage VARCHAR(16) NOT NULL DEFAULT 'preprocess', status VARCHAR(16) NOT NULL DEFAULT 'queued',
            progress FLOAT NOT NULL DEFAULT 0, detail_json TEXT NOT NULL DEFAULT '{}', error TEXT,
            token_input INTEGER NOT NULL DEFAULT 0, token_output INTEGER NOT NULL DEFAULT 0,
            payload_path VARCHAR(512) NOT NULL DEFAULT '', created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL)""",
        """CREATE TABLE ai_usage_log (
            id VARCHAR(32) PRIMARY KEY, created_at DATETIME NOT NULL, scene VARCHAR(32) NOT NULL DEFAULT '',
            provider_id VARCHAR(32), provider_name VARCHAR(128) NOT NULL DEFAULT '', model VARCHAR(128) NOT NULL DEFAULT '',
            job_id VARCHAR(32), document_id VARCHAR(32), success BOOLEAN NOT NULL DEFAULT 1, error TEXT,
            latency_ms INTEGER NOT NULL DEFAULT 0, prompt_tokens INTEGER NOT NULL DEFAULT 0,
            completion_tokens INTEGER NOT NULL DEFAULT 0, reasoning_tokens INTEGER NOT NULL DEFAULT 0,
            cached_tokens INTEGER NOT NULL DEFAULT 0, total_tokens INTEGER NOT NULL DEFAULT 0)""",
    ]
    with engine.begin() as conn:
        for statement in statements:
            conn.exec_driver_sql(statement)
        conn.exec_driver_sql("INSERT INTO document(id, source_name, created_at) VALUES ('doc-old', 'keep.pdf', '2020-01-01 00:00:00')")
        conn.exec_driver_sql("INSERT INTO problem(id, document_id, status, created_at, stem_latex, analysis_source) VALUES ('p-confirmed', 'doc-old', 'confirmed', '2020-01-01 00:00:00', 'teacher content', 'manual')")
        conn.exec_driver_sql("INSERT INTO problem(id, document_id, status, created_at) VALUES ('p-pending', 'doc-old', 'pending', '2020-01-01 00:00:00')")
        conn.exec_driver_sql("INSERT INTO page(id, document_id, image_path) VALUES ('page-old', 'doc-old', 'pages/original.png')")
        conn.exec_driver_sql("INSERT INTO problem_image(id, problem_id, image_path) VALUES ('image-old', 'p-confirmed', 'crops/keep.png')")
        conn.exec_driver_sql("INSERT INTO job(id, document_id, status, payload_path, detail_json, created_at, updated_at) VALUES ('job-old', '', 'review', 'jobs/job-old/', '{\"keep\":true}', '2020-01-01 00:00:00', '2020-01-02 00:00:00')")
        conn.exec_driver_sql("INSERT INTO ai_usage_log(id, created_at, prompt_tokens, completion_tokens, total_tokens) VALUES ('usage-old', '2020-01-01 00:00:00', 10, 5, 15)")


def test_additive_legacy_schema_preserves_identity_payload_and_user_links(contract_engine):
    _create_legacy_tables(contract_engine)
    added = ensure_v3_schema(contract_engine)
    assert set(added["document"]) == set(V3_COLUMNS["document"])
    with Session(contract_engine) as session:
        document = session.get(Document, "doc-old")
        problem = session.get(Problem, "p-confirmed")
        assert document.publication_status == "draft"  # 歧义 confirmed 不自动上架
        assert document.published_at is None
        assert problem.status == "confirmed"  # schema 阶段不静默修改兼容业务字段
        assert problem.stem_latex == "teacher content"
        assert problem.analysis_source == "manual"
        assert session.get(Problem, "p-pending").status == "pending"
        assert session.get(Page, "page-old").image_path == "pages/original.png"
        assert session.get(ProblemImage, "image-old").id == "image-old"
        job = session.get(Job, "job-old")
        assert job.document_id == ""
        assert job.payload_path == "jobs/job-old/"
        assert json.loads(job.detail_json) == {"keep": True}
        assert job.started_at is None  # 不由 created/updated 伪造真实执行时序

        user = User(id="teacher-old", username="teacher-old")
        note = UserWrongProblem(id="note-old", user_id=user.id, problem_id=problem.id, note="保留我的笔记")
        solution = Solution(id="solution-old", problem_id=problem.id, kind="analysis", latex='{"answer":"manual"}')
        session.add_all([user, note, solution])
        problem.field_meta_json = {"answer": {"version": 4, "source": "manual", "locked": True}}
        problem.revision = 9
        document.revision = 7
        session.commit()

        usage = session.get(AiUsageLog, "usage-old")
        assert usage.record_kind == "legacy_logical"
        assert usage.usage_known is None
        assert usage.attempt_no is None
        assert usage.prompt_tokens == 10  # 非空旧列/原始事实保留
        assert schemas.AiRequestDetailOut.model_validate(usage).prompt_tokens is None
        version = session.get(MigrationVersion, V3_SCHEMA_VERSION)
        assert version.report_json["data_backfill"] is False
        assert version.report_json["legacy_job_requires_nullable_rebuild"] is True

    second = ensure_v3_schema(contract_engine)
    assert not any(second.values())
    with Session(contract_engine) as session:
        assert session.get(UserWrongProblem, "note-old").note == "保留我的笔记"
        assert session.get(Solution, "solution-old").latex == '{"answer":"manual"}'
        assert session.get(Problem, "p-confirmed").field_meta_json["answer"]["locked"] is True
        assert session.get(Problem, "p-confirmed").revision == 9
        assert session.get(Document, "doc-old").revision == 7
        assert len(session.scalars(select(MigrationVersion)).all()) == 1


def test_startup_cannot_promote_old_pending_or_confirmed(contract_engine, monkeypatch):
    import app.main as main
    import app.routes.auth as auth

    ensure_v3_schema(contract_engine)
    factory = sessionmaker(bind=contract_engine, expire_on_commit=False)
    with factory() as session:
        session.add(Document(id="stale-doc", created_at=datetime(2020, 1, 1)))
        session.flush()
        session.add_all([
            Problem(id="stale-pending", document_id="stale-doc", status="pending"),
            Problem(id="stale-confirmed", document_id="stale-doc", status="confirmed"),
        ])
        session.commit()
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(main, "init_db", lambda: ensure_v3_schema(contract_engine))
    monkeypatch.setattr(main, "seed_all", lambda: None)
    monkeypatch.setattr(main, "import_taxonomy", lambda session: None)
    monkeypatch.setattr(auth, "ensure_admin_user", lambda session: None)
    for name in ("resume_pending", "resume_pending_ingest", "resume_pending_analysis"):
        monkeypatch.setattr(main, name, lambda: None)

    async def startup():
        async with main.lifespan(main.app):
            pass

    asyncio.run(startup())
    with factory() as session:
        assert session.get(Document, "stale-doc").publication_status == "draft"
        assert session.get(Problem, "stale-pending").status == "pending"
        assert session.get(Problem, "stale-confirmed").status == "confirmed"
    assert not hasattr(main, "_migrate_legacy_pending")


def test_operation_runs_and_usage_facts_survive_task_removal(contract_engine):
    ensure_v3_schema(contract_engine)
    with Session(contract_engine) as session:
        operation = AiOperation(id="operation-1", kind="generate", created_by="teacher-1")
        job = Job(id="job-1", operation_id=operation.id, document_id=None, job_kind="analyze")
        run1 = JobRun(id="run-1", job_id=job.id, run_no=1, operation_id=operation.id, status="interrupted")
        run2 = JobRun(id="run-2", job_id=job.id, run_no=2, operation_id=operation.id, status="succeeded")
        job.current_run_id = run2.id
        usage = AiUsageLog(
            id="attempt-1", operation_id=operation.id, job_id=job.id, run_id=run1.id,
            call_id="call-1", attempt_no=1, record_kind="http_attempt", status="interrupted", usage_known=False,
        )
        session.add_all([operation, job, run1, run2, usage])
        session.commit()
        assert session.get(Job, job.id).current_run_id == "run-2"
        assert len(session.scalars(select(JobRun)).all()) == 2
        session.delete(job)
        session.delete(operation)
        session.commit()
        assert session.get(AiUsageLog, "attempt-1").call_id == "call-1"
        assert len(session.scalars(select(JobRun)).all()) == 2


def test_job_run_number_is_unique(contract_engine):
    ensure_v3_schema(contract_engine)
    with Session(contract_engine) as session:
        session.add_all([JobRun(job_id="same-job", run_no=1), JobRun(job_id="same-job", run_no=1)])
        with pytest.raises(IntegrityError):
            session.commit()


def test_minimal_answers_pricing_and_audit_models_round_trip(contract_engine):
    ensure_v3_schema(contract_engine)
    with Session(contract_engine) as session:
        recognition = AnswerRecognition(id="recognition-1", document_id="doc-1", status="succeeded")
        evidence = AnswerEvidence(id="evidence-1", recognition_id=recognition.id, image_path="private/answers/original.png")
        verification = AnswerVerification(
            id="verification-1", problem_id="problem-1", status="warning", content_revision=3, answer_revision=7,
            answer_field_versions_json={"answer": 4, "parts/part-1/answer": 2},
            opinions_json=[{"code": "check_sign", "detail": "请核对符号", "severity": "warning"}],
        )
        pricing = AiPricing(
            id="pricing-1", provider_name="test", model="mock-model", currency="CNY",
            input_per_million=Decimal("0.35"), output_per_million=Decimal("1.25"),
            billing_policy={"cached_input": "included", "reasoning_output": "included"},
        )
        audit = AuditEvent(id="audit-1", action="content.patch", problem_id="problem-1", revision_before=6, revision_after=7)
        session.add_all([recognition, evidence, verification, pricing, audit])
        session.commit()

        assert schemas.RecognitionOut.model_validate(recognition).status == "succeeded"
        out = schemas.VerificationOut.model_validate(verification)
        assert out.answer_field_versions["parts/part-1/answer"] == 2
        assert out.opinions[0].code == "check_sign"
        assert out.answer_revision == 7
        assert schemas.AiPricingOut.model_validate(pricing).currency == "CNY"
        assert session.get(AnswerEvidence, "evidence-1").image_path.endswith("original.png")
        assert session.get(AuditEvent, "audit-1").revision_after == 7


@pytest.mark.parametrize("status", [
    "queued", "running", "done", "review", "succeeded", "partial_failed", "failed",
    "cancel_requested", "cancelled", "interrupted",
])
@pytest.mark.parametrize("stage", ["render", "detect", "clean", "extract", "draft", "import", "analyze", "verify"])
def test_old_job_details_accept_all_known_statuses_and_stages(status, stage):
    old = schemas.JobOut(
        id="j", document_id=None, status=status, stage=stage, progress=0,
        created_at=datetime(2026, 12, 2), updated_at=datetime(2026, 12, 2),
    )
    assert old.status == status
    task = schemas.TaskOut(
        id="j", document_id="", job_kind="import", status=status, stage=stage,
        created_at=datetime(2026, 12, 2), updated_at=datetime(2026, 12, 2),
    )
    assert task.status == ("succeeded" if status in ("done", "review") else status)
    assert task.document_id is None
    assert task.estimate.quality == "unknown"
    assert task.estimate.remaining_low_seconds is None


def test_utc_serialization_preserves_offsets_and_naive_orm_utc():
    utc = datetime(2026, 12, 2, 1, 30, 0, 123456)
    gmt8 = datetime(2026, 12, 2, 9, 30, 0, 123456, tzinfo=timezone(timedelta(hours=8)))
    for value in (utc, gmt8):
        out = schemas.WorkflowDocumentOut(
            id="d", subject="math", source_name="exam.pdf", publication_status="draft", revision=1, created_at=value,
        ).model_dump(mode="json")
        assert out["created_at"] == "2026-12-02T01:30:00.123456Z"
    nested = schemas.WorkflowProblemOut(
        id="p", document_id="d", subject="math", publication_status="draft", revision=1,
        content_revision=1, created_at=utc, field_meta={"answer": {"updated_at": gmt8, "locked_at": utc}},
    ).model_dump(mode="json")
    assert nested["field_meta"]["answer"]["updated_at"] == "2026-12-02T01:30:00.123456Z"
    assert nested["field_meta"]["answer"]["locked_at"].endswith("Z")
    assert utc.tzinfo is None
    assert schemas.utc_isoformat(gmt8) == "2026-12-02T01:30:00.123456Z"


@pytest.mark.parametrize("model", [schemas.ContentPatchIn, schemas.AnalysisPatchIn, schemas.LocksIn, schemas.GenerateIn])
def test_write_contracts_require_real_expected_revision(model):
    extra = {"locks": {"answer": True}} if model is schemas.LocksIn else {}
    for bad in (None, 0, True, "1"):
        with pytest.raises(ValidationError):
            model(expected_revision=bad, **extra)
    with pytest.raises(ValidationError):
        model(**extra)
    with pytest.raises(ValidationError):
        model(expected_revision=1, publication_status="published", **extra)


def test_patch_shapes_preserve_omitted_fields_and_stable_parts():
    content = schemas.ContentPatchIn(expected_revision=2, stem="new stem")
    assert content.model_dump(exclude_unset=True) == {"expected_revision": 2, "stem": "new stem"}
    patch = schemas.AnalysisPatchIn(
        expected_revision=3, knowledge={"direct": ["知识点"]},
        parts=[{"part_id": "part-1", "answer": "B"}],
    ).model_dump(exclude_unset=True)
    assert patch["knowledge"] == {"direct": ["知识点"]}
    assert patch["parts"] == [{"part_id": "part-1", "answer": "B"}]
    assert "steps" not in patch
    assert schemas.AnalysisPatchIn(expected_revision=3, answer=None).model_dump(exclude_unset=True)["answer"] is None
    full = schemas.AnalysisPayloadOut(answer="B", legacy_unknown={"keep": True})
    assert full.model_dump()["legacy_unknown"] == {"keep": True}
    with pytest.raises(ValidationError):
        schemas.ProblemContentOut(parts=[{"part_id": "same"}, {"part_id": "same"}])
    with pytest.raises(ValidationError):
        schemas.AnalysisPatchIn(expected_revision=1, parts=[{"number": "1", "answer": "B"}])


def test_lock_paths_are_explicit_and_force_cannot_bypass_them():
    locks = schemas.LocksIn(expected_revision=1, locks={"answer": True, "parts/part-1/steps": False})
    assert locks.locks["answer"] is True
    for bad in ("../../answer", "parts/../answer", "reference", "publication_status", "parts/part-1/"):
        with pytest.raises(ValidationError):
            schemas.LocksIn(expected_revision=1, locks={bad: True})
    with pytest.raises(ValidationError):
        schemas.LocksIn(expected_revision=1, locks={"answer": "false"})
    with pytest.raises(ValidationError):
        schemas.GenerateIn(expected_revision=1, force=True)
    with pytest.raises(ValidationError):
        schemas.GenerateIn(expected_revision=1, update_paths=[])
    with pytest.raises(ValidationError):
        schemas.PublishIn(expected_revision=1, confirm_final_answers=False)


def test_unknown_usage_and_price_are_null_not_legacy_zero(contract_engine):
    ensure_v3_schema(contract_engine)
    with Session(contract_engine) as session:
        unknown = AiUsageLog(record_kind="http_attempt", status="started", usage_known=False)
        actual_zero = AiUsageLog(
            record_kind="http_attempt", status="succeeded", usage_known=True,
            request_started_at=datetime(2026, 12, 2), request_finished_at=datetime(2026, 12, 2, 0, 0, 1),
        )
        session.add_all([unknown, actual_zero])
        session.commit()
        unknown_out = schemas.AiRequestDetailOut.model_validate(unknown).model_dump(mode="json")
        zero_out = schemas.AiRequestDetailOut.model_validate(actual_zero).model_dump(mode="json")
        assert unknown_out["prompt_tokens"] is None
        assert unknown_out["total_tokens"] is None
        assert unknown_out["success"] is None
        assert unknown_out["latency_ms"] is None
        assert zero_out["total_tokens"] == 0
        assert zero_out["estimated_cost"] is None
        assert zero_out["request_started_at"].endswith("Z")
        assert "debug_path" not in zero_out


def test_pricing_requires_currency_and_rejects_negative_or_nonfinite_rates():
    for values in ({"model": "test"}, {"model": "test", "currency": "usd"}, {"model": "test", "currency": "USD", "input_per_million": "-1"}, {"model": "test", "currency": "USD", "output_per_million": "NaN"}):
        with pytest.raises(ValidationError):
            schemas.AiPricingIn(**values)
    pricing = schemas.AiPricingIn(model="test", currency="USD", input_per_million="0.35")
    assert pricing.output_per_million is None
    assert pricing.billing_policy.cached_input == "unknown"
    assert pricing.model_dump(mode="json")["input_per_million"] == "0.35"


def test_partial_usage_snapshot_does_not_invent_cache_or_reasoning_zero(contract_engine):
    ensure_v3_schema(contract_engine)
    with Session(contract_engine) as session:
        row = AiUsageLog(
            record_kind="http_attempt", status="succeeded", usage_known=True,
            prompt_tokens=6, completion_tokens=4, total_tokens=10,
            usage_json={"prompt_tokens": 6, "completion_tokens": 4, "total_tokens": 10},
        )
        session.add(row)
        session.commit()
        output = schemas.AiRequestDetailOut.model_validate(row).model_dump(mode="json")
        assert output["prompt_tokens"] == 6
        assert output["total_tokens"] == 10
        assert output["cached_tokens"] is None
        assert output["reasoning_tokens"] is None
        assert "usage_snapshot" not in output


def test_usage_filters_have_one_time_basis_and_half_open_order():
    filters = schemas.AiUsageFilterSpec(start="2026-12-02T08:00:00+08:00", end="2026-12-03T00:00:00Z")
    assert filters.model_dump(mode="json")["start"] == "2026-12-02T00:00:00Z"
    assert filters.time_basis == "operation_started_at"
    for values in (
        {"start": "2026-12-02T00:00:00Z", "end": "2026-12-02T00:00:00Z"},
        {"start_date": "2026-12-03", "end_date": "2026-12-02"},
        {"start": "2026-12-02T00:00:00Z", "start_date": "2026-12-02"},
    ):
        with pytest.raises(ValidationError):
            schemas.AiUsageFilterSpec(**values)


def test_all_frozen_dtos_generate_openapi_without_registering_business_routers():
    names = [
        "WorkflowDocumentOut", "WorkflowProblemOut", "ContentPatchIn", "AnalysisPatchIn", "LocksIn",
        "GenerateIn", "TaskOut", "TaskListOut", "OperationOut", "UploadBatchOut", "UploadItemOut",
        "AiRequestDetailOut", "AiPricingIn", "AiPricingOut", "RecognitionOut", "VerificationOut",
    ]
    contract_app = FastAPI()
    for name in names:
        model = getattr(schemas, name)
        contract_app.add_api_route(f"/_contract/{name}", lambda: None, response_model=model)
    document = contract_app.openapi()
    components = document["components"]["schemas"]
    for name in names:
        assert name in components or f"{name}-Output" in components
    assert "expected_revision" in schemas.AnalysisPatchIn.model_json_schema()["required"]
    assert schemas.TaskListOut.model_json_schema()["properties"]["server_now"]["format"] == "date-time"
    assert schemas.TaskListOut(items=[], total=0, page=1, size=20, server_now=datetime(2026, 12, 2)).model_dump(mode="json")["server_now"].endswith("Z")
    for values in ({"page": 0}, {"size": 0}, {"size": 201}, {"total": -1}):
        with pytest.raises(ValidationError):
            schemas.WorkflowProblemListOut(**values)


def test_packaging_explicitly_includes_new_work_packages():
    path = Path(__file__).resolve().parents[1] / "pyproject.toml"
    with path.open("rb") as stream:
        config = tomllib.load(stream)
    include = config["tool"]["setuptools"]["packages"]["find"]["include"]
    assert {"app.exam.prompts", "app.workflow", "app.tasks", "app.observability", "app.answers"}.issubset(include)
