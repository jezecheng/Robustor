from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import ForeignKey, MetaData, Table, UniqueConstraint, create_engine
from sqlalchemy.engine import URL

from app.models import Base


ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "scripts" / "migrate_v3.py"
OLD_TIME = "2020-01-01 00:00:00"
FULL_STEM = "  原始完整题干 $$x^2=4$$\n(1) 求 x。\n(2) 保留题尾、选项 A/B/C/D。\n  "
USER_NOTE = "老师不要删除我的笔记\nArabic العربية / emoji 📚"
PLAINTEXT_KEY = "old-key-must-not-be-encrypted-or-reported"


def connect(path):
    return sqlite3.connect(path)


def insert(conn, table, **values):
    """Supply ORM Python-only defaults without importing/starting the app."""
    for _cid, name, declared, not_null, default, pk in conn.execute(f'PRAGMA table_info("{table}")'):
        if not_null and default is None and not pk and name not in values:
            if name.endswith("_at"):
                values[name] = OLD_TIME
            elif declared.upper() == "JSON":
                values[name] = "{}"
            elif any(part in declared.upper() for part in ("CHAR", "TEXT")):
                values[name] = ""
            else:
                values[name] = 0
    columns = ", ".join('"' + key + '"' for key in values)
    conn.execute(f'INSERT INTO "{table}" ({columns}) VALUES ({", ".join("?" for _ in values)})', list(values.values()))


def seed_document(conn, document_id="doc-old", **extra):
    insert(conn, "document", **{
        "id": document_id, "subject": "math", "source_name": "老师重命名.pdf",
        "page_count": 1, "created_at": OLD_TIME, "import_mode": "full", **extra,
    })


def seed_problem(conn, problem_id="p-old", **extra):
    insert(conn, "problem", **{
        "id": problem_id, "document_id": "doc-old", "subject": "math", "section": "第一大题",
        "number": "1", "stem_latex": FULL_STEM, "stem_text": "完整纯文本也要保留", "status": "confirmed",
        "analysis_source": "manual", "created_at": OLD_TIME, **extra,
    })


def row(path, table, row_id):
    with connect(path) as conn:
        conn.row_factory = sqlite3.Row
        return dict(conn.execute(f'SELECT * FROM "{table}" WHERE id = ?', (row_id,)).fetchone())


def content(path, problem_id="p-old"):
    return json.loads(row(path, "problem", problem_id)["content_json"])


def metadata(path, problem_id="p-old"):
    return json.loads(row(path, "problem", problem_id)["field_meta_json"])


def tree_bytes(root):
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest() for path in root.rglob("*") if path.is_file()}


def codes(report):
    return {item["code"] for item in report["manual_review"]}


def run_cli(path, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--db", str(path), *args],
        cwd=ROOT, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True, text=True, check=False,
    )


@pytest.fixture
def legacy_db(tmp_path, migration):
    """Real V2 columns/PKs/FKs, without any of M0's additive columns/tables."""
    path = tmp_path / "legacy # teachers?.sqlite"
    legacy = MetaData()
    for source in Base.metadata.sorted_tables:
        if source.name in migration.NEW_TABLES:
            continue
        columns = []
        for source_column in source.c:
            if source_column.name in migration.ADDITIVE_COLUMNS.get(source.name, set()):
                continue
            column = source_column.copy()
            if source.name == "job" and column.name == "document_id":
                column.nullable = False
                column.append_foreign_key(ForeignKey("document.id"))
            columns.append(column)
        constraints = [
            UniqueConstraint(*[column.name for column in constraint.columns], name=constraint.name)
            for constraint in source.constraints if isinstance(constraint, UniqueConstraint)
        ]
        Table(source.name, legacy, *columns, *constraints)
    engine = create_engine(URL.create("sqlite", database=str(path)))
    legacy.create_all(engine)
    engine.dispose()
    with connect(path) as conn:
        seed_document(conn)
        seed_problem(conn)
    return path


@pytest.fixture
def fresh_db(tmp_path):
    path = tmp_path / "m0.sqlite"
    engine = create_engine(URL.create("sqlite", database=str(path)))
    Base.metadata.create_all(engine)
    engine.dispose()
    with connect(path) as conn:
        seed_document(conn)
        seed_problem(conn, analysis_source="ai")
    return path


def seed_evidence(path):
    payload = {
        "answer": "老师现有答案，不覆盖", "steps": [{"step": 1, "content": "原步骤", "reason": "原理由", "unknown": {"keep": True}}],
        "thinking": {"breakthrough": "人工思路"}, "knowledge": {"direct": ["二次方程"], "prerequisites": []},
        "methods": ["配方法"], "mistakes": [{"error": "符号", "reason": "人工说明"}],
        "difficulty": {"level": "medium", "reason": "人工难度"}, "confidence": 0.42,
        "parts": [
            {"number": "(1)", "stem": "明确保存的小问题干", "answer": "2", "steps": ["第一步"], "unknown_part": [1, 2]},
            {"number": "(2)", "answer": "-2", "knowledge_points": ["负数"], "confidence": 0.5},
        ],
        "unknown_root": {"custom": ["保留未知字段", {"x": 2}]},
    }
    with connect(path) as conn:
        insert(conn, "solution", id="analysis-1", problem_id="p-old", kind="analysis", latex=json.dumps(payload, ensure_ascii=False, indent=2), confidence=0.31)
        insert(conn, "solution", id="reference-1", problem_id="p-old", kind="reference", latex="reference 原文必须逐字保留", confidence=0.28)
        insert(conn, "solution", id="ai-1", problem_id="p-old", kind="ai", latex='{"answer":"legacy ai", "parts":[{"number":"x"}], "unknown":true}')
        insert(conn, "page", id="page-1", document_id="doc-old", image_path="media/pages/original.png", idx=1)
        insert(conn, "region", id="region-1", page_id="page-1", document_id="doc-old", problem_id="p-old", bbox="[0, 0, 1, 1]")
        insert(conn, "problem_image", id="image-1", problem_id="p-old", region_id="region-1", image_path="crops/original.png", caption="原图说明")
        insert(conn, "user", id="student-1", username="student", password_hash="opaque password hash", role="user")
        insert(conn, "user_wrong_problem", id="note-1", user_id="student-1", problem_id="p-old", note=USER_NOTE, review_count=8)
        insert(conn, "tag", id="tag-1", type="knowledge", name="老师标签", normalized_name="老师标签", status="approved")
        insert(conn, "problem_tag", problem_id="p-old", tag_id="tag-1", source="manual", weight=0.7)
        insert(conn, "review", id="review-1", problem_id="p-old", history_json='[{"keep": true}]', interval_days=5)
        insert(conn, "mark", id="mark-1", problem_id="p-old", solution_id="reference-1", region_id="region-1", verdict="correct", score=2.5)
        insert(conn, "job", id="job-old", document_id="doc-old", job_kind="import", status="review", detail_json='{"publication_status":"published","approved":true}', payload_path="old/jobs/job-old/")
        insert(conn, "ai_config", id="default", api_key=PLAINTEXT_KEY, provider="old")
        insert(conn, "ai_key", id="key-1", api_key=PLAINTEXT_KEY)
        insert(conn, "ai_provider", id="provider-1", api_key=PLAINTEXT_KEY, name="old")
        insert(conn, "ai_usage_log", id="usage-1", prompt_tokens=10, completion_tokens=5, total_tokens=15, job_id="job-old", document_id="doc-old")
    return payload


