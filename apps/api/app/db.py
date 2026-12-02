"""SQLAlchemy engine / session。测试通过 RB_DB_PATH 指向临时文件。"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import CreateColumn

from .config import DB_PATH
from .models import Base, MigrationVersion

DB_PATH.parent.mkdir(parents=True, exist_ok=True)

engine = create_engine(
    f"sqlite:///{DB_PATH}",
    connect_args={"check_same_thread": False, "timeout": 30},
    future=True,
)


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_connection, _connection_record) -> None:
    """WAL + busy_timeout：后台 worker 与 API 并发写同一库时不再直接报 database is locked。"""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=30000")
    cursor.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)

# 知识图谱字段：老库无 alembic，启动时按需 ALTER TABLE 补齐。
TAG_COLUMNS: tuple[tuple[str, str], ...] = (
    ("external_id", "VARCHAR(64)"),
    ("subject", "VARCHAR(16)"),
    ("domain", "VARCHAR(32)"),
    ("grade", "INTEGER"),
    ("semester", "VARCHAR(8)"),
    ("chapter", "VARCHAR(255)"),
    ("topic_type", "VARCHAR(16)"),
    ("description", "TEXT"),
    ("mastery_json", "JSON"),
    ("diagnostic_json", "JSON"),
    ("standards_json", "JSON"),
)

# Job 表新增字段（v2 功能）
JOB_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("parent_job_id", "VARCHAR(32)", "NULL"),
    ("job_kind", "VARCHAR(32)", "NULL"),
    ("token_input", "INTEGER", "0"),
    ("token_output", "INTEGER", "0"),
    ("payload_path", "VARCHAR(512)", "''"),  # v2: 统一指向 data/jobs/<id>/
)

# Problem 表新增字段（v2 功能）
PROBLEM_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("section", "VARCHAR(128)", "''"),
    ("number", "VARCHAR(16)", "''"),
    ("analysis_status", "VARCHAR(16)", "'pending'"),
    ("review_status", "VARCHAR(16)", "'unreviewed'"),
    ("analyzed_at", "DATETIME", "NULL"),
    ("reviewed_at", "DATETIME", "NULL"),
    ("is_wrong", "BOOLEAN", "0"),
    ("analysis_source", "VARCHAR(16)", "''"),
    ("analysis_queued_at", "DATETIME", "NULL"),  # v2: 任务恢复去重
)

# Document 表新增字段（v2 统一导入模式）
DOCUMENT_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("import_mode", "VARCHAR(16)", "'legacy'"),  # "full" | "wrong" | "legacy"
)

# 只补明确结构，不回填内容、不根据旧 confirmed/任务完成/年龄发布。
# DDL 从 ORM 编译，避免共享列的 SQL 类型/默认值出现第二套定义。
V3_SCHEMA_VERSION = "v3-m0-additive-schema"
V3_COLUMNS: dict[str, tuple[str, ...]] = {
    "document": (
        "publication_status", "revision", "created_by", "published_at", "withdrawn_at",
        "archived_at", "archived_by", "updated_at", "original_file_path", "source_ingest_job_id",
    ),
    "page": ("cleaned_image_path",),
    "problem": (
        "source_key", "order_index", "content_json", "revision", "content_revision",
        "confirmed_content_revision", "field_meta_json", "updated_at", "deleted_at",
        "deleted_by", "merged_into_id",
    ),
    "problem_image": ("sort_order",),
    "job": (
        "operation_id", "current_run_id", "problem_id", "retry_of_job_id", "queued_at",
        "started_at", "finished_at", "heartbeat_at", "stage_started_at", "work_unit_type",
        "work_units_total", "work_units_succeeded", "work_units_failed", "work_units_skipped",
    ),
    "job_log": ("operation_id", "run_id", "event_type", "data_json"),
    "ai_usage_log": (
        "operation_id", "call_id", "run_id", "problem_id", "attempt_no", "request_started_at",
        "request_finished_at", "status", "http_status", "provider_request_id", "response_id",
        "record_kind", "usage_known", "usage_json", "pricing_snapshot", "billing_policy",
        "cost_currency", "estimated_cost", "debug_path", "parse_status", "application_status",
        "business_status", "operation_started_at", "operation_kind", "document_name",
        "problem_number", "prompt_version", "prompt_hash", "request_snapshot_json",
        "response_snapshot_json",
    ),
}


def _migrate_tag_columns() -> None:
    with engine.begin() as conn:
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(tag)")}
        for name, ddl in TAG_COLUMNS:
            if name not in existing:
                conn.exec_driver_sql(f"ALTER TABLE tag ADD COLUMN {name} {ddl}")
        conn.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_tag_external_id ON tag(external_id)"
        )


def _migrate_job_columns() -> None:
    """迁移 Job 表新增字段"""
    with engine.begin() as conn:
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(job)")}
        for name, ddl, default in JOB_COLUMNS:
            if name not in existing:
                conn.exec_driver_sql(f"ALTER TABLE job ADD COLUMN {name} {ddl} DEFAULT {default}")


def _migrate_problem_columns() -> None:
    """迁移 Problem 表新增字段"""
    with engine.begin() as conn:
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(problem)")}
        for name, ddl, default in PROBLEM_COLUMNS:
            if name not in existing:
                conn.exec_driver_sql(f"ALTER TABLE problem ADD COLUMN {name} {ddl} DEFAULT {default}")


def _migrate_document_columns() -> None:
    """迁移 Document 表新增字段（v2 统一导入模式）"""
    with engine.begin() as conn:
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(document)")}
        for name, ddl, default in DOCUMENT_COLUMNS:
            if name not in existing:
                conn.exec_driver_sql(f"ALTER TABLE document ADD COLUMN {name} {ddl} DEFAULT {default}")


def _migrate_job_log_columns() -> None:
    """job_log.created_at：旧库建表时带该列（NOT NULL），新库没有，统一补齐以免插入失败。"""
    with engine.begin() as conn:
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(job_log)")}
        if "created_at" not in existing:
            conn.exec_driver_sql("ALTER TABLE job_log ADD COLUMN created_at DATETIME")


def _migrate_ai_usage_columns() -> None:
    """Add task correlation to existing AI usage logs."""
    with engine.begin() as conn:
        existing = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(ai_usage_log)")}
        if "job_id" not in existing:
            conn.exec_driver_sql("ALTER TABLE ai_usage_log ADD COLUMN job_id VARCHAR(32)")
        conn.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS ix_ai_usage_log_job_id ON ai_usage_log(job_id)"
        )


def ensure_v3_schema(target_engine: Engine | None = None) -> dict[str, list[str]]:
    """幂等、仅加法的 M0 schema 扩展，可对隔离旧库直接测试。

    新库的 Job.document_id 可空且不设 document FK。SQLite 旧库若有 NOT NULL，
    需要后续显式、备份后的表重建；启动不能暗中重建或改写旧空字符串。
    本版本标记只表示补列，不代表规范 JSON/历史人工锁/发布证据迁移已完成。
    """
    bind = target_engine if target_engine is not None else engine
    Base.metadata.create_all(bind)
    added: dict[str, list[str]] = {}
    with bind.begin() as conn:
        for table_name, column_names in V3_COLUMNS.items():
            table = Base.metadata.tables[table_name]
            existing = {
                row[1] for row in conn.exec_driver_sql(f'PRAGMA table_info("{table_name}")')
            }
            added[table_name] = []
            for name in column_names:
                if name in existing:
                    continue
                ddl = str(CreateColumn(table.c[name]).compile(dialect=bind.dialect))
                conn.exec_driver_sql(f'ALTER TABLE "{table_name}" ADD COLUMN {ddl}')
                existing.add(name)
                added[table_name].append(name)
            for index in table.indexes:
                if all(column.name in existing for column in index.columns):
                    index.create(conn, checkfirst=True)

        job_columns = {
            row[1]: row for row in conn.exec_driver_sql('PRAGMA table_info("job")')
        }
        legacy_job_requires_rebuild = bool(job_columns["document_id"][3])
        conn.execute(
            sqlite_insert(MigrationVersion.__table__)
            .values(
                version=V3_SCHEMA_VERSION,
                applied_by="schema_init",
                report_json={
                    "scope": "additive_schema_only",
                    "data_backfill": False,
                    "legacy_job_requires_nullable_rebuild": legacy_job_requires_rebuild,
                    "added_columns": added,
                },
            )
            .on_conflict_do_nothing(index_elements=["version"])
        )
    return added


def init_db() -> None:
    Base.metadata.create_all(engine)
    _migrate_tag_columns()
    _migrate_job_columns()
    _migrate_problem_columns()
    _migrate_document_columns()
    _migrate_job_log_columns()
    _migrate_ai_usage_columns()
    ensure_v3_schema()
    from .ai_config import migrate_and_secure

    with SessionLocal() as session:
        migrate_and_secure(session)


def get_session() -> Iterator[Session]:
    """FastAPI 依赖注入用。后台任务禁止使用它，必须自建 SessionLocal()。"""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
