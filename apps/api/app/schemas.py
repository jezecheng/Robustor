"""Pydantic v2 请求/响应模型 —— OpenAPI 单一来源。WP0 拥有，其他 WP 只读。"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Annotated, Any, Generic, Literal, TypeVar

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

BlockType = Literal["stem", "figure", "answer", "mark", "correction", "noise"]
InkRole = Literal["print", "answer", "mark", "correction", "ignore"]
SolutionKind = Literal["student", "correction", "reference", "ai", "analysis"]
Verdict = Literal["right", "wrong", "partial", "unknown"]
TagType = Literal["knowledge", "method"]
TagStatus = Literal["approved", "pending"]
ProblemStatus = Literal["draft", "confirmed", "pending", "approved"]
AnalysisStatus = Literal["pending", "analyzing", "done", "failed"]
AnalysisSource = Literal["", "ai", "manual"]
JobStage = Literal[
    "preprocess", "layout", "ink", "recognize", "assemble", "tag", "analyze",
    "render", "detect", "clean", "extract", "draft", "import", "read", "compare",
    "upload", "ocr", "verify", "apply", "generate", "review", "complete", "done",
    "queued", "unknown",
]
ExecutionStatus = Literal[
    "queued", "running", "succeeded", "partial_failed", "failed",
    "cancel_requested", "cancelled", "interrupted",
]
JobStatus = Literal[
    "queued", "running", "done", "review", "succeeded", "partial_failed", "failed",
    "cancel_requested", "cancelled", "interrupted",
]
PageStatus = Literal["pending", "processing", "ready", "failed"]
BBox = list[float]  # [x, y, w, h] 归一化 0–1，原图未旋转坐标系
AiProvider = Literal["mock", "vlm"]


def to_utc(value: datetime) -> datetime:
    """明确历史约定：naive 数据库时间为 UTC；已有 offset 不可再加八小时。"""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def utc_isoformat(value: datetime) -> str:
    return to_utc(value).isoformat().replace("+00:00", "Z")


def _utc_api_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return to_utc(value)
    if isinstance(value, list):
        return [_utc_api_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_utc_api_value(item) for item in value)
    if isinstance(value, dict):
        return {key: _utc_api_value(item) for key, item in value.items()}
    return value


class APIModel(BaseModel):
    """所有新 DTO/既有日期响应共用此基类，JSON datetime 输出 UTC + Z。"""

    @field_validator("*", mode="after", check_fields=False)
    @classmethod
    def _normalize_api_time(cls, value: Any) -> Any:
        return _utc_api_value(value)


class ORMModel(APIModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- 文档 / 页面 / 任务


class PageOut(ORMModel):
    id: str
    document_id: str
    idx: int
    image_path: str
    cleaned_image_path: str | None = None
    width: int
    height: int
    rotation: float
    status: PageStatus
    region_count: int = 0


class JobOut(APIModel):
    id: str
    document_id: str | None = None
    stage: JobStage
    status: JobStatus
    progress: float
    detail: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    created_at: datetime
    updated_at: datetime


class DocumentOut(ORMModel):
    id: str
    subject: str
    source_name: str
    page_count: int
    created_at: datetime
    pages: list[PageOut] = Field(default_factory=list)
    job: JobOut | None = None


class DocumentListItem(ORMModel):
    id: str
    subject: str
    source_name: str
    page_count: int
    created_at: datetime
    problem_count: int = 0
    stage: str = "unknown"


class DocumentCreated(BaseModel):
    document_id: str
    job_id: str


class DocumentRename(BaseModel):
    source_name: str


# ---------------------------------------------------------------- 区域


class RegionOut(ORMModel):
    id: str
    page_id: str
    document_id: str
    problem_id: str | None = None
    block_type: BlockType
    ink_role: InkRole | None = None
    bbox: BBox
    page_start: int
    page_end: int
    confidence: float
    order_idx: int
    text: str = ""


class RegionPatch(BaseModel):
    bbox: BBox | None = None
    block_type: BlockType | None = None
    page_start: int | None = None
    page_end: int | None = None


class RegionMergeIn(BaseModel):
    region_ids: list[str] = Field(min_length=2)


# ---------------------------------------------------------------- 题目


class SolutionIn(BaseModel):
    kind: SolutionKind = "student"
    latex: str = ""
    ink_role: InkRole = "answer"
    confidence: float = 0.0


class SolutionOut(SolutionIn):
    id: str
    problem_id: str


class MarkIn(BaseModel):
    verdict: Verdict = "unknown"
    raw_symbol: str = ""
    score: float | None = None
    solution_id: str | None = None


class MarkOut(MarkIn):
    id: str
    problem_id: str | None = None
    region_id: str | None = None


class ProblemImageOut(ORMModel):
    id: str
    problem_id: str
    region_id: str | None = None
    image_path: str
    caption: str = ""
    sort_order: int = 0


class ProblemTagOut(BaseModel):
    id: str
    type: TagType
    name: str
    source: str = "ai"
    weight: float = 1.0


class ProblemCreate(BaseModel):
    document_id: str
    region_ids: list[str] = Field(default_factory=list)
    stem_latex: str = ""
    subject: str = "math"
    solutions: list[SolutionIn] = Field(default_factory=list)
    marks: list[MarkIn] = Field(default_factory=list)


class ProblemPatch(BaseModel):
    stem_latex: str | None = None
    subject: str | None = None
    status: ProblemStatus | None = None
    section: str | None = None
    number: str | None = None


class ProblemMergeIn(BaseModel):
    """合并题目请求"""
    source_id: str = Field(..., description="被合并的题目ID（将被删除）")
    target_id: str = Field(..., description="目标题目ID（保留）")


class ProblemImageIn(BaseModel):
    """添加题目配图请求"""
    image_data: str = Field(..., description="Base64编码的图片数据（data:image/png;base64,...）")
    caption: str | None = Field(None, description="图片说明")


class ProblemOrderItem(BaseModel):
    """单个题目的顺序信息"""
    id: str = Field(..., description="题目ID")
    section: str = Field(..., description="大题名称")
    number: str = Field(..., description="题号")


class ProblemReorderIn(BaseModel):
    """批量更新题目顺序"""
    items: list[ProblemOrderItem] = Field(..., description="题目顺序列表")


class ProblemOut(ORMModel):
    id: str
    document_id: str
    subject: str
    section: str = ""
    number: str = ""
    stem_latex: str
    stem_text: str
    status: ProblemStatus
    created_at: datetime
    analysis_status: AnalysisStatus = "pending"
    analysis_source: AnalysisSource = ""
    images: list[ProblemImageOut] = Field(default_factory=list)
    solutions: list[SolutionOut] = Field(default_factory=list)
    marks: list[MarkOut] = Field(default_factory=list)
    tags: list[ProblemTagOut] = Field(default_factory=list)


class AnalyzeProblemIn(BaseModel):
    force: bool = False


class AnalyzeProblemOut(BaseModel):
    problem_id: str
    job_id: str


class AnalyzeDocumentOut(BaseModel):
    queued: int = 0
    skipped_manual: int = 0
    skipped_active: int = 0
    job_id: str | None = None


class ProblemListOut(BaseModel):
    items: list[ProblemOut] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    size: int = 20


class ProblemTagsIn(BaseModel):
    knowledge: list[str] = Field(default_factory=list)  # tag_id
    method: list[str] = Field(default_factory=list)  # tag_id


class SolutionsReplaceIn(BaseModel):
    solutions: list[SolutionIn] = Field(default_factory=list)


# ---------------------------------------------------------------- 标签


class TagOut(ORMModel):
    id: str
    type: TagType
    name: str
    normalized_name: str
    parent_id: str | None = None
    status: TagStatus
    subject: str | None = None


class TagIn(BaseModel):
    type: TagType = "knowledge"
    name: str
    parent_id: str | None = None
    subject: str | None = None


class TagMergeIn(BaseModel):
    from_id: str
    to_id: str


# ---------------------------------------------------------------- 统计 / 复习


class StatItem(BaseModel):
    name: str
    count: int


class StatsOverview(BaseModel):
    total: int = 0
    by_subject: list[StatItem] = Field(default_factory=list)
    by_knowledge: list[StatItem] = Field(default_factory=list)
    by_method: list[StatItem] = Field(default_factory=list)
    due_today: int = 0


class ReviewIn(BaseModel):
    grade: int = Field(ge=0, le=3)


class ReviewOut(APIModel):
    problem_id: str
    ease: float
    interval_days: int
    due_at: datetime


# ---------------------------------------------------------------- 知识图谱


class TaxonomyTopicBriefOut(BaseModel):
    id: str
    name: str
    subject: str | None = None
    domain: str | None = None
    grade: int | None = None
    semester: str | None = None
    chapter: str | None = None
    topic_type: str | None = None
    cluster: str | None = None
    cluster_parent: str | None = None


class TaxonomyClusterOut(BaseModel):
    id: str
    subject: str
    parent: str = ""
    name: str
    count: int = 0


class TaxonomyTopicOut(TaxonomyTopicBriefOut):
    external_id: str = ""
    description: str = ""
    mastery_criteria: list[str] = Field(default_factory=list)
    diagnostic_question: dict[str, Any] | None = None
    standards: list[dict[str, Any]] = Field(default_factory=list)


class TaxonomyNeighborOut(TaxonomyTopicBriefOut):
    strength: str = "hard"
    reason: str = ""


class TaxonomyTopicDetailOut(TaxonomyTopicOut):
    prerequisites: list[TaxonomyNeighborOut] = Field(default_factory=list)
    dependents: list[TaxonomyNeighborOut] = Field(default_factory=list)
    ancestors: list[TaxonomyTopicBriefOut] = Field(default_factory=list)


class TaxonomyFacetOut(BaseModel):
    value: str
    count: int


class TaxonomySummaryOut(BaseModel):
    topics: int = 0
    edges: int = 0
    subjects: list[TaxonomyFacetOut] = Field(default_factory=list)
    source: str = ""
    license: str = ""
    commit: str = ""


class TaxonomyPathOut(BaseModel):
    problem_id: str
    knowledge: list[TaxonomyTopicBriefOut] = Field(default_factory=list)
    prerequisites: list[TaxonomyTopicBriefOut] = Field(default_factory=list)


class TaxonomyGraphEdgeOut(BaseModel):
    source: str
    target: str
    strength: str = "hard"
    reason: str = ""


class TaxonomyGraphOut(BaseModel):
    nodes: list[TaxonomyTopicBriefOut] = Field(default_factory=list)
    edges: list[TaxonomyGraphEdgeOut] = Field(default_factory=list)
    total: int = 0
    truncated: bool = False


# ---------------------------------------------------------------- 墨迹方案


class InkProfileIn(BaseModel):
    name: str = "新方案"
    is_default: bool = False
    rules_json: dict[str, Any] = Field(default_factory=dict)


class InkProfilePatch(BaseModel):
    name: str | None = None
    is_default: bool | None = None
    rules_json: dict[str, Any] | None = None


class InkProfileOut(ORMModel):
    id: str
    name: str
    is_default: bool
    rules_json: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------- AI API 配置


class AiProviderIn(BaseModel):
    name: str = ""
    base_url: str = Field(min_length=1)
    model: str = Field(min_length=1)
    api_key: str = Field(min_length=1)


class AiProviderPatch(BaseModel):
    name: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None  # 不传或留空表示保持原 Key
    is_active: bool | None = None


class AiProviderOut(APIModel):
    id: str
    name: str
    base_url: str
    model: str
    has_key: bool
    is_active: bool
    created_at: datetime
    updated_at: datetime


class AiProviderTestOut(BaseModel):
    ok: bool
    latency_ms: int
    message: str


class AiConfigOut(BaseModel):
    providers: list[AiProviderOut] = Field(default_factory=list)
    active_provider_id: str | None = None

    # 实际生效值（数据库 > 环境变量 > 默认值）
    effective_provider: AiProvider
    effective_base_url: str
    effective_model: str
    effective_api_key_set: bool = False
    api_key_source: Literal["db", "env", "none"] = "none"


# ---------------------------------------------------------------- AI 用量


class AiUsageTotalsOut(BaseModel):
    requests: int = 0
    success: int = 0
    failed: int = 0
    success_rate: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int = 0
    avg_latency_ms: int = 0


class AiUsageBucketOut(AiUsageTotalsOut):
    bucket: str


class AiUsageFacetOut(BaseModel):
    value: str
    requests: int = 0
    total_tokens: int = 0


class AiUsageSummaryOut(APIModel):
    start: datetime
    end: datetime
    bucket: Literal["day", "month"]
    totals: AiUsageTotalsOut
    series: list[AiUsageBucketOut] = Field(default_factory=list)
    scenes: list[AiUsageFacetOut] = Field(default_factory=list)
    providers: list[AiUsageFacetOut] = Field(default_factory=list)
    models: list[AiUsageFacetOut] = Field(default_factory=list)


class AiUsageRequestOut(APIModel):
    id: str
    created_at: datetime
    job_id: str | None = None
    scene: str
    success: bool
    provider_name: str
    model: str
    document_id: str | None = None
    latency_ms: int
    error: str | None = None
    prompt_tokens: int
    completion_tokens: int
    reasoning_tokens: int
    cached_tokens: int
    total_tokens: int


class AiUsageRequestListOut(BaseModel):
    items: list[AiUsageRequestOut] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    size: int = 20


# ---------------------------------------------------------------- 导出


ExportFrontField = Literal["stem", "images"]
ExportBackField = Literal["answer", "wrong", "knowledge", "steps", "links"]
ExportGroupBy = Literal["subject", "knowledge", "document"]


class ExportFilter(BaseModel):
    """导出筛选条件。"""

    subject: str | None = None
    tag_ids: list[str] = Field(default_factory=list)
    weak_only: bool = False


class ExportConfig(BaseModel):
    """导出配置选项。"""

    front: list[ExportFrontField] = Field(default_factory=lambda: ["stem", "images"])
    back: list[ExportBackField] = Field(default_factory=lambda: ["answer", "wrong", "knowledge"])
    group_by: ExportGroupBy = "knowledge"
    include_tags: bool = True
    deck_name: str = "Robustor 错题本"


class ExportPreviewIn(BaseModel):
    """预览导出请求。"""

    problem_ids: list[str] = Field(default_factory=list)
    filter: ExportFilter | None = None
    config: ExportConfig = Field(default_factory=ExportConfig)


class ExportPreviewOut(BaseModel):
    """预览导出响应。"""

    count: int
    sample: dict[str, str] | None = None  # {"front_html": "...", "back_html": "..."}


class ExportAnkiIn(BaseModel):
    """生成 Anki .apkg 请求。"""

    problem_ids: list[str] = Field(default_factory=list)
    filter: ExportFilter | None = None
    config: ExportConfig = Field(default_factory=ExportConfig)


class ExportLatexIn(BaseModel):
    """导出 LaTeX/PDF 请求。"""

    document_id: str = Field(..., description="文档ID")
    format: Literal["pdf", "latex"] = Field(default="pdf", description="导出格式：pdf 或 latex")
    title: str | None = Field(None, description="文档标题（默认使用文档名称）")


# ==================== Ingest API Schemas ====================


class IngestMode(str, Enum):
    """导入模式"""

    full = "full"  # 整卷入库（非错题）
    wrong = "wrong"  # 标记错题


class IngestResponse(BaseModel):
    """统一导入响应"""

    job_id: str
    source_name: str
    status: str


class IngestPreviewProblem(BaseModel):
    """兼容预览；V3 必须提供稳定身份，不能以题号或题干定位编辑。"""

    problem_id: str | None = None
    source_key: str | None = None
    expected_revision: int | None = Field(default=None, ge=1, strict=True)
    page: int
    number: str
    section: str
    stem: str
    letter: str | None = None
    title: str | None = None
    sub_questions: list[dict] = Field(default_factory=list)
    has_figure: bool
    figure_desc: str | None = None


class IngestPreviewResponse(BaseModel):
    """校对预览响应"""

    job_id: str
    source_name: str
    subject: str
    page_count: int
    page_images: list[str]
    problems: list[IngestPreviewProblem]
    errors: list[str] = []


class IngestConfirmProblem(BaseModel):
    """兼容内容确认；缺少身份的旧请求不得绕过 V3 发布和版本守卫。"""

    problem_id: str | None = None
    source_key: str | None = None
    expected_revision: int | None = Field(default=None, ge=1, strict=True)
    page: int
    number: str
    section: str
    stem: str
    letter: str | None = None
    title: str | None = None
    sub_questions: list[dict] = Field(default_factory=list)
    has_figure: bool = False
    figure_desc: str | None = None


class IngestConfirmRequest(BaseModel):
    """旧内容确认请求，不代表发布；V3 生命周期由工作台接口控制。"""

    problems: list[IngestConfirmProblem]
    figures: dict[str, list[str]] = {}  # 题目 key → dataUrl[]
    absorbed_numbers: list[str] = []  # 被合并掉的题目 key
    selected_as_wrong: list[str] = []  # mode=wrong 时勾选的错题 key


class IngestConfirmResponse(BaseModel):
    """确认入库响应"""

    job_id: str
    document_id: str
    imported_count: int
    analysis_job_id: str | None = None


class IngestJobBrief(APIModel):
    """任务简要信息（列表用）"""

    id: str
    kind: str
    status: str
    stage: str
    progress: float
    source_name: str
    created_at: datetime
    updated_at: datetime
    error: str | None = None


class IngestJobDetail(APIModel):
    """任务详细信息"""

    id: str
    kind: str
    status: str
    stage: str
    progress: float
    source_name: str
    document_id: str | None = None
    page_count: int = 0
    problem_count: int = 0
    token_input: int = 0
    token_output: int = 0
    created_at: datetime
    updated_at: datetime
    error: str | None = None
    children_summary: dict | None = None


# ==================== V3 frozen contracts (no business routers in M0) ====================

PublicationStatus = Literal["draft", "published"]
OperationKind = Literal["upload", "generate", "recognize", "verify", "retry"]
RequestStatus = Literal["pending", "started", "succeeded", "failed", "unknown", "interrupted"]
RecordKind = Literal["legacy_logical", "http_attempt"]
VerificationStatus = Literal["not_requested", "running", "passed", "warning", "failed", "skipped"]
PartID = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
LockPath = Annotated[
    str,
    Field(
        min_length=1,
        max_length=256,
        pattern=(
            r"^(content\.(stem|options|title|letter|section|number|parts)|images|answer|steps|"
            r"thinking|knowledge\.(direct|prerequisites)|methods|mistakes|difficulty|confidence|"
            r"parts/[A-Za-z0-9_-]+/(answer|steps|thinking|knowledge\.(direct|prerequisites)|"
            r"methods|mistakes|difficulty|content\.(stem|options|title)))$"
        ),
    ),
]


class StrictInput(APIModel):
    model_config = ConfigDict(extra="forbid")


class PayloadModel(APIModel):
    """只读规范 payload 保留未知兼容字段；PATCH 不以缺字段重建整个 JSON。"""

    model_config = ConfigDict(extra="allow")


class ExpectedRevisionIn(StrictInput):
    expected_revision: int = Field(
        ge=1,
        strict=True,
        description="必须是最近读取的对象 revision；冲突返回 409 + current_revision，不自动覆盖。",
    )


class APIErrorOut(APIModel):
    code: str
    detail: str
    current_revision: int | None = None
    conflicting_paths: list[str] = Field(default_factory=list)


ItemT = TypeVar("ItemT")


class PaginatedOut(APIModel, Generic[ItemT]):
    """所有新列表统一分页；服务按时间 + ID 稳定排序，不静默截断。"""

    items: list[ItemT] = Field(default_factory=list)
    total: int = Field(default=0, ge=0)
    page: int = Field(default=1, ge=1)
    size: int = Field(default=20, ge=1, le=200)


class PageParams(StrictInput):
    page: int = Field(default=1, ge=1)
    size: int = Field(default=20, ge=1, le=200)


class FieldMetaOut(PayloadModel):
    version: int = Field(default=0, ge=0)
    source: str = "unknown"
    actor_id: str | None = None
    updated_at: datetime | None = None
    locked: bool = False
    locked_at: datetime | None = None
    locked_by: str | None = None
    legacy_manual_protection: bool = False
    source_operation_id: str | None = None
    source_call_id: str | None = None


class ContentPartOut(PayloadModel):
    part_id: PartID
    number: str = ""
    stem: str = ""
    options: list[str] = Field(default_factory=list)
    title: str | None = None
    parts: list[ContentPartOut] = Field(default_factory=list)


class ProblemContentOut(PayloadModel):
    schema_version: int = 1
    stem: str = ""
    options: list[str] = Field(default_factory=list)
    title: str | None = None
    letter: str | None = None
    text_mode: Literal["latex", "plain"] = "latex"
    parts: list[ContentPartOut] = Field(default_factory=list)
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    figure_desc: str | None = None

    @field_validator("parts")
    @classmethod
    def _unique_part_ids(cls, value: list[ContentPartOut]) -> list[ContentPartOut]:
        def all_ids(parts):
            return [identity for part in parts for identity in (part.part_id, *all_ids(part.parts))]
        ids = all_ids(value)
        if len(set(ids)) != len(ids):
            raise ValueError("part_id must be unique; printed numbers are not identity")
        return value


class ContentPartPatchIn(StrictInput):
    part_id: PartID
    number: str | None = None
    stem: str | None = None
    options: list[str] | None = None
    title: str | None = None


class ContentPatchIn(ExpectedRevisionIn):
    """字段 PATCH：使用 model_dump(exclude_unset=True)，省略保留、显式 null 清空。

    parts 按 part_id 合并，不按数组位置覆盖；删小问必须显式 remove_part_ids。
    发布状态、source_key、全局标签和派生 stem_text 都不接受普通 PATCH。
    """

    stem: str | None = None
    options: list[str] | None = None
    title: str | None = None
    letter: str | None = None
    section: str | None = Field(default=None, max_length=128)
    number: str | None = Field(default=None, max_length=16)
    parts: list[ContentPartPatchIn] | None = None
    remove_part_ids: list[PartID] = Field(default_factory=list)
    confirmed_locked_paths: list[LockPath] = Field(default_factory=list)


class AnalysisStepOut(PayloadModel):
    step: int | None = None
    content: str = ""
    reason: str = ""


class AnalysisThinkingOut(PayloadModel):
    key_conditions: list[str] = Field(default_factory=list)
    problem_type: str = ""
    method: str = ""
    breakthrough: str = ""


class AnalysisKnowledgeOut(PayloadModel):
    direct: list[str] = Field(default_factory=list)
    prerequisites: list[str] = Field(default_factory=list)


class AnalysisMistakeOut(PayloadModel):
    error: str = ""
    reason: str = ""


class AnalysisDifficultyOut(PayloadModel):
    level: str = ""
    reason: str = ""


class AnalysisFieldsOut(PayloadModel):
    answer: str = ""
    steps: list[AnalysisStepOut | str] = Field(default_factory=list)
    thinking: AnalysisThinkingOut | str | None = None
    knowledge: AnalysisKnowledgeOut = Field(default_factory=AnalysisKnowledgeOut)
    methods: list[str] = Field(default_factory=list)
    mistakes: list[AnalysisMistakeOut | str] = Field(default_factory=list)
    difficulty: AnalysisDifficultyOut | str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)


class AnalysisPartOut(AnalysisFieldsOut):
    part_id: PartID
    number: str = ""


class AnalysisPayloadOut(AnalysisFieldsOut):
    """Solution(kind=analysis).latex JSON；reference/tags 是服务端派生，不可单独编辑。"""

    parts: list[AnalysisPartOut] = Field(default_factory=list)


class ThinkingPatchIn(StrictInput):
    key_conditions: list[str] | None = None
    problem_type: str | None = None
    method: str | None = None
    breakthrough: str | None = None


class KnowledgePatchIn(StrictInput):
    direct: list[str] | None = None
    prerequisites: list[str] | None = None


class DifficultyPatchIn(StrictInput):
    level: str | None = None
    reason: str | None = None


class AnalysisFieldsPatchIn(StrictInput):
    answer: str | None = None
    steps: list[AnalysisStepOut | str] | None = None
    thinking: ThinkingPatchIn | str | None = None
    knowledge: KnowledgePatchIn | None = None
    methods: list[str] | None = None
    mistakes: list[AnalysisMistakeOut | str] | None = None
    difficulty: DifficultyPatchIn | str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)


class AnalysisPartPatchIn(AnalysisFieldsPatchIn):
    part_id: PartID


class AnalysisPatchIn(AnalysisFieldsPatchIn, ExpectedRevisionIn):
    """保留未编辑 parts 和未知 JSON 字段；嵌套对象也仅合并显式传入字段。"""

    parts: list[AnalysisPartPatchIn] | None = None
    confirmed_locked_paths: list[LockPath] = Field(default_factory=list)


class LocksIn(ExpectedRevisionIn):
    locks: dict[LockPath, StrictBool] = Field(
        min_length=1, description="只设置给定路径；true 锁定，false 解锁，省略路径保持原状。"
    )


class GenerateIn(ExpectedRevisionIn):
    """范围选择不改变旧完整 Prompt；force 不是合法字段，不能越过 Lock。"""

    problem_ids: list[str] | None = Field(default=None, min_length=1, description="整卷接口省略表示全部；单题接口省略。")
    update_paths: list[LockPath] = Field(
        default_factory=lambda: [
            "answer", "steps", "thinking", "knowledge.direct", "knowledge.prerequisites",
            "methods", "mistakes", "difficulty",
        ],
        min_length=1,
    )
    client_idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class DocumentPatchIn(ExpectedRevisionIn):
    source_name: str | None = Field(default=None, min_length=1, max_length=255)
    subject: str | None = Field(default=None, min_length=1, max_length=32)


class ProblemRevisionIn(StrictInput):
    problem_id: str
    expected_revision: int = Field(ge=1, strict=True)


class ConfirmContentIn(ExpectedRevisionIn):
    problems: list[ProblemRevisionIn] | None = Field(default=None, min_length=1)


class PublishIn(ExpectedRevisionIn):
    confirm_final_answers: Literal[True]


class WithdrawIn(ExpectedRevisionIn):
    reason: str | None = None


class ProblemSplitPartRefIn(StrictInput):
    """拆题时把来源题目的一个顶层小问独立成一道新题。"""

    part_id: PartID


class ProblemSplitChildIn(StrictInput):
    """一道拆分出的新题：按来源小问 ID 选取内容，或直接给出独立题干。"""

    part_ids: list[PartID] = Field(default_factory=list, description="来源题目中要搬到新题的顶层小问 ID；顺序即新题小问顺序。")
    stem: str | None = Field(default=None, description="新题题干；省略时沿用来源题干，置空串表示仅由小问构成。")
    section: str | None = Field(default=None, max_length=128)
    number: str | None = Field(default=None, max_length=16)

    @model_validator(mode="after")
    def _requires_content(self) -> ProblemSplitChildIn:
        if not self.part_ids and self.stem is None:
            raise ValueError("每道拆分新题必须至少选一个小问或提供题干")
        return self


class ProblemSplitIn(ExpectedRevisionIn):
    """把一道复合题拆成多道独立题；新题继承 content，但 analysis 一律重置。

    每个顶层小问最多被一道新题引用；未被引用的小问保留在来源题目中。
    来源题目被软删除并记录为新题的来源引用，用户关联/答案不被销毁。
    """

    children: list[ProblemSplitChildIn] = Field(min_length=2, description="至少两道新题；只拆成一道没有意义。")
    confirmed_locked_paths: list[LockPath] = Field(default_factory=list)


class ProblemSplitOut(APIModel):
    """拆题结果：来源题目 ID 与新建题目 ID 数组。"""

    source_problem_id: str
    new_problem_ids: list[str] = Field(default_factory=list)


class ProblemPartAddIn(StrictInput):
    """新增小问的内容；part_id 由服务端分配，不接受调用方指定。"""

    number: str | None = Field(default=None, max_length=16)
    stem: str | None = None
    options: list[str] | None = None
    title: str | None = None


class ProblemPartsAddIn(ExpectedRevisionIn):
    """在已有题目下新增小问；既有小问与其 part_id 完全不变。"""

    parts: list[ProblemPartAddIn] = Field(min_length=1, description="要追加的小问，按给定顺序排在既有小问之后。")
    confirmed_locked_paths: list[LockPath] = Field(default_factory=list)


class ProblemPartsOut(APIModel):
    """新增小问后更新后的完整小问数组。"""

    problem_id: str
    revision: int = Field(ge=1)
    content_revision: int = Field(ge=1)
    parts: list[ContentPartOut] = Field(default_factory=list)


class DocumentArchiveOut(APIModel):
    """整卷软归档结果：archived_at 时间戳；文档不物理删除。"""

    document_id: str
    archived_at: datetime
    archived_by: str | None = None
    revision: int = Field(ge=1)


class WorkflowCapabilitiesOut(APIModel):
    can_edit: bool = False
    can_confirm_content: bool = False
    can_generate: bool = False
    can_publish: bool = False
    can_withdraw: bool = False
    can_manage_images: bool = False


class PublishBlockerOut(APIModel):
    code: str
    detail: str
    problem_id: str | None = None
    part_id: str | None = None
    job_id: str | None = None
    path: str | None = None


class WorkflowCountsOut(APIModel):
    problem_count: int = Field(default=0, ge=0)
    confirmed_content_count: int = Field(default=0, ge=0)
    answer_complete_count: int = Field(default=0, ge=0)
    active_task_count: int = Field(default=0, ge=0)
    deleted_problem_count: int = Field(default=0, ge=0)


class WorkflowPageOut(APIModel):
    id: str
    document_id: str
    idx: int
    image_asset_id: str | None = None
    cleaned_image_asset_id: str | None = None
    image_url: str | None = None
    cleaned_image_url: str | None = None
    width: int = 0
    height: int = 0
    rotation: float = 0.0
    status: PageStatus = "pending"


class WorkflowImageOut(APIModel):
    id: str
    problem_id: str
    region_id: str | None = None
    asset_id: str | None = None
    image_url: str | None = None
    caption: str = ""
    sort_order: int = 0


class AnswerEvidenceOut(APIModel):
    id: str
    recognition_id: str | None = None
    document_id: str | None = None
    problem_id: str | None = None
    part_id: str | None = None
    asset_id: str | None = None
    image_url: str | None = None
    source_name: str = ""
    mime_type: str = ""
    width: int = 0
    height: int = 0
    sort_order: int = 0
    created_at: datetime


class RecognitionCandidateOut(PayloadModel):
    candidate_id: str
    evidence_id: str | None = None
    problem_id: str | None = None
    part_id: str | None = None
    number: str = ""
    answer_latex: str = ""
    answer_text: str = ""
    confidence: float | None = Field(default=None, ge=0, le=1)
    note: str = ""
    match_status: Literal["unmatched", "ambiguous", "matched", "applied", "rejected", "stale"] = "unmatched"
    content_revision: int | None = None
    expected_revision: int | None = None


class RecognitionOut(ORMModel):
    id: str
    operation_id: str | None = None
    job_id: str | None = None
    document_id: str | None = None
    problem_id: str | None = None
    part_id: str | None = None
    status: ExecutionStatus
    source: str = "ocr"
    content_revision: int | None = None
    expected_revision: int | None = None
    evidence: list[AnswerEvidenceOut] = Field(default_factory=list)
    candidates: list[RecognitionCandidateOut] = Field(
        default_factory=list, validation_alias=AliasChoices("candidates", "candidates_json")
    )
    notes: str = ""
    error: str | None = None
    created_by: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    applied_at: datetime | None = None


class VerificationOpinionOut(PayloadModel):
    code: str
    detail: str
    severity: Literal["info", "warning", "error"] = "info"
    problem_id: str | None = None
    part_id: str | None = None
    path: str | None = None


class VerificationOut(ORMModel):
    id: str
    operation_id: str | None = None
    job_id: str | None = None
    document_id: str | None = None
    problem_id: str | None = None
    part_id: str | None = None
    status: VerificationStatus
    content_revision: int | None = None
    answer_revision: int | None = None
    answer_field_versions: dict[str, int] = Field(
        default_factory=dict,
        validation_alias=AliasChoices("answer_field_versions", "answer_field_versions_json"),
    )
    opinions: list[VerificationOpinionOut] = Field(
        default_factory=list, validation_alias=AliasChoices("opinions", "opinions_json")
    )
    summary: str = ""
    is_stale: bool = False
    skip_reason: str | None = None
    error: str | None = None
    created_by: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class RecognitionApplyItemIn(StrictInput):
    candidate_id: str
    problem_id: str
    part_id: PartID | None = None
    expected_revision: int = Field(ge=1, strict=True)


class RecognitionApplyIn(StrictInput):
    items: list[RecognitionApplyItemIn] = Field(min_length=1)
    confirmed_locked_paths: list[LockPath] = Field(default_factory=list)


class VerifyIn(ExpectedRevisionIn):
    document_id: str | None = None
    problem_id: str | None = None
    part_id: PartID | None = None


class VerificationSkipIn(VerifyIn):
    reason: str | None = None


class WorkflowProblemOut(APIModel):
    id: str
    document_id: str
    subject: str
    section: str = ""
    number: str = ""
    source_key: str | None = None
    order_index: int = 0
    publication_status: PublicationStatus
    revision: int = Field(ge=1)
    content_revision: int = Field(ge=1)
    confirmed_content_revision: int | None = None
    content: ProblemContentOut = Field(default_factory=ProblemContentOut)
    analysis: AnalysisPayloadOut | None = None
    field_meta: dict[str, FieldMetaOut] = Field(default_factory=dict)
    images: list[WorkflowImageOut] = Field(default_factory=list)
    reference_answer: str | None = None
    tags: list[ProblemTagOut] = Field(default_factory=list)
    content_confirmed: bool = False
    answer_complete: bool = False
    verification_status: VerificationStatus = "not_requested"
    verification: VerificationOut | None = None
    capabilities: WorkflowCapabilitiesOut = Field(default_factory=WorkflowCapabilitiesOut)
    deleted_at: datetime | None = None
    deleted_by: str | None = None
    merged_into_id: str | None = None
    created_at: datetime
    updated_at: datetime | None = None


class WorkflowProblemListOut(PaginatedOut[WorkflowProblemOut]):
    pass


class WorkflowDocumentOut(APIModel):
    id: str
    subject: str
    source_name: str
    page_count: int = 0
    publication_status: PublicationStatus
    revision: int = Field(ge=1)
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime | None = None
    published_at: datetime | None = None
    withdrawn_at: datetime | None = None
    archived_at: datetime | None = None
    archived_by: str | None = None
    import_mode: str = "legacy"
    source_ingest_job_id: str | None = None
    original_file_asset_id: str | None = None
    original_file_url: str | None = None
    extraction_ready: bool = False
    counts: WorkflowCountsOut = Field(default_factory=WorkflowCountsOut)
    capabilities: WorkflowCapabilitiesOut = Field(default_factory=WorkflowCapabilitiesOut)
    publish_blockers: list[PublishBlockerOut] = Field(default_factory=list)
    warnings: list[PublishBlockerOut] = Field(default_factory=list)
    pages: list[WorkflowPageOut] = Field(default_factory=list)
    problems: WorkflowProblemListOut = Field(default_factory=WorkflowProblemListOut)


class WorkflowDocumentListOut(PaginatedOut[WorkflowDocumentOut]):
    pass


class PricingPolicyOut(APIModel):
    """缓存属于 input、推理属于 output；separate 表示替换子集费率，不能重复相加。"""

    cached_input: Literal["included", "separate", "unknown"] = "unknown"
    reasoning_output: Literal["included", "separate", "unknown"] = "unknown"
    notes: str | None = None


class AiPricingValues(APIModel):
    provider_id: str | None = None
    provider_name: str = ""
    model: str = Field(min_length=1, max_length=128)
    currency: str = Field(pattern=r"^[A-Z]{3}$", description="明确币种；不做隐式换汇或跨币种求和。")
    input_per_million: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    output_per_million: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    cached_input_per_million: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    reasoning_output_per_million: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    billing_policy: PricingPolicyOut = Field(default_factory=PricingPolicyOut)
    is_active: bool = True


class AiPricingIn(AiPricingValues, StrictInput):
    expected_revision: int | None = Field(
        default=None, ge=1, strict=True, description="首次配置可省略；更新已有记录时服务必须校验版本。"
    )


class AiPricingOut(AiPricingValues, ORMModel):
    id: str
    revision: int = Field(ge=1)
    created_at: datetime
    updated_at: datetime


class AiPricingSnapshotOut(AiPricingValues):
    pricing_id: str | None = None
    revision: int | None = None
    captured_at: datetime | None = None


class AiPricingListOut(PaginatedOut[AiPricingOut]):
    pass


class CurrencyCostOut(APIModel):
    currency: str
    estimated_cost: Decimal | None = None
    priced_request_count: int = 0
    unpriced_request_count: int = 0


class AiUsageTotalsV3Out(APIModel):
    request_count: int = 0
    http_attempt_count: int = 0
    legacy_logical_count: int = 0
    operation_count: int = 0
    succeeded_count: int = 0
    failed_count: int = 0
    unknown_usage_count: int = 0
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    reasoning_tokens: int | None = None
    cached_tokens: int | None = None
    total_tokens: int | None = None
    avg_latency_ms: float | None = None
    costs: list[CurrencyCostOut] = Field(default_factory=list)


class TaskWorkUnitsOut(APIModel):
    unit_type: str | None = None
    total: int | None = Field(default=None, ge=0)
    succeeded: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)
    skipped: int = Field(default=0, ge=0)


class TaskStageTimingOut(APIModel):
    stage: str
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_seconds: float | None = Field(default=None, ge=0)
    work_units: TaskWorkUnitsOut | None = None


class TaskEstimateOut(APIModel):
    estimated_start_at: datetime | None = None
    estimated_finish_at: datetime | None = None
    remaining_low_seconds: float | None = Field(default=None, ge=0)
    remaining_high_seconds: float | None = Field(default=None, ge=0)
    display_progress: float | None = Field(default=None, ge=0, le=1)
    real_progress: float | None = Field(default=None, ge=0, le=1)
    quality: Literal["history", "fallback", "unknown"] = "unknown"
    sample_count: int = Field(default=0, ge=0)
    updated_at: datetime | None = None


def execution_status(value: str) -> str:
    """旧 review 只表示执行完成/待校验，绝不表示发布。"""
    return {"done": "succeeded", "review": "succeeded"}.get(value, value)


class TaskRunOut(ORMModel):
    id: str
    job_id: str
    run_no: int = Field(ge=1)
    operation_id: str | None = None
    status: ExecutionStatus
    queued_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    heartbeat_at: datetime | None = None
    stage: str | None = None
    stage_started_at: datetime | None = None
    stage_timings: list[TaskStageTimingOut] = Field(default_factory=list)
    work_units: TaskWorkUnitsOut = Field(default_factory=TaskWorkUnitsOut)
    error: str | None = None

    @field_validator("status", mode="before")
    @classmethod
    def _legacy_status(cls, value: str) -> str:
        return execution_status(value)


class TaskChildrenSummaryOut(APIModel):
    total: int = 0
    queued: int = 0
    running: int = 0
    succeeded: int = 0
    partial_failed: int = 0
    failed: int = 0
    cancel_requested: int = 0
    cancelled: int = 0
    interrupted: int = 0


class TaskOut(ORMModel):
    id: str
    operation_id: str | None = None
    document_id: str | None = None
    problem_id: str | None = None
    parent_job_id: str | None = None
    current_run_id: str | None = None
    retry_of_job_id: str | None = None
    kind: str = Field(validation_alias=AliasChoices("kind", "job_kind"))
    status: ExecutionStatus
    stage: JobStage
    source_name: str = ""
    subject: str | None = None
    progress: float | None = Field(default=None, ge=0, le=1)
    progress_is_estimated: bool = False
    work_units: TaskWorkUnitsOut = Field(default_factory=TaskWorkUnitsOut)
    estimate: TaskEstimateOut = Field(default_factory=TaskEstimateOut)
    created_at: datetime
    updated_at: datetime
    queued_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    heartbeat_at: datetime | None = None
    stage_started_at: datetime | None = None
    elapsed_seconds: float | None = Field(default=None, ge=0)
    queue_wait_seconds: float | None = Field(default=None, ge=0)
    error: str | None = None
    current_run: TaskRunOut | None = None
    runs: list[TaskRunOut] = Field(default_factory=list)
    children_summary: TaskChildrenSummaryOut = Field(default_factory=TaskChildrenSummaryOut)
    children: PaginatedOut[TaskOut] | None = None
    usage: AiUsageTotalsV3Out = Field(default_factory=AiUsageTotalsV3Out)
    detail: dict[str, Any] = Field(default_factory=dict)

    @field_validator("status", mode="before")
    @classmethod
    def _legacy_status(cls, value: str) -> str:
        return execution_status(value)

    @field_validator("document_id", mode="before")
    @classmethod
    def _legacy_empty_document(cls, value: str | None) -> str | None:
        return value or None


class TaskQueuePoolOut(APIModel):
    kind: str
    capacity: int = Field(ge=0)
    queued: int = Field(default=0, ge=0)
    running: int = Field(default=0, ge=0)


class TaskListOut(PaginatedOut[TaskOut]):
    server_now: datetime
    pools: list[TaskQueuePoolOut] = Field(default_factory=list)


class TaskEventOut(ORMModel):
    id: int
    job_id: str
    operation_id: str | None = None
    run_id: str | None = None
    seq: int
    level: str = "info"
    event_type: str = "message"
    message: str
    data: dict[str, Any] = Field(default_factory=dict, validation_alias=AliasChoices("data", "data_json"))
    created_at: datetime


class TaskEventListOut(PaginatedOut[TaskEventOut]):
    next_seq: int | None = None


class TaskRetryIn(StrictInput):
    acknowledge_possible_charge: bool = False
    failed_units_only: bool = True
    client_idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class UploadFileIn(StrictInput):
    file_client_id: str = Field(min_length=1, max_length=128)
    source_name: str = Field(min_length=1, max_length=255)
    size_bytes: int | None = Field(default=None, ge=0)


class UploadBatchCreateIn(StrictInput):
    client_idempotency_key: str = Field(min_length=1, max_length=128)
    display_name: str | None = Field(default=None, max_length=255)
    files: list[UploadFileIn] = Field(default_factory=list)


class UploadBatchCompleteIn(StrictInput):
    failed_file_client_ids: list[str] = Field(default_factory=list)


class UploadItemOut(APIModel):
    file_client_id: str
    source_name: str
    operation_id: str
    status: Literal["received", "failed"]
    document_id: str | None = None
    job_id: str | None = None
    received_at: datetime | None = None
    size_bytes: int | None = Field(default=None, ge=0)
    reused: bool = False
    error: APIErrorOut | None = None


class UploadBatchOut(APIModel):
    operation_id: str
    status: ExecutionStatus
    submission_complete: bool = False
    created_at: datetime
    started_at: datetime
    finished_at: datetime | None = None
    submission_completed_at: datetime | None = None
    items: list[UploadItemOut] = Field(default_factory=list)
    accepted_count: int = Field(default=0, ge=0)
    failed_count: int = Field(default=0, ge=0)


class OperationDocumentSnapshotOut(PayloadModel):
    document_id: str
    source_name: str = ""
    subject: str | None = None


class OperationProblemSnapshotOut(PayloadModel):
    problem_id: str
    document_id: str | None = None
    number: str = ""
    section: str = ""


class OperationObjectSnapshotOut(PayloadModel):
    documents: list[OperationDocumentSnapshotOut] = Field(default_factory=list)
    problems: list[OperationProblemSnapshotOut] = Field(default_factory=list)
    update_paths: list[str] = Field(default_factory=list)


class OperationOut(ORMModel):
    id: str
    kind: OperationKind
    status: ExecutionStatus
    display_name: str = ""
    created_by: str | None = None
    client_idempotency_key: str | None = None
    root_operation_id: str | None = None
    retry_of_operation_id: str | None = None
    retry_of_job_id: str | None = None
    object_snapshot: OperationObjectSnapshotOut = Field(
        default_factory=OperationObjectSnapshotOut,
        validation_alias=AliasChoices("object_snapshot", "object_snapshot_json"),
    )
    document_ids: list[str] = Field(default_factory=list)
    created_at: datetime
    started_at: datetime
    finished_at: datetime | None = None
    updated_at: datetime
    submission_completed_at: datetime | None = None
    jobs: PaginatedOut[TaskOut] = Field(default_factory=lambda: PaginatedOut[TaskOut]())
    usage: AiUsageTotalsV3Out = Field(default_factory=AiUsageTotalsV3Out)
    upload_items: list[UploadItemOut] = Field(default_factory=list)


class OperationListOut(PaginatedOut[OperationOut]):
    pass


class GenerateOut(APIModel):
    operation_id: str
    job_id: str
    operation: OperationOut | None = None
    task: TaskOut | None = None
    skipped_problem_ids: list[str] = Field(default_factory=list)


class AiRequestParametersOut(APIModel):
    temperature: float | None = None
    max_tokens: int | None = None
    seed: int | None = None
    timeout_seconds: float | None = None
    image_count: int | None = None
    system_prompt: str | None = None
    user_prompt: str | None = None


class AiResponseSummaryOut(APIModel):
    finish_reason: str | None = None
    response_text: str | None = None
    payload: dict[str, Any] | None = None


class AiTokenUsageOut(APIModel):
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    reasoning_tokens: int | None = Field(default=None, ge=0)
    cached_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)


class AiRequestDetailOut(ORMModel):
    id: str
    created_at: datetime
    scene: str
    operation_id: str | None = None
    call_id: str | None = None
    attempt_no: int | None = Field(default=None, ge=1)
    job_id: str | None = None
    run_id: str | None = None
    document_id: str | None = None
    problem_id: str | None = None
    document_name: str | None = None
    problem_number: str | None = None
    operation_kind: str | None = None
    operation_started_at: datetime | None = None
    provider_id: str | None = None
    provider_name: str
    model: str
    request_started_at: datetime | None = None
    request_finished_at: datetime | None = None
    status: RequestStatus = "unknown"
    success: bool | None = None
    http_status: int | None = None
    provider_request_id: str | None = None
    response_id: str | None = None
    record_kind: RecordKind = "legacy_logical"
    usage_known: bool | None = None
    usage_snapshot: AiTokenUsageOut | None = Field(
        default=None, exclude=True, validation_alias=AliasChoices("usage_snapshot", "usage_json")
    )
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    reasoning_tokens: int | None = Field(default=None, ge=0)
    cached_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    latency_ms: int | None = Field(default=None, ge=0)
    estimated_cost: Decimal | None = None
    cost_currency: str | None = None
    pricing_snapshot: AiPricingSnapshotOut | None = None
    billing_policy: PricingPolicyOut | None = None
    parse_status: str | None = None
    application_status: str | None = None
    business_status: str | None = None
    error: str | None = None
    prompt_version: str | None = None
    prompt_hash: str | None = None
    has_debug: bool = False
    debug_url: str | None = None
    debug_zip_url: str | None = None
    request_parameters: AiRequestParametersOut | None = Field(
        default=None, validation_alias=AliasChoices("request_parameters", "request_snapshot_json")
    )
    response: AiResponseSummaryOut | None = Field(
        default=None, validation_alias=AliasChoices("response", "response_snapshot_json")
    )

    @model_validator(mode="after")
    def _unknown_is_not_zero(self) -> AiRequestDetailOut:
        token_names = ("prompt_tokens", "completion_tokens", "reasoning_tokens", "cached_tokens", "total_tokens")
        if self.usage_known is True and self.usage_snapshot is not None:
            for name in token_names:
                setattr(self, name, getattr(self.usage_snapshot, name))
        if self.usage_known is not True:
            for name in token_names:
                setattr(self, name, None)
        if self.usage_known is not True or self.pricing_snapshot is None or not self.cost_currency:
            self.estimated_cost = None
        if self.record_kind == "legacy_logical":
            self.attempt_no = None
            self.provider_request_id = None
            self.response_id = None
        elif self.status in ("pending", "started", "unknown", "interrupted"):
            self.success = None
        if self.request_started_at is None or self.request_finished_at is None:
            self.latency_ms = None
        return self


class AiUsageFilterSpec(StrictInput):
    """请求表/汇总共用；时间按操作开始筛选，UTC 查询区间半开 [start,end)。"""

    start: datetime | None = None
    end: datetime | None = None
    start_date: date | None = None
    end_date: date | None = None
    time_basis: Literal["operation_started_at"] = "operation_started_at"
    business_timezone: Literal["Asia/Shanghai"] = "Asia/Shanghai"
    scene: str | None = None
    provider_id: str | None = None
    provider_name: str | None = None
    model: str | None = None
    subject: str | None = None
    request_status: RequestStatus | None = None
    operation_status: ExecutionStatus | None = None
    operation_id: str | None = None
    job_id: str | None = None
    include_descendants: bool = False
    document_id: str | None = None
    problem_id: str | None = None
    call_id: str | None = None

    @model_validator(mode="after")
    def _range_order(self) -> AiUsageFilterSpec:
        if self.start is not None and self.end is not None and self.end <= self.start:
            raise ValueError("end must be after start (exclusive)")
        if self.start_date is not None and self.end_date is not None and self.end_date < self.start_date:
            raise ValueError("end_date must not be before start_date (inclusive GMT+8 dates)")
        if (self.start is not None or self.end is not None) and (self.start_date is not None or self.end_date is not None):
            raise ValueError("use either UTC instants or business dates, not both")
        return self


class AiRequestListOut(PaginatedOut[AiRequestDetailOut]):
    filters: AiUsageFilterSpec = Field(default_factory=AiUsageFilterSpec)


class AiUsageBucketV3Out(AiUsageTotalsV3Out):
    bucket: str


class AiUsageSummaryV3Out(APIModel):
    filters: AiUsageFilterSpec
    server_now: datetime
    bucket: Literal["day", "month"] = "day"
    totals: AiUsageTotalsV3Out
    series: list[AiUsageBucketV3Out] = Field(default_factory=list)


# ========== 标准答案上传 ==========

class StandardAnswerUploadIn(StrictInput):
    """标准答案上传请求。"""
    pass  # 文件通过 UploadFile 传递


class StandardAnswerMatchOut(APIModel):
    """单题答案匹配结果。"""
    problem_id: str
    problem_number: str
    matched: bool
    answer: str | None = None
    source_number: str | None = None  # 答案文件中的原始题号
    locked: bool = False
    error: str | None = None


class StandardAnswerResultOut(APIModel):
    """标准答案处理结果。"""
    total_recognized: int  # 识别到的答案总数
    total_matched: int  # 成功匹配到题目的数量
    total_locked: int  # 成功锁定的数量
    matches: list[StandardAnswerMatchOut] = Field(default_factory=list)
    unmatched_count: int = 0  # 未能匹配到题目的答案数量
    errors: list[str] = Field(default_factory=list)