def test_default_dry_run_is_byte_and_directory_unchanged(legacy_db, migration, tmp_path):
    seed_evidence(legacy_db)
    with connect(legacy_db) as conn:
        for status in ("pending", "draft", "approved"):
            seed_problem(conn, "p-" + status, number=status, status=status, analysis_source="")
    before = tree_bytes(tmp_path)
    result = run_cli(legacy_db)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["mode"] == "dry-run" and report["status"] == "preview"
    assert report["legacy_problem_status_counts"] == {"confirmed": 1, "pending": 1, "draft": 1, "approved": 1}
    assert report["publication"]["explicit_published"] == []
    assert report["publication"]["unknown_publication_basis"][0]["problem_ids"] == ["p-old", "p-approved"]
    assert report["inventory"]["assets"]["pages"][0]["image_path"] == "media/pages/original.png"
    assert report["inventory"]["associations"]["notes_count"] == 1
    assert USER_NOTE not in result.stdout and PLAINTEXT_KEY not in result.stdout
    assert report["schema"]["legacy_job_document_id_not_null"] is True
    assert report["schema"]["job_rebuild"] is False
    assert tree_bytes(tmp_path) == before
    assert not (tmp_path / "must-not-be-created").exists()
    with connect(legacy_db) as conn:
        assert conn.execute("SELECT name FROM sqlite_schema WHERE name = 'migration_version'").fetchall() == []


@pytest.mark.parametrize("explicit", [False, True])
def test_dry_run_does_not_write_requested_backup(legacy_db, tmp_path, explicit):
    destination = tmp_path / "requested.sqlite"
    before = tree_bytes(tmp_path)
    result = run_cli(legacy_db, *(["--dry-run"] if explicit else []), "--backup", str(destination))
    assert result.returncode == 0
    assert not destination.exists()
    assert tree_bytes(tmp_path) == before


def test_apply_preserves_every_id_value_association_and_original_backup(legacy_db, migration, tmp_path):
    old_payload = seed_evidence(legacy_db)
    original = {
        table: row(legacy_db, table, row_id)
        for table, row_id in (("solution", "reference-1"), ("user_wrong_problem", "note-1"), ("user", "student-1"), ("page", "page-1"), ("mark", "mark-1"), ("region", "region-1"), ("job", "job-old"), ("ai_config", "default"), ("ai_key", "key-1"), ("ai_provider", "provider-1"))
    }
    original_analysis = row(legacy_db, "solution", "analysis-1")["latex"]
    destination = tmp_path / "before.sqlite"
    report = migration.apply(legacy_db, destination, applied_by="teacher-maintenance")
    assert report["status"] == "applied"
    assert destination.exists() and destination.stat().st_mode & 0o077 == 0
    assert report["backup"]["sha256"] == hashlib.sha256(destination.read_bytes()).hexdigest()
    assert report["backup"]["quick_check"] == "ok"
    assert row(destination, "problem", "p-old")["status"] == "confirmed"
    assert "content_json" not in row(destination, "problem", "p-old")
    assert row(destination, "solution", "analysis-1")["latex"] == original_analysis
    for table, expected in original.items():
        actual = row(legacy_db, table, expected["id"])
        assert {key: actual[key] for key in expected} == expected
    problem = row(legacy_db, "problem", "p-old")
    assert problem["stem_latex"] == FULL_STEM and problem["stem_text"] == "完整纯文本也要保留"
    assert problem["source_key"] == "legacy:p-old"
    assert problem["status"] == "draft"
    assert problem["content_revision"] == problem["revision"] == 1
    assert problem["confirmed_content_revision"] is None
    assert row(legacy_db, "document", "doc-old")["publication_status"] == "draft"
    normalized = content(legacy_db)
    assert normalized["stem"] == FULL_STEM and normalized["text_mode"] == "latex"
    assert normalized["legacy_snapshot"]["stem_latex"] == FULL_STEM
    assert normalized["legacy_snapshot"]["stem_text"] == "完整纯文本也要保留"
    migrated = json.loads(row(legacy_db, "solution", "analysis-1")["latex"])
    assert migrated["unknown_root"] == old_payload["unknown_root"]
    assert migrated["steps"] == old_payload["steps"]
    assert migrated["parts"][0]["unknown_part"] == old_payload["parts"][0]["unknown_part"]
    assert len(migrated["parts"]) == 2
    for part, content_part in zip(migrated["parts"], normalized["parts"]):
        assert part["part_id"] == content_part["part_id"]
        assert part["part_id"].startswith("legacy_")
    assert "stem" not in normalized["parts"][1]  # no generated/fabricated subquestion text
    assert "missing_part_stem" in codes(report)
    locks = metadata(legacy_db)
    assert locks["answer"]["legacy_manual_protection"] is True
    assert locks["steps"]["locked"] is True
    assert locks["parts/" + migrated["parts"][0]["part_id"] + "/answer"]["locked"] is True
    assert not any(path.endswith("/confidence") for path in locks)
    assert row(legacy_db, "user_wrong_problem", "note-1")["note"] == USER_NOTE
    assert row(legacy_db, "solution", "ai-1") == row(destination, "solution", "ai-1")
    for table in report["counts_before"]:
        assert report["counts_after"][table] == report["counts_before"][table]
        assert report["identity_before"][table]["primary_key_sha256"] == report["identity_after"][table]["primary_key_sha256"]
    with connect(legacy_db) as conn:
        job_columns = {column[1]: column for column in conn.execute("PRAGMA table_info(job)")}
        assert job_columns["document_id"][3] == 1
        assert conn.execute("PRAGMA foreign_key_list(job)").fetchall() == [tuple(key) for key in report["schema"]["job_foreign_keys"]]
        audit = conn.execute("SELECT applied_by, checksum, report_json FROM migration_version WHERE version = ?", (migration.VERSION,)).fetchone()
        assert audit[0] == "teacher-maintenance" and audit[1] == migration.checksum()
        persisted = json.loads(audit[2])
        assert persisted["legacy_preimages"]["analysis"]["analysis-1"] == original_analysis
        assert persisted["counts_after"] == report["counts_after"]
        assert PLAINTEXT_KEY not in audit[2]
        usage = conn.execute("SELECT prompt_tokens, total_tokens, record_kind, usage_known, attempt_no FROM ai_usage_log WHERE id='usage-1'").fetchone()
        assert usage == (10, 15, "legacy_logical", None, None)


