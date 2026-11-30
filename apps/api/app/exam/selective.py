"""指定错题导入 V2：提取题目文字 + 用户手动配图。

V1（已废弃）：AI 返回 bbox 定位，精度差
V2（当前）：AI 只提取文字，用户手动截图配图
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from sqlalchemy.orm import Session

from ..models import Document, Job, Problem, ProblemImage, ProblemTag, Region, Solution, Tag, Page
from ..storage import Storage
from ..textutil import normalize_name
from .cleaner import save_clean_page
from .importer import render_pdf_pages, _valid_bbox, _handwriting_regions, _figure_boxes
from .prompts import PROMPT_VERSION, get_profile
from .vlm import ExamVLM, image_bytes

Progress = Callable[[str], None]


# ================================================================
# V2: 纯文字提取（无 bbox）
# ================================================================

@dataclass
class ExtractedProblem:
    """提取的题目（纯文字，无 bbox）"""
    page: int
    number: str
    section: str
    stem: str  # 完整题干 LaTeX
    has_figure: bool
    figure_desc: str | None  # 配图描述，帮助用户定位

    def as_dict(self) -> dict[str, Any]:
        return {
            "page": self.page,
            "number": self.number,
            "section": self.section,
            "stem": self.stem,
            "has_figure": self.has_figure,
            "figure_desc": self.figure_desc,
        }


@dataclass
class ExtractResult:
    """提取结果"""
    source_name: str = ""
    page_count: int = 0
    page_images: list[str] = field(default_factory=list)  # 预览图路径（供用户截图）
    problems: list[ExtractedProblem] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    document_id: str = ""  # 如果保存到数据库，这里是文档 ID
    subject: str = "math"  # 识别的科目

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_name": self.source_name,
            "page_count": self.page_count,
            "page_images": self.page_images,
            "problems": [p.as_dict() for p in self.problems],
            "errors": self.errors,
            "document_id": self.document_id,
            "subject": self.subject,
        }


def _detect_subject(session: Session, first_page: bytes, say: Progress) -> str:
    """自动识别科目
    
    通过查看第一页内容，让 VLM 判断这是什么科目的试卷。
    """
    if not first_page:
        return "math"  # 默认数学
    
    from .vlm import ExamVLM
    
    vlm = ExamVLM(session, usage_session=session, document_id=None)
    
    prompt = """请根据这份试卷的内容，判断这是哪个科目的试卷。

只返回以下三个选项之一：
- math（数学）
- physics（物理）
- chemistry（化学）

判断依据：
- 如果包含方程、函数、几何图形、代数运算等内容，返回 math
- 如果包含力学、电学、光学、热学等物理概念和公式，返回 physics  
- 如果包含化学方程式、元素周期表、分子结构等内容，返回 chemistry

