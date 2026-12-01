"""SQLAlchemy engine / session。测试通过 RB_DB_PATH 指向临时文件。"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from .config import DB_PATH
from .models import Base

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


def init_db() -> None:
    Base.metadata.create_all(engine)
    _migrate_tag_columns()
    _migrate_job_columns()
    _migrate_problem_columns()
    _migrate_document_columns()
    _migrate_job_log_columns()
    _migrate_ai_usage_columns()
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