def test_repeat_apply_is_a_true_noop_and_never_relocks_new_manual_edits(legacy_db, migration, tmp_path):
    seed_evidence(legacy_db)
    migration.apply(legacy_db, tmp_path / "first.sqlite")
    with connect(legacy_db) as conn:
        conn.execute("UPDATE problem SET field_meta_json=?, analysis_source='manual', revision=9 WHERE id='p-old'", (json.dumps({"answer": {"locked": False, "version": 5, "source": "manual"}}),))
        conn.execute("UPDATE solution SET latex=? WHERE id='analysis-1'", ('{"answer":"new V3 manual edit","custom":"keep"}',))
        insert(conn, "problem", id="p-after-migration", document_id="doc-old", subject="math", stem_latex="new", status="draft", analysis_source="manual", source_key="v3:new", content_json='{"stem":"new","text_mode":"plain"}', field_meta_json="{}")
    before = tree_bytes(tmp_path)
    with connect(legacy_db) as conn:
        source_before = migration.snapshot_digest(migration.snapshot(conn))
    second = migration.apply(legacy_db, tmp_path / "second.sqlite")
    assert second["status"] == "already_applied" and second["planned_row_updates"] == 0
    assert second["planned_audit_versions"] == []
    assert second["planned_schema_statements"] == 0
    with connect(legacy_db) as conn:
        assert migration.snapshot_digest(migration.snapshot(conn)) == source_before
        assert conn.execute("SELECT COUNT(*) FROM migration_version").fetchone()[0] == 2
    assert metadata(legacy_db)["answer"]["locked"] is False
    assert metadata(legacy_db, "p-after-migration") == {}
    # The only newly created file is the explicitly requested second backup.
    assert set(tree_bytes(tmp_path)) - set(before) == {"second.sqlite"}
    preview = migration.inventory(legacy_db)
    assert preview["already_applied"] and preview["planned_row_updates"] == 0


@pytest.mark.parametrize("status", ["confirmed", "pending", "approved", "draft"])
def test_no_legacy_status_age_job_or_review_can_publish(legacy_db, migration, tmp_path, status):
    with connect(legacy_db) as conn:
        conn.execute("UPDATE problem SET status=?, review_status='reviewed', reviewed_at=?, analysis_status='done'", (status, OLD_TIME))
        insert(conn, "job", id="job-claim", document_id="doc-old", status="done", detail_json='{"published":true,"confirmed_at":"2020-01-01"}')
    report = migration.apply(legacy_db, tmp_path / "backup.sqlite")
    document = row(legacy_db, "document", "doc-old")
    assert document["publication_status"] == "draft" and document["published_at"] is None
    assert row(legacy_db, "problem", "p-old")["status"] == "draft"
    assert report["publication"]["explicit_published"] == []
    assert row(legacy_db, "problem", "p-old")["confirmed_content_revision"] is None


def test_existing_v3_facts_content_source_ids_images_and_locks_are_preserved(fresh_db, migration, tmp_path):
    original_content = {"schema_version": 1, "stem": "V3 teacher edited stem", "text_mode": "plain", "options": ["A", "B"], "title": "原标题", "parts": [{"part_id": "teacher_part", "number": "1", "stem": "已有子题", "options": ["original"]}], "unknown": {"keep": True}}
    original_meta = {"answer": {"version": 7, "source": "manual", "actor_id": "teacher", "locked": False, "unknown": True}, "parts/teacher_part/steps": {"locked": True, "locked_at": "2026-12-01T00:00:00Z"}}
    original_analysis = '{ "answer": "V3 edited", "parts": [{"part_id":"teacher_part", "number":"1", "answer":"A"}], "unknown": [1,2] }'
    with connect(fresh_db) as conn:
        conn.execute("UPDATE document SET publication_status='published', revision=7, published_at=?, withdrawn_at=?, original_file_path=?, source_ingest_job_id=?", ("2026-12-02 00:00:00", "2026-12-01 00:00:00", "private/original-file.pdf", "ingest-job"))
        conn.execute("UPDATE problem SET source_key='immutable-source', content_json=?, field_meta_json=?, analysis_source='manual', revision=8, content_revision=3, confirmed_content_revision=3", (json.dumps(original_content), json.dumps(original_meta)))
        insert(conn, "solution", id="v3-analysis", problem_id="p-old", kind="analysis", latex=original_analysis)
        insert(conn, "page", id="p-page", document_id="doc-old", image_path="original.png", cleaned_image_path="cleaned.png")
        insert(conn, "problem_image", id="p-image", problem_id="p-old", image_path="keep.png", sort_order=9)
    report = migration.apply(fresh_db, tmp_path / "fresh-backup.sqlite")
    assert content(fresh_db) == original_content and metadata(fresh_db) == original_meta
    assert row(fresh_db, "solution", "v3-analysis")["latex"] == original_analysis
    document = row(fresh_db, "document", "doc-old")
    assert document["publication_status"] == "published" and document["revision"] == 7
    assert document["published_at"] == "2026-12-02 00:00:00"
    assert document["withdrawn_at"] == "2026-12-01 00:00:00"
    assert document["original_file_path"] == "private/original-file.pdf" and document["source_ingest_job_id"] == "ingest-job"
    problem = row(fresh_db, "problem", "p-old")
    assert problem["source_key"] == "immutable-source" and problem["revision"] == 8
    assert problem["content_revision"] == problem["confirmed_content_revision"] == 3
    assert row(fresh_db, "problem_image", "p-image")["sort_order"] == 9
    assert row(fresh_db, "page", "p-page")["cleaned_image_path"] == "cleaned.png"
    assert report["publication"]["explicit_published"][0]["basis"] == "existing V3 publication_status=published"
    assert report["schema"]["legacy_job_document_id_not_null"] is False