只返回科目代码，不要任何其他内容。"""

    try:
        payload = vlm.complete_json(
            "你是一个试卷科目分类助手。",
            prompt,
            scene="subject_detect",
            images=[("image/png", first_page)],
        )
        
        # 解析返回结果
        result = str(payload).lower().strip()
        if "physics" in result:
            return "physics"
        elif "chemistry" in result:
            return "chemistry"
        else:
            return "math"
    except Exception as e:
        say(f"科目识别失败，默认使用数学: {e}")
        return "math"


def extract_problems_from_pages(
    session: Session,
    page_images: list[bytes],
    *,
    source_name: str,
    subject: str = "",  # 为空时自动识别
    storage: Storage | None = None,
    progress: Progress | None = None,
    save_to_db: bool = True,  # 是否保存到数据库（创建 Document/Problem）
) -> ExtractResult:
    """从页面图片中提取所有题目文字（V2：不含 bbox）
    
    如果 save_to_db=True，会创建 Document 和 Problem 记录，
    整卷所有题目都保存到题库，后续可以手动扒题。
    
    如果 subject 为空，会自动识别科目。
    
    流程：
    1. 自动识别科目
    2. 对每页去除手写痕迹
    3. 提取题目文字
    4. 保存干净的预览图（供用户截图）
    """
    from .cleaner import clean_page
    import tempfile
    
    storage = storage or Storage()
    say = progress or (lambda _msg: None)

    # 自动识别科目（如果未指定）
    if not subject:
        say("正在识别科目...")
        subject = _detect_subject(session, page_images[0] if page_images else b"", say)
        say(f"识别为：{subject}")
    
    profile = get_profile(subject)

    result = ExtractResult(source_name=source_name, page_count=len(page_images))
    result.subject = subject  # 记录识别的科目

    # 如果需要保存到数据库，先创建 Document
    document = None
    if save_to_db:
        document = Document(
            subject=subject,
            source_name=source_name,
            page_count=len(page_images),
        )
        session.add(document)
        session.flush()
        result.document_id = document.id
        say(f"创建文档: {document.id}")

    # 创建预览图目录
    preview_dir = storage.data_dir / "media" / "preview"
    preview_dir.mkdir(parents=True, exist_ok=True)

    vlm = ExamVLM(session, usage_session=session, document_id=document.id if document else None)

    for page_index, png_bytes in enumerate(page_images, start=1):
        say(f"第 {page_index}/{len(page_images)} 页：去除手写痕迹...")
        
        # 去除手写痕迹
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp.write(png_bytes)
            tmp_path = tmp.name
        
        try:
            # 清理手写，不需要 VLM 检测的 handwriting_regions，直接用算法清理
            cleaned_image, clean_stats = clean_page(tmp_path, regions=None, protect_boxes=None)
            
            # 编码为 PNG
            import cv2
            _, cleaned_bytes = cv2.imencode(".png", cleaned_image)
            cleaned_png = cleaned_bytes.tobytes()
            
            say(f"第 {page_index}/{len(page_images)} 页：已清理 {clean_stats.removed + clean_stats.filled} 处手写")
        except Exception as e:
            say(f"第 {page_index}/{len(page_images)} 页：清理失败，使用原图: {e}")
            cleaned_png = png_bytes
        finally:
            Path(tmp_path).unlink(missing_ok=True)
        
        say(f"第 {page_index}/{len(page_images)} 页：提取题目")

        # 保存干净的预览图（供用户截图配图用）
        safe_name = source_name.replace("/", "_").replace("\\", "_")
        preview_path = preview_dir / f"extract_{safe_name}_{page_index}.png"
        preview_path.write_bytes(cleaned_png)
        result.page_images.append(str(preview_path.relative_to(storage.data_dir)))

        # 如果保存到数据库，也保存干净的页面图片
        if document:
            rel, width, height = storage.save_page(document.id, page_index, cleaned_png)
            page = Page(
                document_id=document.id,
                idx=page_index,
                image_path=rel,
                width=width,
                height=height,
                rotation=0.0,
                status="ready",
            )
            session.add(page)
            session.flush()

        try:
            payload = vlm.complete_json(
                profile["extract_system"],
                profile["extract_user"].substitute(
                    page_no=page_index, page_count=len(page_images)
                ),
                scene="exam_extract",
                images=[("image/png", png_bytes)],
            )

            for raw in payload.get("problems") or []:
                if not isinstance(raw, dict):
                    continue
                number = str(raw.get("number") or "").strip()
                if not number:
                    continue
                
                stem = str(raw.get("stem") or "")
                section = str(raw.get("section") or "")
                has_figure = bool(raw.get("has_figure"))
                figure_desc = raw.get("figure_desc") or None
                
                result.problems.append(
                    ExtractedProblem(
                        page=page_index,
                        number=number,
                        section=section,
                        stem=stem,
                        has_figure=has_figure,
                        figure_desc=figure_desc,
                    )
                )
                
                # 保存到数据库（但不做深度分析，status=pending）
                if document:
                    problem = Problem(
                        document_id=document.id,
                        subject=subject,
                        stem_latex=stem,
                        stem_text=stem,
                        status="pending",  # 未分析状态
                    )
                    session.add(problem)
                    session.flush()

        except Exception as exc:
            result.errors.append(f"第 {page_index} 页提取失败：{exc}")
            say(f"第 {page_index} 页提取失败：{exc}")

    if document:
        session.commit()
        
    say(f"提取完成：{len(result.problems)} 道题目")
    return result


# ================================================================
# V1: bbox 定位（保留兼容，已废弃）
# ================================================================

@dataclass
class LocatedProblem:
    """定位到的题目信息（轻量级，不含完整题干）- V1 已废弃"""
    page: int
    number: str
    section: str
    bbox: list[float]
    has_figure: bool
    brief: str  # 题目简要摘要

    def as_dict(self) -> dict[str, Any]:
        return {
            "page": self.page,
            "number": self.number,
            "section": self.section,
            "bbox": self.bbox,
            "has_figure": self.has_figure,
            "brief": self.brief,
        }


@dataclass
class LocateResult:
    """题目定位结果 - V1 已废弃"""
    source_name: str = ""
    page_count: int = 0
    page_images: list[str] = field(default_factory=list)
    problems: list[LocatedProblem] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_name": self.source_name,
            "page_count": self.page_count,
            "page_images": self.page_images,
            "problems": [p.as_dict() for p in self.problems],
            "errors": self.errors,
        }


@dataclass
class SelectiveImportOptions:
    subject: str = "math"
    status: str = "confirmed"  # 指定错题通常直接入库
    with_analysis: bool = True  # 是否做深度分析


@dataclass
class SelectiveImportSummary:
    document_id: str = ""
    source_name: str = ""
    imported_count: int = 0
    analysis_count: int = 0
    tags_matched: int = 0
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "source_name": self.source_name,
            "imported_count": self.imported_count,
            "analysis_count": self.analysis_count,
            "tags_matched": self.tags_matched,
            "errors": self.errors,
            "prompt_version": PROMPT_VERSION,
        }


def locate_problems_in_pdf(
    session: Session,
    pdf_path: str | Path,
    *,
    subject: str = "math",
    storage: Storage | None = None,
    progress: Progress | None = None,
) -> LocateResult:
    """定位 PDF 中的所有题目位置（轻量级，不做完整抽取）"""
    pdf_path = Path(pdf_path)
    page_images = render_pdf_pages(pdf_path)
    return locate_problems_in_pages(
        session,
        page_images,
        source_name=pdf_path.name,
        subject=subject,
        storage=storage,
        progress=progress,
    )


def locate_problems_in_pages(
    session: Session,
    page_images: list[bytes],
    *,
    source_name: str,
    subject: str = "math",
    storage: Storage | None = None,
    progress: Progress | None = None,
) -> LocateResult:
    """定位页面图片中的所有题目位置"""
    storage = storage or Storage()
    profile = get_profile(subject)
    say = progress or (lambda _msg: None)

    result = LocateResult(source_name=source_name, page_count=len(page_images))

    # 创建临时目录存放预览图
    preview_dir = storage.data_dir / "media" / "preview"
    preview_dir.mkdir(parents=True, exist_ok=True)

    vlm = ExamVLM(session, usage_session=session)

    for page_index, png_bytes in enumerate(page_images, start=1):
        say(f"第 {page_index}/{len(page_images)} 页：定位题目")

        # 保存预览图
        preview_path = preview_dir / f"locate_{source_name}_{page_index}.png"
        preview_path.write_bytes(png_bytes)
        result.page_images.append(str(preview_path.relative_to(storage.data_dir)))

        try:
            payload = vlm.complete_json(
                profile["locate_system"],
                profile["locate_user"].substitute(
                    page_no=page_index, page_count=len(page_images)
                ),
                scene="exam_locate",
                images=[("image/png", png_bytes)],
            )

            for raw in payload.get("problems") or []:
                if not isinstance(raw, dict):
                    continue
                number = str(raw.get("number") or "").strip()
                if not number:
                    continue
                bbox = _valid_bbox(raw.get("bbox")) or [0.05, 0.05, 0.9, 0.2]
                result.problems.append(
                    LocatedProblem(
                        page=page_index,
                        number=number,
                        section=str(raw.get("section") or ""),
                        bbox=bbox,
                        has_figure=bool(raw.get("has_figure")),
                        brief=str(raw.get("brief") or "")[:50],
                    )
                )

        except Exception as exc:
            result.errors.append(f"第 {page_index} 页定位失败：{exc}")
            say(f"第 {page_index} 页定位失败：{exc}")

    say(f"定位完成：{len(result.problems)} 道题目")
    return result


def _ensure_tag(session: Session, name: str) -> tuple[Tag | None, bool]:
    """返回 (词表中的标签, 是否已审核)"""
    normalized = normalize_name(name)
    if not normalized:
        return None, False
    tag = (
        session.query(Tag)
        .filter(Tag.type == "knowledge", Tag.normalized_name == normalized)
        .first()
    )
    if tag is None:
        return None, False
    return tag, tag.status == "approved"


def _store_analysis(
    session: Session,
    vlm: ExamVLM,
    profile: dict[str, Any],
    problem: Problem,
    images: list[tuple[str, bytes]],
    summary: SelectiveImportSummary,
) -> None:
    """对题目进行深度分析并存储"""
    try:
        payload = vlm.complete_json(
            profile["analysis_system"],
            profile["analysis_user"].substitute(stem=problem.stem_latex),
            scene="exam_analysis",
            images=images,
        )
    except Exception as exc:
        summary.errors.append(f"深度分析失败（{problem.stem_latex[:30]}）：{exc}")
        return

    # 存储标准答案
    answer = str(payload.get("answer") or "").strip()
    if answer:
        session.add(
            Solution(
                problem_id=problem.id,
                kind="reference",
                latex=answer,
                ink_role="print",
                confidence=0.95,
            )
        )

    # 存储深度分析结果
    session.add(
        Solution(
            problem_id=problem.id,
            kind="analysis",
            latex=json.dumps(payload, ensure_ascii=False, indent=2),
            ink_role="ignore",
            confidence=0.9,
        )
    )
    summary.analysis_count += 1

    # 处理知识点标签
    knowledge = payload.get("knowledge") or {}
    direct_points = knowledge.get("direct") or []
    prereq_points = knowledge.get("prerequisites") or []
    all_points = direct_points + prereq_points

    existing = {
        row.tag_id
        for row in session.query(ProblemTag).filter(ProblemTag.problem_id == problem.id)
    }

    for point in all_points:
        tag, approved = _ensure_tag(session, point)
        if tag is None:
            continue
        if approved and tag.id not in existing:
            weight = 1.0 if point in direct_points else 0.6
            session.add(
                ProblemTag(
                    problem_id=problem.id,
                    tag_id=tag.id,
                    weight=weight,
                    source="analysis",
                )
            )
            existing.add(tag.id)
            summary.tags_matched += 1


def import_selected_problems(
    session: Session,
    page_images: list[bytes],
    selected_numbers: list[str],
    *,
    source_name: str,
    options: SelectiveImportOptions | None = None,
    storage: Storage | None = None,
    progress: Progress | None = None,
) -> SelectiveImportSummary:
    """只导入用户指定的题目"""
    options = options or SelectiveImportOptions()
    storage = storage or Storage()
    profile = get_profile(options.subject)
    say = progress or (lambda _msg: None)

    summary = SelectiveImportSummary(source_name=source_name)
    selected_set = set(selected_numbers)

    # 创建文档
    document = Document(
        subject=options.subject,
        source_name=source_name,
        page_count=len(page_images),
    )
    session.add(document)
    session.flush()
    summary.document_id = document.id

    # 创建任务
    job = Job(
        document_id=document.id,
        stage="preprocess",
        status="running",
        progress=0.0,
    )
    session.add(job)
    session.commit()

    vlm = ExamVLM(session, usage_session=session, document_id=document.id)
    imported_problems: list[tuple[Problem, list[str]]] = []  # (problem, figure_paths)

    # 第一遍：抽取所有页面，只保存选中的题目
    for page_index, png_bytes in enumerate(page_images, start=1):
        say(f"第 {page_index}/{len(page_images)} 页：抽取题目")

        job.progress = 0.4 * page_index / len(page_images)
        session.add(job)
        session.commit()

        # 保存页面图片
        rel, width, height = storage.save_page(document.id, page_index, png_bytes)
        original_rel = f"media/pages/{document.id}/p{page_index}_original.jpg"
        import shutil
        shutil.copyfile(storage.abs(rel), storage.abs(original_rel))

        page = Page(
            document_id=document.id,
            idx=page_index,
            image_path=rel,
            width=width,
            height=height,
            rotation=0.0,
            status="processing",
        )
        session.add(page)
        session.flush()

        try:
            # 完整抽取页面
            payload = vlm.complete_json(
                profile["page_system"],
                profile["page_user"].substitute(
                    page_no=page_index, page_count=len(page_images)
                ),
                scene="exam_page_extract",
                images=[image_bytes(storage.abs(original_rel))],
            )
        except Exception as exc:
            summary.errors.append(f"第 {page_index} 页抽取失败：{exc}")
            page.status = "failed"
            session.add(page)
            session.commit()
            continue

        # 清理手写
        handwriting = _handwriting_regions(payload)
        protect_boxes = _figure_boxes(payload)
        save_clean_page(
            storage.abs(original_rel), storage.abs(rel), handwriting, protect_boxes
        )

        page.status = "ready"
        session.add(page)

        # 只处理选中的题目
        order_idx = 0
        for raw in payload.get("problems") or []:
            if not isinstance(raw, dict):
                continue
            number = str(raw.get("number") or "").strip()
            if number not in selected_set:
                continue  # 跳过未选中的题目

            stem_latex = str(raw.get("stem_latex") or "").strip()
            if not stem_latex:
                continue

            bbox = _valid_bbox(raw.get("bbox")) or [0.05, 0.05, 0.9, 0.9]
            problem = Problem(
                document_id=document.id,
                subject=options.subject,
                stem_latex=stem_latex,
                stem_text=str(raw.get("stem_text") or stem_latex).strip(),
                status=options.status,
            )
            session.add(problem)
            session.flush()
            summary.imported_count += 1

            session.add(
                Region(
                    page_id=page.id,
                    document_id=document.id,
                    problem_id=problem.id,
                    block_type="stem",
                    ink_role="print",
                    bbox=bbox,
                    page_start=page_index,
                    page_end=page_index,
                    confidence=0.92,
                    order_idx=order_idx,
                    text=problem.stem_text,
                )
            )
            order_idx += 1

            # 处理图形
            figure_paths: list[str] = []
            for fig_index, fig in enumerate(raw.get("figures") or [], start=1):
                if not isinstance(fig, dict):
                    continue
                fig_bbox = _valid_bbox(fig.get("bbox"))
                if fig_bbox is None:
                    continue
                caption = str(fig.get("caption") or f"图{fig_index}")
                crop_rel = storage.crop(rel, fig_bbox, f"{problem.id}_fig{fig_index}")
                figure_paths.append(crop_rel)
                session.add(
                    ProblemImage(
                        problem_id=problem.id,
                        image_path=crop_rel,
                        caption=f"{caption}（第{page_index}页）",
                    )
                )
                session.add(
                    Region(
                        page_id=page.id,
                        document_id=document.id,
                        problem_id=problem.id,
                        block_type="figure",
                        ink_role="print",
                        bbox=fig_bbox,
                        page_start=page_index,
                        page_end=page_index,
                        confidence=0.88,
                        order_idx=order_idx,
                        text=caption,
                    )
                )
                order_idx += 1

            imported_problems.append((problem, figure_paths))
            say(f"导入题目 {number}：{stem_latex[:40]}")

        session.commit()

    # 第二遍：对导入的题目做深度分析
    if options.with_analysis and imported_problems:
        say(f"开始深度分析：{len(imported_problems)} 道题目")
        job.stage = "tag"
        session.add(job)
        session.commit()

        for index, (problem, figure_paths) in enumerate(imported_problems, start=1):
            say(f"深度分析 {index}/{len(imported_problems)}：{problem.stem_latex[:40]}")

            images = [image_bytes(storage.abs(path)) for path in figure_paths]
            _store_analysis(session, vlm, profile, problem, images, summary)

            job.progress = 0.4 + 0.6 * index / len(imported_problems)
            job.detail_json = json.dumps(summary.as_dict(), ensure_ascii=False)
            session.add(job)
            session.commit()

    # 完成
    job.status = "done"
    job.progress = 1.0
    job.detail_json = json.dumps(summary.as_dict(), ensure_ascii=False)
    session.add(job)
    session.commit()

    say(
        f"完成：导入 {summary.imported_count} 道题目，"
        f"深度分析 {summary.analysis_count} 道，"
        f"匹配知识点 {summary.tags_matched} 个"
    )
    return summary


# ================================================================
# V2: 轻量级错题标记（复用已提取的数据）
# ================================================================

@dataclass
class MarkWrongSummary:
    """标记错题结果"""
    document_id: str = ""
    source_name: str = ""
    marked_count: int = 0
    analysis_count: int = 0
    tags_matched: int = 0
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "source_name": self.source_name,
            "marked_count": self.marked_count,
            "analysis_count": self.analysis_count,
            "tags_matched": self.tags_matched,
            "errors": self.errors,
        }


def mark_wrong_and_analyze(
    session: Session,
    document_id: str,
    selected_numbers: list[str],
    problems_data: list[dict],  # 从 extract 结果中获取的题目数据
    *,
    with_analysis: bool = True,
    subject: str = "math",
    storage: Storage | None = None,
    progress: Progress | None = None,
) -> MarkWrongSummary:
    """标记错题并进行深度分析（V2：复用已提取的数据，不再重复调用 AI 提取）
    
    这个函数假设 Document 和 Problem 已在 extract 阶段创建，
    只需要：
    1. 找到对应的 Problem 记录
    2. 标记为错题 (is_wrong=True)
    3. 对错题进行深度分析
    """
    storage = storage or Storage()
    profile = get_profile(subject)
    say = progress or (lambda _msg: None)

    summary = MarkWrongSummary(document_id=document_id)
    selected_set = set(selected_numbers)

    # 获取文档
    document = session.get(Document, document_id)
    if not document:
        summary.errors.append(f"文档不存在: {document_id}")
        return summary
    
    summary.source_name = document.source_name

    # 建立题号到题目数据的映射
    number_to_data = {p["number"]: p for p in problems_data}

    # 获取所有已存在的 Problem（通过 stem 匹配）
    existing_problems = session.query(Problem).filter(
        Problem.document_id == document_id
    ).all()

    # 建立 stem 到 Problem 的映射
    stem_to_problem = {p.stem_latex: p for p in existing_problems}

    vlm = ExamVLM(session, usage_session=session, document_id=document_id)
    problems_to_analyze: list[Problem] = []

    say(f"开始标记 {len(selected_numbers)} 道错题")

    for number in selected_numbers:
        problem_data = number_to_data.get(number)
        if not problem_data:
            summary.errors.append(f"题目 {number} 数据不存在")
            continue

        stem = problem_data.get("stem", "")
        problem = stem_to_problem.get(stem)
        
        if not problem:
            # 如果找不到匹配的 Problem，可能是 extract 阶段出错，需要创建
            say(f"题目 {number} 不存在，创建新记录")
            problem = Problem(
                document_id=document_id,
                subject=subject,
                stem_latex=stem,
                stem_text=stem,
                status="pending",
            )
            session.add(problem)
            session.flush()

        # 标记为错题
        problem.is_wrong = True
        problem.status = "pending" if with_analysis else "approved"
        session.add(problem)
        summary.marked_count += 1
        problems_to_analyze.append(problem)

    session.commit()

    # 深度分析
    if with_analysis and problems_to_analyze:
        say(f"开始深度分析 {len(problems_to_analyze)} 道错题")
        
        for index, problem in enumerate(problems_to_analyze, start=1):
            say(f"分析 {index}/{len(problems_to_analyze)}: {problem.stem_latex[:30]}...")
            
            try:
                payload = vlm.complete_json(
                    profile["analysis_system"],
                    profile["analysis_user"].substitute(stem=problem.stem_latex),
                    scene="exam_analysis",
                    images=[],  # 暂无配图
                )
                
                # 存储分析结果
                answer = str(payload.get("answer") or "").strip()
                if answer:
                    session.add(
                        Solution(
                            problem_id=problem.id,
                            kind="reference",
                            latex=answer,
                            ink_role="print",
                            confidence=0.95,
                        )
                    )

                session.add(
                    Solution(
                        problem_id=problem.id,
                        kind="analysis",
                        latex=json.dumps(payload, ensure_ascii=False),
                        ink_role="print",
                        confidence=0.90,
                    )
                )

                # 知识点匹配
                for kp in payload.get("knowledge_points") or []:
                    kp_name = str(kp).strip()
                    if not kp_name:
                        continue
                    tag, is_approved = _find_tag(session, kp_name)
                    if tag:
                        session.add(
                            ProblemTag(problem_id=problem.id, tag_id=tag.id)
                        )
                        summary.tags_matched += 1

                problem.status = "approved"
                session.add(problem)
                summary.analysis_count += 1
                
            except Exception as exc:
                summary.errors.append(f"分析题目 {problem.id} 失败: {exc}")
                say(f"分析失败: {exc}")

            session.commit()

    say(f"标记完成: {summary.marked_count} 道错题, 分析 {summary.analysis_count} 道")
    return summary
