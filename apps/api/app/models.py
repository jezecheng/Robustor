"""ORM 表定义 —— 全项目唯一来源。共享 V3 契约由基础 owner 维护。

数据库时间继续保存 naive UTC；API 的时区规范化在 schemas.py。
发布只由 Document.publication_status 决定，不由旧 Problem.status 推断。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def new_id() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.utcnow()


class Base(DeclarativeBase):
    pass


class Document(Base):
    """一个 PDF = 一个 document；同次多文件上传由 AiOperation 分组。"""

    __tablename__ = "document"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    subject: Mapped[str] = mapped_column(String(32), default="math", index=True)
    source_name: Mapped[str] = mapped_column(String(255), default="")
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    import_mode: Mapped[str] = mapped_column(String(16), default="legacy")  # "full" | "wrong" | "legacy"
    publication_status: Mapped[str] = mapped_column(
        String(16), default="draft", server_default="draft", index=True
    )  # 唯一发布权威：draft | published
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 软归档：设置时间戳不物理删除，保留题目/用户关联/用量；默认列表隐藏，可 include_archived 查询。
    archived_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    archived_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=True)
    original_file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source_ingest_job_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)


class Page(Base):
    __tablename__ = "page"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    document_id: Mapped[str] = mapped_column(ForeignKey("document.id"), index=True)
    idx: Mapped[int] = mapped_column(Integer, default=1)
    image_path: Mapped[str] = mapped_column(String(512), default="")
    cleaned_image_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    rotation: Mapped[float] = mapped_column(Float, default=0.0)
    ink_profile_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")


class Region(Base):
    """证据层：页面上的一个块。bbox 恒为原图未旋转坐标系的归一化 [x, y, w, h]。"""

    __tablename__ = "region"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    page_id: Mapped[str] = mapped_column(ForeignKey("page.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("document.id"), index=True)
    problem_id: Mapped[str | None] = mapped_column(ForeignKey("problem.id"), nullable=True, index=True)
    block_type: Mapped[str] = mapped_column(String(16), default="stem")
    ink_role: Mapped[str | None] = mapped_column(String(16), nullable=True)
    bbox: Mapped[list] = mapped_column(JSON, default=list)
    page_start: Mapped[int] = mapped_column(Integer, default=1)
    page_end: Mapped[int] = mapped_column(Integer, default=1)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    order_idx: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text, default="")


class Problem(Base):
    __tablename__ = "problem"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    document_id: Mapped[str] = mapped_column(ForeignKey("document.id"), index=True)
    subject: Mapped[str] = mapped_column(String(32), default="math", index=True)
    section: Mapped[str] = mapped_column(String(128), default="")  # 大题，如「一、选择题」
    number: Mapped[str] = mapped_column(String(16), default="")  # 印刷题号，如「1」
    stem_latex: Mapped[str] = mapped_column(Text, default="")
    stem_text: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    is_wrong: Mapped[bool] = mapped_column(default=False, index=True)  # 是否为错题
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    analysis_status: Mapped[str] = mapped_column(String(16), default="pending", index=True)  # "pending" | "analyzing" | "done" | "failed"
    analysis_source: Mapped[str] = mapped_column(String(16), default="")  # "" | "ai" | "manual"
    analysis_queued_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # 用于任务恢复去重
    review_status: Mapped[str] = mapped_column(String(16), default="unreviewed", index=True)  # "unreviewed" | "reviewed"
    analyzed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # source_key 与题号/排序无关；旧库在显式迁移前可以为空。
    source_key: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    order_index: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    content_json: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    content_revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    confirmed_content_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    field_meta_json: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    deleted_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # 软删除/合并保留题目 ID 和 UserWrongProblem 等用户关联，不设级联删除。
    merged_into_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)


class ProblemImage(Base):
    __tablename__ = "problem_image"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    problem_id: Mapped[str] = mapped_column(ForeignKey("problem.id"), index=True)
    region_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    image_path: Mapped[str] = mapped_column(String(512), default="")
    caption: Mapped[str] = mapped_column(String(255), default="")
    sort_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class Solution(Base):
    """analysis.latex 的 JSON 是规范答案；reference 和 ProblemTag 均为派生。"""

    __tablename__ = "solution"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    problem_id: Mapped[str] = mapped_column(ForeignKey("problem.id"), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="student")
    latex: Mapped[str] = mapped_column(Text, default="")
    ink_role: Mapped[str] = mapped_column(String(16), default="answer")
    confidence: Mapped[float] = mapped_column(Float, default=0.0)


class Mark(Base):
    __tablename__ = "mark"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    problem_id: Mapped[str | None] = mapped_column(ForeignKey("problem.id"), nullable=True, index=True)
    solution_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    region_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    verdict: Mapped[str] = mapped_column(String(16), default="unknown")
    raw_symbol: Mapped[str] = mapped_column(String(32), default="")
    score: Mapped[float | None] = mapped_column(Float, nullable=True)


class Tag(Base):
    __tablename__ = "tag"
    __table_args__ = (UniqueConstraint("type", "normalized_name", name="uq_tag_type_name"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    type: Mapped[str] = mapped_column(String(16), default="knowledge", index=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    normalized_name: Mapped[str] = mapped_column(String(128), default="")
    parent_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)

    # 知识图谱扩展（来自 cn-math-taxonomy；手工标签这些字段为 NULL）
    external_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    subject: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    domain: Mapped[str | None] = mapped_column(String(32), nullable=True)
    grade: Mapped[int | None] = mapped_column(Integer, nullable=True)
    semester: Mapped[str | None] = mapped_column(String(8), nullable=True)
    chapter: Mapped[str | None] = mapped_column(String(255), nullable=True)
    topic_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    mastery_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    diagnostic_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    standards_json: Mapped[list | None] = mapped_column(JSON, nullable=True)


class TagEdge(Base):
    """先修关系：from（前置知识点）→ to（后继知识点）。"""

    __tablename__ = "tag_edge"
    __table_args__ = (UniqueConstraint("from_tag_id", "to_tag_id", name="uq_tag_edge"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    from_tag_id: Mapped[str] = mapped_column(ForeignKey("tag.id"), index=True)
    to_tag_id: Mapped[str] = mapped_column(ForeignKey("tag.id"), index=True)
    strength: Mapped[str] = mapped_column(String(8), default="hard")
    reason: Mapped[str] = mapped_column(Text, default="")


class ProblemTag(Base):
    __tablename__ = "problem_tag"

    problem_id: Mapped[str] = mapped_column(ForeignKey("problem.id"), primary_key=True)
    tag_id: Mapped[str] = mapped_column(ForeignKey("tag.id"), primary_key=True)
    weight: Mapped[float] = mapped_column(Float, default=1.0)
    source: Mapped[str] = mapped_column(String(16), default="ai")


class InkProfile(Base):
    __tablename__ = "ink_profile"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(128), default="默认方案")
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    rules_json: Mapped[dict] = mapped_column(JSON, default=dict)


class Review(Base):
    __tablename__ = "review"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    problem_id: Mapped[str] = mapped_column(ForeignKey("problem.id"), unique=True, index=True)
    ease: Mapped[float] = mapped_column(Float, default=2.5)
    interval_days: Mapped[int] = mapped_column(Integer, default=1)
    due_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    history_json: Mapped[list] = mapped_column(JSON, default=list)


class AiConfig(Base):
    """旧版全局 AI 配置（单行），仅用于迁移到 AiProvider。"""

    __tablename__ = "ai_config"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default="default")
    provider: Mapped[str | None] = mapped_column(String(16), nullable=True)
    base_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    api_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class AiKey(Base):
    """旧版 Key 池（仅用于迁移）；api_key 为 Fernet 密文。"""

    __tablename__ = "ai_key"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(128), default="")
    api_key: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AiProvider(Base):
    """AI API 配置：名称 / Base URL / 模型 / Key 作为一个整体，同一时间只有一条 is_active。

    api_key 存 Fernet 密文，保存后接口不再返回任何形式的 Key 内容。
    """

    __tablename__ = "ai_provider"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(128), default="")
    base_url: Mapped[str] = mapped_column(String(512), default="")
    model: Mapped[str] = mapped_column(String(128), default="")
    api_key: Mapped[str] = mapped_column(Text, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class AiUsageLog(Base):
    """AI 消耗事实：新 http_attempt 在发送前建立、响应后闭合，之后保留。

    provider_name / model 是请求发生时的快照：配置后续改名或删除，历史记录仍然可读。
    旧发射器默认产生 legacy_logical，不能冒充真实 HTTP 尝试。
    旧非空 token 列不变；未知值由 usage_known/usage_json 区分，不能据默认 0 宣称免费。
    关联列不设删除级联，任务/试卷删除不能抹去已发生的消费事实。
    """

    __tablename__ = "ai_usage_log"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    scene: Mapped[str] = mapped_column(String(32), default="", index=True)
    provider_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    provider_name: Mapped[str] = mapped_column(String(128), default="", index=True)
    model: Mapped[str] = mapped_column(String(128), default="", index=True)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    document_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    success: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    reasoning_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)
    operation_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    call_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    problem_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    attempt_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    request_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    request_finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="unknown", server_default="unknown", index=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provider_request_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    response_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    record_kind: Mapped[str] = mapped_column(
        String(32), default="legacy_logical", server_default="legacy_logical", index=True
    )
    usage_known: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    # 规范 token 计数快照；服务商未返回的细分计数用 null，不从旧非空列默认 0 猜测。
    usage_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    pricing_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    billing_policy: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    cost_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    estimated_cost: Mapped[Decimal | None] = mapped_column(Numeric(24, 10), nullable=True)
    debug_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    parse_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    application_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    business_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    operation_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    operation_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    document_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    problem_number: Mapped[str | None] = mapped_column(String(16), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    prompt_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 只允许已脱敏的小型快照；原始调试文件受控存储，禁止 Key/Authorization/图片 Base64。
    request_snapshot_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    response_snapshot_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class AiOperation(Base):
    """老师一次动作；上传 operation 就是批次，不另建 Batch/Volume 或队列。"""

    __tablename__ = "ai_operation"
    __table_args__ = (
        UniqueConstraint("created_by", "client_idempotency_key", name="uq_operation_actor_client_key"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(32), default="upload", index=True)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    display_name: Mapped[str] = mapped_column(String(255), default="")
    client_idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    root_operation_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    retry_of_operation_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    retry_of_job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    object_snapshot_json: Mapped[dict] = mapped_column(JSON, default=dict)
    detail_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    submission_completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AiPricing(Base):
    """每百万 token 的明确费率与币种；修改配置不改历史请求的价格快照。"""

    __tablename__ = "ai_pricing"
    __table_args__ = (
        UniqueConstraint("provider_id", "model", "currency", name="uq_pricing_provider_model_currency"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    provider_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    provider_name: Mapped[str] = mapped_column(String(128), default="")
    model: Mapped[str] = mapped_column(String(128), index=True)
    currency: Mapped[str] = mapped_column(String(3))
    input_per_million: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    output_per_million: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    cached_input_per_million: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    reasoning_output_per_million: Mapped[Decimal | None] = mapped_column(Numeric(20, 8), nullable=True)
    billing_policy: Mapped[dict] = mapped_column(JSON, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Job(Base):
    """任务身份与当前 run 快照；重试历史在 JobRun，不覆盖旧轮次。"""

    __tablename__ = "job"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    # 旧队列曾写空字符串。新任务允许真正 NULL，不强开 document FK 破坏旧库。
    document_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    parent_job_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("job.id"), nullable=True, index=True)
    job_kind: Mapped[str] = mapped_column(String(32), default="", index=True)  # "extract" | "import" | "analyze" | "analyze_problem"
    stage: Mapped[str] = mapped_column(String(32), default="preprocess")
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_input: Mapped[int] = mapped_column(Integer, default=0)
    token_output: Mapped[int] = mapped_column(Integer, default=0)
    payload_path: Mapped[str] = mapped_column(String(512), default="")  # 统一指向 data/jobs/<id>/
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    operation_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    current_run_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    problem_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    retry_of_job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow, nullable=True, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    stage_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    work_unit_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    work_units_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    work_units_succeeded: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    work_units_failed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    work_units_skipped: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class JobRun(Base):
    """每轮执行的事实；HTTP 自动重试属于同轮，老师重试产生新轮/操作。"""

    __tablename__ = "job_run"
    __table_args__ = (UniqueConstraint("job_id", "run_no", name="uq_job_run_number"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    job_id: Mapped[str] = mapped_column(String(32), index=True)
    run_no: Mapped[int] = mapped_column(Integer, default=1)
    operation_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stage_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    stage_timings: Mapped[list[dict]] = mapped_column(JSON, default=list)
    work_units: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class JobLog(Base):
    """任务日志：一条消息一行，seq 在同一任务内递增，供前端增量拉取。"""

    __tablename__ = "job_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("job.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    level: Mapped[str] = mapped_column(String(16), default="info")
    message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    operation_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    run_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(64), default="message", server_default="message")
    data_json: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")


class AnswerRecognition(Base):
    """图片答案识别的候选，不自动覆盖规范 analysis。"""

    __tablename__ = "answer_recognition"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    operation_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    document_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    problem_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    part_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    source: Mapped[str] = mapped_column(String(32), default="ocr")
    content_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    expected_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_snapshot_json: Mapped[dict] = mapped_column(JSON, default=dict)
    candidates_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    notes: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AnswerEvidence(Base):
    """独立答案原图证据；不是 ProblemImage，不去手写清理。"""

    __tablename__ = "answer_evidence"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    recognition_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    operation_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    document_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    problem_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    part_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    image_path: Mapped[str] = mapped_column(String(512), default="")
    source_name: Mapped[str] = mapped_column(String(255), default="")
    mime_type: Mapped[str] = mapped_column(String(128), default="")
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    width: Mapped[int] = mapped_column(Integer, default=0)
    height: Mapped[int] = mapped_column(Integer, default=0)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AnswerVerification(Base):
    """绑定内容/答案版本的意见；校验或跳过都不直接改答案。"""

    __tablename__ = "answer_verification"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    operation_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    document_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    problem_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    part_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="not_requested", index=True)
    content_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # answer_revision 是被检查时的 Problem.revision；嵌套答案块版本另外快照。
    answer_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    answer_field_versions_json: Mapped[dict] = mapped_column(JSON, default=dict)
    input_snapshot_json: Mapped[dict] = mapped_column(JSON, default=dict)
    opinions_json: Mapped[list[dict]] = mapped_column(JSON, default=list)
    summary: Mapped[str] = mapped_column(Text, default="")
    is_stale: Mapped[bool] = mapped_column(Boolean, default=False)
    skip_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class MigrationVersion(Base):
    """schema 与显式数据迁移分别标记；schema 补列不代表旧卷已经审核/发布。"""

    __tablename__ = "migration_version"

    version: Mapped[str] = mapped_column(String(128), primary_key=True)
    applied_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    applied_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    checksum: Mapped[str | None] = mapped_column(String(128), nullable=True)
    report_json: Mapped[dict] = mapped_column(JSON, default=dict)


class AuditEvent(Base):
    """最小生命周期/内容/迁移审计，不随对象删除级联清除。"""

    __tablename__ = "audit_event"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    action: Mapped[str] = mapped_column(String(64), index=True)
    actor_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    document_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    problem_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    operation_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    job_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    revision_before: Mapped[int | None] = mapped_column(Integer, nullable=True)
    revision_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class User(Base):
    """用户表"""

    __tablename__ = "user"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(128), default="")
    display_name: Mapped[str] = mapped_column(String(64), default="")
    role: Mapped[str] = mapped_column(String(16), default="user")  # "admin" | "user"
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class UserWrongProblem(Base):
    """用户错题本：用户标记某题为自己的错题"""

    __tablename__ = "user_wrong_problem"
    __table_args__ = (
        UniqueConstraint("user_id", "problem_id", name="uq_user_problem"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(ForeignKey("user.id"), index=True)
    problem_id: Mapped[str] = mapped_column(ForeignKey("problem.id"), index=True)
    note: Mapped[str] = mapped_column(Text, default="")  # 用户笔记
    review_count: Mapped[int] = mapped_column(Integer, default=0)  # 复习次数
    last_review_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