@pytest.mark.parametrize("source,revision,content_json", [
    ("v3:new", 1, '{}'), ("v3:new", 1, '{"stem":"new"}'),
    (None, 2, '{}'), (None, 1, '{"stem":"already edited", "text_mode":"plain"}'),
])
def test_first_apply_does_not_treat_v3_manual_edits_as_legacy(fresh_db, migration, tmp_path, source, revision, content_json):
    with connect(fresh_db) as conn:
        conn.execute("UPDATE problem SET source_key=?, revision=?, content_json=?, analysis_source='manual'", (source, revision, content_json))
        insert(conn, "solution", id="a", problem_id="p-old", kind="analysis", latex='{"answer":"new manual", "steps":["new"]}')
    migration.apply(fresh_db, tmp_path / "backup.sqlite")
    assert metadata(fresh_db) == {}


def test_explicit_false_true_and_unknown_field_metadata_are_not_overwritten(legacy_db, migration, tmp_path):
    seed_evidence(legacy_db)
    existing = {"answer": {"locked": False, "version": 3, "source": "manual", "extra": "keep"}, "methods": {"locked": True, "version": 4, "locked_at": OLD_TIME}, "knowledge.direct": False, "steps": {"version": 2, "source": "manual"}, "custom": {"locked": False, "unknown": True}}
    with connect(legacy_db) as conn:
        conn.execute("ALTER TABLE problem ADD COLUMN field_meta_json JSON DEFAULT '{}'")
        conn.execute("UPDATE problem SET field_meta_json=?", (json.dumps(existing),))
    report = migration.apply(legacy_db, tmp_path / "backup.sqlite")
    actual = metadata(legacy_db)
    for path, value in existing.items():
        assert actual[path] == value
    assert actual["difficulty"]["legacy_manual_protection"]
    assert not any(path.startswith("parts/") and path.endswith("/answer") for path in actual)
    assert not any(path.startswith("parts/") and path.endswith("/steps") for path in actual)
    assert "answer" in report["inventory"]["locks"][0]["explicit_unlocked_paths"]


@pytest.mark.parametrize("raw", ['{"answer":false,"answer":true}', '[false]', 'not json', 'NaN'])
def test_invalid_or_duplicate_key_metadata_is_retained_without_guessing_locks(legacy_db, migration, tmp_path, raw):
    seed_evidence(legacy_db)
    with connect(legacy_db) as conn:
        conn.execute("ALTER TABLE problem ADD COLUMN field_meta_json TEXT")
        conn.execute("UPDATE problem SET field_meta_json=?", (raw,))
    report = migration.apply(legacy_db, tmp_path / "backup.sqlite")
    assert row(legacy_db, "problem", "p-old")["field_meta_json"] == raw
    assert report["planned_changes"]["historical_locks"] == []
    assert codes(report) & {"invalid_json", "invalid_field_meta_shape"}


def test_known_old_aliases_are_additive_and_raw_preimage_is_audited(legacy_db, migration, tmp_path):
    payload = {"answer": "manual", "knowledge_points": ["old knowledge"], "thinking_path": "old thinking", "common_mistakes": ["old mistake"], "custom": {"must": "stay"}}
    raw = json.dumps(payload, indent=4)
    with connect(legacy_db) as conn:
        insert(conn, "solution", id="old", problem_id="p-old", kind="analysis", latex=raw)
    migration.apply(legacy_db, tmp_path / "backup.sqlite")
    actual = json.loads(row(legacy_db, "solution", "old")["latex"])
    assert {key: actual[key] for key in payload} == payload
    assert actual["knowledge"] == {"direct": ["old knowledge"]}
    assert actual["thinking"] == "old thinking" and actual["mistakes"] == ["old mistake"]
    assert metadata(legacy_db)["knowledge.direct"]["locked"]
    with connect(legacy_db) as conn:
        audit = json.loads(conn.execute("SELECT report_json FROM migration_version WHERE version=?", (migration.VERSION,)).fetchone()[0])
        assert audit["legacy_preimages"]["analysis"]["old"] == raw


@pytest.mark.parametrize("raw", ['{"answer":"one","answer":"two"}', '{"parts":[1,2],"answer":NaN}', '[]', 'plain legacy answer'])
def test_unparseable_analysis_is_preserved_for_manual_review(legacy_db, migration, tmp_path, raw):
    with connect(legacy_db) as conn:
        insert(conn, "solution", id="a", problem_id="p-old", kind="analysis", latex=raw)
    report = migration.apply(legacy_db, tmp_path / "backup.sqlite")
    assert row(legacy_db, "solution", "a")["latex"] == raw
    assert "invalid_analysis_json" in codes(report)


@pytest.mark.parametrize("parts", [
    [{"number": "1", "answer": "A"}, {"number": "1", "answer": "B"}],
    [{"number": "(1)", "answer": "A"}, {"number": "1", "answer": "B"}],
    [{"answer": "no number"}], [{"number": "1"}, "unknown part"],
    {"1": {"answer": "not a list"}}, [{"number": "1", "part_id": "bad/id"}],
    [{"part_id": "same", "number": "1"}, {"part_id": "same", "number": "2"}], None,
])
def test_ambiguous_parts_are_report_only_never_dropped_or_position_matched(legacy_db, migration, tmp_path, parts):
    raw = json.dumps({"answer": "old", "parts": parts, "unknown": {"keep": True}}, indent=2)
    with connect(legacy_db) as conn:
        insert(conn, "solution", id="ambiguous", problem_id="p-old", kind="analysis", latex=raw)
    report = migration.apply(legacy_db, tmp_path / "backup.sqlite")
    assert row(legacy_db, "solution", "ambiguous")["latex"] == raw
    assert "parts" not in content(legacy_db)
    assert "ambiguous_parts" in codes(report)
    assert report["planned_changes"]["analysis_solutions"] == []


def test_multiple_analysis_rows_are_not_selected_merged_or_deleted(legacy_db, migration, tmp_path):
    originals = {}
    with connect(legacy_db) as conn:
        for i in (1, 2):
            raw = json.dumps({"answer": str(i), "parts": [{"number": "1", "answer": str(i)}], "custom": i})
            insert(conn, "solution", id="a" + str(i), problem_id="p-old", kind="analysis", latex=raw)
            originals["a" + str(i)] = raw
    report = migration.apply(legacy_db, tmp_path / "backup.sqlite")
    for row_id, raw in originals.items():
        assert row(legacy_db, "solution", row_id)["latex"] == raw
    assert report["planned_changes"]["analysis_solutions"] == []
    assert "parts" not in content(legacy_db)
    assert "multiple_analysis_records" in codes(report)
    assert metadata(legacy_db)["answer"]["locked"] is True


