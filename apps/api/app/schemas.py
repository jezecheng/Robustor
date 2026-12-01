"""Pydantic v2 请求/响应模型 —— OpenAPI 单一来源。WP0 拥有，其他 WP 只读。"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

BlockType = Literal["stem", "figure", "answer", "mark", "correction", "noise"]
InkRole = Literal["print", "answer", "mark", "correction", "ignore"]
SolutionKind = Literal["student", "correction", "reference", "ai", "analysis"]
Verdict = Literal["right", "wrong", "partial", "unknown"]
TagType = Literal["knowledge", "method"]
TagStatus = Literal["approved", "pending"]
ProblemStatus = Literal["draft", "confirmed", "pending", "approved"]
AnalysisStatus = Literal["pending", "analyzing", "done", "failed"]
AnalysisSource = Literal["", "ai", "manual"]
JobStage = Literal["preprocess", "layout", "ink", "recognize", "assemble", "tag", "analyze"]
JobStatus = Literal["queued", "running", "done", "failed"]
PageStatus = Literal["pending", "ready", "failed"]
BBox = list[float]  # [x, y, w, h] 归一化 0–1，原图未旋转坐标系
AiProvider = Literal["mock", "vlm"]


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- 文档 / 页面 / 任务


class PageOut(ORMModel):
    id: str
    document_id: str
    idx: int
    image_path: str
    width: int
    height: int
    rotation: float
    status: PageStatus
    region_count: int = 0


class JobOut(BaseModel):
    id: str
    document_id: str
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


class ReviewOut(BaseModel):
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


class AiProviderOut(BaseModel):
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


class AiUsageSummaryOut(BaseModel):
    start: datetime
    end: datetime
    bucket: Literal["day", "month"]
    totals: AiUsageTotalsOut
    series: list[AiUsageBucketOut] = Field(default_factory=list)
    scenes: list[AiUsageFacetOut] = Field(default_factory=list)
    providers: list[AiUsageFacetOut] = Field(default_factory=list)
    models: list[AiUsageFacetOut] = Field(default_factory=list)


class AiUsageRequestOut(BaseModel):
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
    """预览中的题目"""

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
    """确认时的题目（可能经过合并）"""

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
    """确认入库请求"""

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


class IngestJobBrief(BaseModel):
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


class IngestJobDetail(BaseModel):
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