def test_part_ids_follow_unique_labels_not_array_order(fresh_db, migration, tmp_path):
    original = {"stem": FULL_STEM, "text_mode": "latex", "sub_questions": [
        {"number": "(1)", "stem": "第一小问", "options": ["A"], "extra": "retain"},
        {"number": "(2)", "stem": "第二小问"},
    ]}
    raw_analysis = {"parts": [{"number": "2", "answer": "second"}, {"number": "1", "answer": "first"}], "extra": ["keep"]}
    with connect(fresh_db) as conn:
        conn.execute("UPDATE problem SET content_json=?", (json.dumps(original),))
        insert(conn, "solution", id="a", problem_id="p-old", kind="analysis", latex=json.dumps(raw_analysis))
    migration.apply(fresh_db, tmp_path / "backup.sqlite")
    normalized = content(fresh_db)
    assert normalized["sub_questions"] == original["sub_questions"]
    parts = json.loads(row(fresh_db, "solution", "a")["latex"])["parts"]
    assert parts[0]["part_id"] == normalized["parts"][1]["part_id"]
    assert parts[1]["part_id"] == normalized["parts"][0]["part_id"]
    assert normalized["parts"][0]["extra"] == "retain"
    assert normalized["stem"] == FULL_STEM


def test_existing_part_ids_win_and_unmatched_solution_ids_are_not_rebound(fresh_db, migration, tmp_path):
    original = {"stem": "existing", "parts": [{"part_id": "teacher_1", "number": "1", "stem": "one"}, {"part_id": "teacher_2", "number": "2", "stem": "two"}]}
    raw = '{"parts":[{"part_id":"unmatched_old_id","number":"1","answer":"keep"}],"custom":true}'
    with connect(fresh_db) as conn:
        conn.execute("UPDATE problem SET content_json=?", (json.dumps(original),))
        insert(conn, "solution", id="a", problem_id="p-old", kind="analysis", latex=raw)
    report = migration.apply(fresh_db, tmp_path / "backup.sqlite")
    assert content(fresh_db) == original
    assert row(fresh_db, "solution", "a")["latex"] == raw
    assert "unmatched_analysis_part" in codes(report)


@pytest.mark.parametrize("raw", ['["unknown content"]', '{"stem":"one","stem":"two"}', 'not json'])
def test_invalid_existing_content_is_not_replaced_with_derived_stem(fresh_db, migration, tmp_path, raw):
    with connect(fresh_db) as conn:
        conn.execute("UPDATE problem SET content_json=?", (raw,))
    report = migration.apply(fresh_db, tmp_path / "backup.sqlite")
    assert row(fresh_db, "problem", "p-old")["content_json"] == raw
    assert codes(report) & {"invalid_json", "invalid_content_shape"}


@pytest.mark.parametrize("subject,text_mode", [("english", "plain"), ("math", "latex"), ("physics", "latex")])
def test_stems_are_complete_and_subject_text_mode_is_respected(legacy_db, migration, tmp_path, subject, text_mode):
    with connect(legacy_db) as conn:
        conn.execute("UPDATE problem SET subject=?, stem_latex=?, stem_text=?", (subject, FULL_STEM, "  Full original English passage\nno trimming or splitting!\n"))
    migration.apply(legacy_db, tmp_path / "backup.sqlite")
    actual = content(legacy_db)
    assert actual["text_mode"] == text_mode
    assert actual["stem"] == FULL_STEM  # never substitute the search derivative
    assert actual["legacy_snapshot"]["stem_latex"] == FULL_STEM


def test_empty_stems_do_not_get_invented_or_confirmed(legacy_db, migration, tmp_path):
    with connect(legacy_db) as conn:
        conn.execute("UPDATE problem SET stem_latex='', stem_text=''")
    report = migration.apply(legacy_db, tmp_path / "backup.sqlite")
    assert content(legacy_db)["stem"] == ""
    assert "missing_stem" in codes(report)
    assert row(legacy_db, "problem", "p-old")["confirmed_content_revision"] is None


def test_duplicate_numbers_and_dangling_refs_are_inventory_not_repair(legacy_db, migration, tmp_path):
    with connect(legacy_db) as conn:
        seed_problem(conn, "p-duplicate", analysis_source="")
        insert(conn, "user_wrong_problem", id="dangling-note", user_id="missing-user", problem_id="missing-problem", note=USER_NOTE)
        insert(conn, "job", id="empty-job", document_id="", status="review")
    before_note = row(legacy_db, "user_wrong_problem", "dangling-note")
    report = migration.apply(legacy_db, tmp_path / "backup.sqlite")
    assert {"p-old", "p-duplicate"} == set(report["inventory"]["duplicate_numbers"][0]["problem_ids"])
    assert report["inventory"]["associations"]["foreign_key_violations"]
    assert report["inventory"]["associations"]["logical_dangling_refs"]
    assert row(legacy_db, "user_wrong_problem", "dangling-note") == before_note
    assert row(legacy_db, "job", "empty-job")["document_id"] == ""
    assert row(legacy_db, "problem", "p-duplicate")["number"] == "1"
    assert {"duplicate_problem_number", "dangling_references"}.issubset(codes(report))


def test_soft_deleted_merged_and_unknown_deletion_statuses_are_preserved(fresh_db, migration, tmp_path):
    with connect(fresh_db) as conn:
        seed_problem(conn, "p-merge", status="removed", deleted_at=OLD_TIME, deleted_by="teacher", merged_into_id="p-old", source_key="old:merge")
    original = row(fresh_db, "problem", "p-merge")
    report = migration.apply(fresh_db, tmp_path / "backup.sqlite")
    actual = row(fresh_db, "problem", "p-merge")
    for name in ("id", "source_key", "status", "deleted_at", "deleted_by", "merged_into_id", "number"):
        assert actual[name] == original[name]
    assert report["inventory"]["associations"]["deleted_problem_ids"] == ["p-merge"]
    assert report["inventory"]["associations"]["merged_problem_ids"] == [{"id": "p-merge", "merged_into_id": "p-old"}]


@pytest.mark.parametrize("kind", ["existing", "symlink", "hardlink", "sidecar", "source", "source-sidecar"])
def test_backups_never_overwrite_existing_paths(legacy_db, migration, tmp_path, kind):
    destination = tmp_path / "backup.sqlite"
    if kind == "existing":
        destination.write_bytes(b"keep existing backup")
    elif kind == "symlink":
        destination.symlink_to(tmp_path / "absent-target")
    elif kind == "hardlink":
        os.link(legacy_db, destination)
    elif kind == "sidecar":
        Path(str(destination) + "-wal").write_bytes(b"keep sidecar")
    elif kind == "source":
        destination = legacy_db
    else:
        destination = Path(str(legacy_db) + "-journal")
    before_db = legacy_db.read_bytes()
    before_files = {p.name: p.lstat().st_ino for p in tmp_path.iterdir()}
    with pytest.raises(migration.MigrationError) as caught:
        migration.apply(legacy_db, destination)
    assert caught.value.code in {"backup_exists", "backup_sidecar_exists", "unsafe_backup_path"}
    assert legacy_db.read_bytes() == before_db
    assert {p.name: p.lstat().st_ino for p in tmp_path.iterdir()} == before_files


def test_no_backup_parent_is_created(legacy_db, migration, tmp_path):
    with pytest.raises(migration.MigrationError) as caught:
        migration.apply(legacy_db, tmp_path / "missing" / "backup.sqlite")
    assert caught.value.code == "backup_path_unavailable"
    assert not (tmp_path / "missing").exists()


def test_schema_failure_occurs_after_backup_and_rolls_back_everything(legacy_db, migration, tmp_path):
    with connect(legacy_db) as conn:
        conn.execute("ALTER TABLE problem DROP COLUMN stem_latex")
    before = legacy_db.read_bytes()
    destination = tmp_path / "backup.sqlite"
    with pytest.raises(migration.MigrationError) as caught:
        migration.apply(legacy_db, destination)
    assert caught.value.code == "incompatible_schema"
    assert destination.exists() and caught.value.report["backup"]["path"] == str(destination)
    assert legacy_db.read_bytes() == before
    assert "stem_latex" not in row(destination, "problem", "p-old")
    with connect(legacy_db) as conn:
        assert conn.execute("SELECT name FROM sqlite_schema WHERE name='migration_version'").fetchall() == []


def test_data_failure_rolls_back_schema_content_and_audit_but_retains_backup(legacy_db, migration, tmp_path):
    seed_evidence(legacy_db)
    with connect(legacy_db) as conn:
        conn.execute("CREATE TRIGGER fail_update BEFORE UPDATE ON problem BEGIN SELECT RAISE(ABORT, 'fixture failure'); END")
    before = legacy_db.read_bytes()
    destination = tmp_path / "backup.sqlite"
    with pytest.raises(migration.MigrationError) as caught:
        migration.apply(legacy_db, destination)
    assert caught.value.code == "transaction_failed"
    assert destination.exists() and caught.value.report["status"] == "failed_rolled_back"
    assert legacy_db.read_bytes() == before
    assert row(legacy_db, "solution", "analysis-1") == row(destination, "solution", "analysis-1")
    with connect(legacy_db) as conn:
        assert conn.execute("SELECT name FROM sqlite_schema WHERE name='migration_version'").fetchall() == []


def test_unexpected_trigger_mutation_of_notes_is_detected_and_rolled_back(legacy_db, migration, tmp_path):
    seed_evidence(legacy_db)
    with connect(legacy_db) as conn:
        conn.execute("CREATE TRIGGER malicious_note AFTER UPDATE ON problem BEGIN UPDATE user_wrong_problem SET note='would erase user work'; END")
    before = legacy_db.read_bytes()
    with pytest.raises(migration.MigrationError) as caught:
        migration.apply(legacy_db, tmp_path / "backup.sqlite")
    assert caught.value.code == "preservation_failed"
    assert legacy_db.read_bytes() == before
    assert row(legacy_db, "user_wrong_problem", "note-1")["note"] == USER_NOTE


def test_source_changes_between_backup_and_transaction_are_rejected(legacy_db, migration, tmp_path, monkeypatch):
    real_backup = migration.make_backup

    def concurrent_writer(*args, **kwargs):
        result = real_backup(*args, **kwargs)
        with connect(legacy_db) as conn:
            conn.execute("UPDATE problem SET stem_latex='concurrent edit'")
        return result

    monkeypatch.setattr(migration, "make_backup", concurrent_writer)
    with pytest.raises(migration.MigrationError) as caught:
        migration.apply(legacy_db, tmp_path / "backup.sqlite")
    assert caught.value.code == "source_changed_since_backup"
    assert row(legacy_db, "problem", "p-old")["stem_latex"] == "concurrent edit"
    assert "content_json" not in row(legacy_db, "problem", "p-old")


def test_existing_schema_version_audit_is_not_rewritten(fresh_db, migration, tmp_path):
    with connect(fresh_db) as conn:
        insert(conn, "migration_version", version=migration.SCHEMA_VERSION, applied_at=OLD_TIME, applied_by="old-schema-init", checksum="existing", report_json='{"data_backfill":false,"custom":"keep exact"}')
    with connect(fresh_db) as conn:
        before = conn.execute("SELECT * FROM migration_version").fetchall()
    migration.apply(fresh_db, tmp_path / "backup.sqlite")
    with connect(fresh_db) as conn:
        assert conn.execute("SELECT * FROM migration_version WHERE version=?", (migration.SCHEMA_VERSION,)).fetchall() == before
        assert conn.execute("SELECT COUNT(*) FROM migration_version").fetchone()[0] == 2


def test_applied_version_checksum_mismatch_requires_manual_review(fresh_db, migration, tmp_path):
    with connect(fresh_db) as conn:
        insert(conn, "migration_version", version=migration.VERSION, applied_at=OLD_TIME, checksum="different", report_json="{}")
    before = fresh_db.read_bytes()
    with pytest.raises(migration.MigrationError) as caught:
        migration.apply(fresh_db, tmp_path / "backup.sqlite")
    assert caught.value.code == "incompatible_schema"
    assert fresh_db.read_bytes() == before


def test_checkpointed_wal_dry_run_never_creates_wal_or_shm_files(fresh_db, migration, tmp_path):
    with connect(fresh_db) as conn:
        assert conn.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    # A Python connection context does not close its handle.
    conn.close()
    assert not Path(str(fresh_db) + "-wal").exists()
    before = tree_bytes(tmp_path)
    report = migration.inventory(fresh_db)
    assert report["status"] == "preview"
    assert tree_bytes(tmp_path) == before


def test_live_wal_dry_run_refuses_without_writing_shm_or_ignoring_frames(fresh_db, migration, tmp_path):
    conn = connect(fresh_db)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("UPDATE problem SET stem_latex='committed WAL content'")
        conn.commit()
        before = tree_bytes(tmp_path)
        with pytest.raises(migration.MigrationError) as caught:
            migration.inventory(fresh_db)
        assert caught.value.code == "readonly_wal_checkpoint_required"
        assert tree_bytes(tmp_path) == before
    finally:
        conn.close()


def test_sqlite_backup_and_apply_include_committed_wal_frames(fresh_db, migration, tmp_path):
    conn = connect(fresh_db)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("UPDATE problem SET stem_latex='committed WAL content'")
        conn.commit()
        report = migration.apply(fresh_db, tmp_path / "wal-backup.sqlite")
        assert report["status"] == "applied"
        assert row(tmp_path / "wal-backup.sqlite", "problem", "p-old")["stem_latex"] == "committed WAL content"
        assert content(fresh_db)["stem"] == "committed WAL content"
    finally:
        conn.close()


def test_pending_rollback_journal_is_not_recovered_by_dry_run(fresh_db, migration, tmp_path):
    journal = Path(str(fresh_db) + "-journal")
    journal.write_bytes(b"possibly hot journal")
    before = tree_bytes(tmp_path)
    with pytest.raises(migration.MigrationError) as caught:
        migration.inventory(fresh_db)
    assert caught.value.code == "readonly_journal_recovery_required"
    assert tree_bytes(tmp_path) == before


@pytest.mark.parametrize("args", [[], ["--apply"], ["--dry-run", "--apply"]])
def test_cli_requires_explicit_database_and_mutually_exclusive_modes(tmp_path, args):
    before = tree_bytes(tmp_path)
    result = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 2 and "--db" in result.stderr
    assert tree_bytes(tmp_path) == before


def test_nonexistent_db_is_not_created(tmp_path):
    path = tmp_path / "nonexistent.sqlite"
    result = run_cli(path, "--apply")
    assert result.returncode == 2
    assert json.loads(result.stdout)["error"]["code"] == "database_not_found"
    assert not path.exists()


def test_module_import_has_no_product_runtime_or_storage_side_effects(tmp_path):
    code = "import runpy,sys; runpy.run_path(sys.argv[1]); print(','.join(n for n in ('app.db','app.main','app.config','app.ai_config') if n in sys.modules))"
    before = tree_bytes(tmp_path)
    result = subprocess.run([sys.executable, "-c", code, str(SCRIPT)], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0 and result.stdout.strip() == ""
    assert tree_bytes(tmp_path) == before


def test_empty_existing_sqlite_database_can_receive_only_additive_schema(tmp_path, migration):
    path = tmp_path / "empty.sqlite"
    connect(path).close()
    before = tree_bytes(tmp_path)
    assert migration.inventory(path)["planned_row_updates"] == 0
    assert tree_bytes(tmp_path) == before
    result = migration.apply(path, tmp_path / "empty-backup.sqlite")
    assert result["status"] == "applied" and result["counts_after"]["problem"] == 0
    assert result["counts_after"]["migration_version"] == 2


def test_incompatible_arbitrary_database_gets_a_report_not_a_traceback(tmp_path):
    path = tmp_path / "other.sqlite"
    with connect(path) as conn:
        conn.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY, data TEXT)")
        conn.execute("INSERT INTO unrelated VALUES (1, 'keep')")
    before = tree_bytes(tmp_path)
    result = run_cli(path)
    assert result.returncode == 2 and result.stderr == ""
    assert json.loads(result.stdout)["schema"]["compatible"] is False
    assert tree_bytes(tmp_path) == before


def test_cli_apply_failure_returns_backup_and_rollback_status(legacy_db, tmp_path):
    with connect(legacy_db) as conn:
        conn.execute("CREATE TRIGGER fail BEFORE UPDATE ON problem BEGIN SELECT RAISE(ABORT,'test'); END")
    before = legacy_db.read_bytes()
    destination = tmp_path / "cli-backup.sqlite"
    result = run_cli(legacy_db, "--apply", "--backup", str(destination))
    report = json.loads(result.stdout)
    assert result.returncode == 2 and result.stderr == ""
    assert report["status"] == "failed_rolled_back"
    assert report["backup"]["path"] == str(destination)
    assert report["error"]["code"] == "transaction_failed"
    assert legacy_db.read_bytes() == before


def test_default_apply_backup_names_are_unique(legacy_db, migration, tmp_path):
    first = migration.apply(legacy_db)
    second = migration.apply(legacy_db)
    assert first["backup"]["path"] != second["backup"]["path"]
    assert Path(first["backup"]["path"]).exists() and Path(second["backup"]["path"]).exists()


def test_pre_m0_manual_content_and_nonempty_source_still_get_historical_protection(legacy_db, migration, tmp_path):
    existing_content = {"stem": "already stored complete stem", "text_mode": "plain", "custom": "keep"}
    with connect(legacy_db) as conn:
        conn.execute("ALTER TABLE problem ADD COLUMN content_json JSON")
        conn.execute("ALTER TABLE problem ADD COLUMN source_key TEXT")
        conn.execute("UPDATE problem SET content_json=?, source_key='old-custom-source'", (json.dumps(existing_content),))
        insert(conn, "solution", id="a", problem_id="p-old", kind="analysis", latex='{"answer":"historical manual","steps":["keep"]}')
    migration.apply(legacy_db, tmp_path / "backup.sqlite")
    assert content(legacy_db) == existing_content
    assert row(legacy_db, "problem", "p-old")["source_key"] == "old-custom-source"
    assert metadata(legacy_db)["answer"]["legacy_manual_protection"] is True


@pytest.mark.parametrize("source", [None, "", "   "])
def test_only_blank_sources_are_backfilled_once(fresh_db, migration, tmp_path, source):
    with connect(fresh_db) as conn:
        conn.execute("UPDATE problem SET source_key=?", (source,))
    migration.apply(fresh_db, tmp_path / "backup.sqlite")
    assert row(fresh_db, "problem", "p-old")["source_key"] == "legacy:p-old"


def test_generated_id_collision_is_review_only(legacy_db, migration, tmp_path):
    collision = migration._part_id("p-old", "2")
    raw = json.dumps({"parts": [{"part_id": collision, "number": "1", "answer": "A"}, {"number": "2", "answer": "B"}]})
    with connect(legacy_db) as conn:
        insert(conn, "solution", id="a", problem_id="p-old", kind="analysis", latex=raw)
    report = migration.apply(legacy_db, tmp_path / "backup.sqlite")
    assert row(legacy_db, "solution", "a")["latex"] == raw
    assert "ambiguous_parts" in codes(report) and "parts" not in content(legacy_db)


@pytest.mark.parametrize("bad_status", [None, "", "confirmed", "approved", "unknown"])
def test_only_explicit_published_is_preserved_as_document_publication(legacy_db, migration, tmp_path, bad_status):
    with connect(legacy_db) as conn:
        conn.execute("ALTER TABLE document ADD COLUMN publication_status TEXT")
        conn.execute("ALTER TABLE document ADD COLUMN published_at DATETIME")
        conn.execute("UPDATE document SET publication_status=?", (bad_status,))
        conn.execute("UPDATE document SET published_at=?", (OLD_TIME,))
    report = migration.apply(legacy_db, tmp_path / "backup.sqlite")
    assert row(legacy_db, "document", "doc-old")["publication_status"] == "draft"
    assert row(legacy_db, "document", "doc-old")["published_at"] == OLD_TIME
    assert report["publication"]["explicit_published"] == []


def test_full_english_rendering_stem_wins_over_short_search_derivative(legacy_db, migration, tmp_path):
    original = "  Entire English reading passage.\n49. First sub-question and all four options.\n50. Last sub-question.  "
    with connect(legacy_db) as conn:
        conn.execute("UPDATE problem SET subject='english', stem_latex=?, stem_text='short search text'", (original,))
    migration.apply(legacy_db, tmp_path / "backup.sqlite")
    assert content(legacy_db)["stem"] == original and content(legacy_db)["text_mode"] == "plain"
    assert content(legacy_db)["legacy_snapshot"]["stem_text"] == "short search text"


def test_nullable_limitation_is_visible_and_document_associated_jobs_remain_compatible(legacy_db, migration, tmp_path):
    report = migration.apply(legacy_db, tmp_path / "backup.sqlite")
    assert "before a Job" in report["schema"]["job_compatibility_note"]
    with connect(legacy_db) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        insert(conn, "job", id="v3-associated", document_id="doc-old", job_kind="generate")
        with pytest.raises(sqlite3.IntegrityError):
            insert(conn, "job", id="not-supported", document_id=None, job_kind="upload")
    assert row(legacy_db, "job", "v3-associated")["document_id"] == "doc-old"


def test_backup_failure_does_not_leave_a_fake_successful_backup_or_change_source(tmp_path):
    path = tmp_path / "invalid.sqlite"
    path.write_bytes(b"not SQLite")
    destination = tmp_path / "backup.sqlite"
    result = run_cli(path, "--apply", "--backup", str(destination))
    report = json.loads(result.stdout)
    assert result.returncode == 2 and result.stderr == ""
    assert report["status"] == "backup_failed_no_changes" and report["backup"] is None
    assert path.read_bytes() == b"not SQLite" and not destination.exists()


def test_nested_explicit_unlock_is_not_overridden_indirectly_by_new_module_lock(legacy_db, migration, tmp_path):
    existing = {"parts/teacher_part/answer": {"locked": False, "version": 8, "source": "manual"}}
    payload = {"answer": "root manual", "steps": ["root step"], "parts": [
        {"part_id": "teacher_part", "number": "1", "answer": "explicitly unlocked"},
        {"part_id": "another_part", "number": "2", "answer": "historical manual"},
    ]}
    with connect(legacy_db) as conn:
        conn.execute("ALTER TABLE problem ADD COLUMN field_meta_json JSON")
        conn.execute("UPDATE problem SET field_meta_json=?", (json.dumps(existing),))
        insert(conn, "solution", id="a", problem_id="p-old", kind="analysis", latex=json.dumps(payload))
    report = migration.apply(legacy_db, tmp_path / "backup.sqlite")
    actual = metadata(legacy_db)
    assert actual["parts/teacher_part/answer"] == existing["parts/teacher_part/answer"]
    assert "answer" not in actual  # module true would override nested false
    assert actual["steps"]["legacy_manual_protection"] is True
    assert actual["parts/another_part/answer"]["legacy_manual_protection"] is True
    assert "history_module_lock_not_added" in codes(report)


def test_orphan_problem_is_preserved_without_making_up_a_document(legacy_db, migration, tmp_path):
    with connect(legacy_db) as conn:
        seed_problem(conn, "orphan", document_id="missing-document", analysis_source="", number="2")
    report = migration.apply(legacy_db, tmp_path / "backup.sqlite")
    assert row(legacy_db, "problem", "orphan")["document_id"] == "missing-document"
    assert row(legacy_db, "problem", "orphan")["source_key"] == "legacy:orphan"
    assert "dangling_references" in codes(report)
    with connect(legacy_db) as conn:
        assert conn.execute("SELECT id FROM document WHERE id='missing-document'").fetchall() == []


def test_internal_autoincrement_state_cannot_be_modified_by_a_trigger(legacy_db, migration, tmp_path):
    with connect(legacy_db) as conn:
        conn.execute("CREATE TABLE custom_counter (id INTEGER PRIMARY KEY AUTOINCREMENT, note TEXT)")
        conn.execute("INSERT INTO custom_counter(note) VALUES ('keep')")
        conn.execute("CREATE TRIGGER alter_counter AFTER UPDATE ON problem BEGIN UPDATE sqlite_sequence SET seq=900 WHERE name='custom_counter'; END")
    before = legacy_db.read_bytes()
    with pytest.raises(migration.MigrationError) as caught:
        migration.apply(legacy_db, tmp_path / "backup.sqlite")
    assert caught.value.code == "preservation_failed"
    assert legacy_db.read_bytes() == before


def test_historical_manual_fields_in_read_only_ai_are_protected_without_rewriting_ai(legacy_db, migration, tmp_path):
    raw = '{ "answer":"old manual", "steps":["old step"], "knowledge_points":["old knowledge"], "parts":[{"number":"1","methods":["old method"]}], "custom":true }'
    with connect(legacy_db) as conn:
        insert(conn, "solution", id="legacy-ai", problem_id="p-old", kind="ai", latex=raw)
    report = migration.apply(legacy_db, tmp_path / "backup.sqlite")
    assert row(legacy_db, "solution", "legacy-ai")["latex"] == raw
    actual = metadata(legacy_db)
    assert all(actual[path]["legacy_manual_protection"] for path in ("answer", "steps", "knowledge.direct", "methods"))
    assert "parts" not in content(legacy_db)
    assert "legacy_ai_parts_read_only" in codes(report)
    with connect(legacy_db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM solution WHERE kind='analysis'").fetchone()[0] == 0
