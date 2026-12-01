"""把一份 PDF 试卷结构化入库：去手写 → 逐题 LaTeX → 图形附件 → AI 标准答案。"""

from __future__ import annotations

import io
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from PIL import Image
from sqlalchemy.orm import Session

from ..models import (
    Document,
    Job,
    Mark,
    Page,
    Problem,
    ProblemImage,
    ProblemTag,
    Region,
    Solution,
    Tag,
)
from ..storage import Storage
from ..textutil import normalize_name
from .cleaner import save_clean_page
from .prompts import PROMPT_VERSION, get_profile
from .vlm import ExamVLM, image_bytes

Progress = Callable[[str], None]


@dataclass
class ImportOptions:
    subject: str = "math"
    status: str = "draft"
    page_limit: int | None = None
    solution_limit: int | None = None
    skip_solutions: bool = False


@dataclass
class ImportSummary:
    document_id: str = ""
    source_name: str = ""
    page_count: int = 0
    problem_count: int = 0
    figure_count: int = 0
    loose_figures: list[dict[str, Any]] = field(default_factory=list)
    answers: int = 0
    tags_matched: int = 0
    tags_pending: int = 0
    errors: list[str] = field(default_factory=list)
    clean_stats: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "source_name": self.source_name,
            "page_count": self.page_count,
            "problem_count": self.problem_count,
            "figure_count": self.figure_count,
            "loose_figures": self.loose_figures,
            "answers": self.answers,
            "tags_matched": self.tags_matched,
            "tags_pending": self.tags_pending,
            "errors": self.errors,
            "clean_stats": self.clean_stats,
            "prompt_version": PROMPT_VERSION,
        }


def render_pdf_pages(
    pdf_path: str | Path, *, scale: float = 2.2, max_pages: int | None = None
) -> list[bytes]:
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:  # pragma: no cover - 环境缺依赖时的提示
        raise RuntimeError("缺少 pypdfium2，请先执行：pip install pypdfium2") from exc

    pdf = pdfium.PdfDocument(str(pdf_path))
    pages: list[bytes] = []
    try:
        total = len(pdf) if max_pages is None else min(len(pdf), max_pages)
        for i in range(total):
            bitmap = pdf[i].render(scale=scale)
            image = bitmap.to_pil().convert("RGB")
            buffer = Path("/tmp") / f"exam-render-{i + 1}.png"
            image.save(buffer, format="PNG")
            pages.append(buffer.read_bytes())
            buffer.unlink(missing_ok=True)
    finally:
        pdf.close()
    return pages


def _handwriting_regions(payload: dict[str, Any]) -> list[dict[str, Any]]:
    regions = payload.get("handwriting_regions")
    if regions is None:
        regions = payload.get("handwriting_boxes") or []
        regions = [{"bbox": bbox, "kind": "scratch", "note": ""} for bbox in regions]
    normalized: list[dict[str, Any]] = []
    for region in regions:
        if not isinstance(region, dict):
            continue
        bbox = region.get("bbox")
        if not isinstance(bbox, list) or len(bbox) != 4:
            continue
        normalized.append(
            {
                "bbox": [float(v) for v in bbox],
                "kind": str(region.get("kind") or "scratch"),
                "note": str(region.get("note") or ""),
            }
        )
    return normalized


def _valid_bbox(value: Any) -> list[float] | None:
    if not isinstance(value, list) or len(value) != 4:
        return None
    try:
        bbox = [float(v) for v in value]
    except (TypeError, ValueError):
        return None
    if bbox[2] <= 0 or bbox[3] <= 0:
        return None
    return [max(0.0, min(1.0, v)) for v in bbox]


def _is_listening(section: str) -> bool:
    """听力题整段跳过：模型偶尔仍会输出，这里按大题名兜底过滤。"""
    text = section.strip().lower()
    return "listening" in text or "听力" in text


def _sub_questions(raw: dict[str, Any]) -> list[dict[str, str]]:
    """保留同一材料下每个小问的题号、完整题干和选项。"""
    items: list[dict[str, str]] = []
    for raw_item in raw.get("sub_questions") or []:
        if not isinstance(raw_item, dict):
            continue
        stem = str(raw_item.get("stem") or raw_item.get("stem_latex") or "").strip()
        if not stem:
            continue
        items.append(
            {
                "number": str(raw_item.get("number") or "").strip(),
                "stem": stem,
            }
        )
    return items


def _stem_with_subquestions(stem: str, items: list[dict[str, str]]) -> str:
    """主题干保存完整语料，小问依次附后，供展示和逐小问分析使用。"""
    blocks = [stem.strip()]
    for item in items:
        number = item["number"]
        label = f"({number})" if number else ""
        blocks.append(f"{label} {item['stem']}".strip())
    return "\n\n".join(block for block in blocks if block)


def _merge_subquestion_stem(previous: str, current: str) -> str:
    """跨页小问优先采用补全后的完整版本，避免重复拼接。"""
    if not previous:
        return current
    if previous in current:
        return current
    if current in previous:
        return previous
    return f"{previous}\n{current}"


def _problem_for_region(
    problems: list[tuple[Problem, list[float]]], bbox: list[float]
) -> Problem | None:
    cx = bbox[0] + bbox[2] / 2
    cy = bbox[1] + bbox[3] / 2
    for problem, pbox in problems:
        if pbox[0] <= cx <= pbox[0] + pbox[2] and pbox[1] <= cy <= pbox[1] + pbox[3]:
            return problem
    return None


def _figure_boxes(payload: dict[str, Any]) -> list[list[float]]:
    """本页所有图形区域：清洗时保护图形线条不被当成手写擦掉。"""
    boxes: list[list[float]] = []
    for raw in payload.get("problems") or []:
        if not isinstance(raw, dict):
            continue
        for fig in raw.get("figures") or []:
            if isinstance(fig, dict):
                bbox = _valid_bbox(fig.get("bbox"))
                if bbox is not None:
                    boxes.append(bbox)
    for fig in payload.get("loose_figures") or []:
        if isinstance(fig, dict):
            bbox = _valid_bbox(fig.get("bbox"))
            if bbox is not None:
                boxes.append(bbox)
    return boxes


def _ensure_tag(session: Session, name: str, tag_type: str = "knowledge") -> tuple[Tag | None, bool]:
    """返回 (词表中的标签, 是否已审核)。未命中时不新建标签，知识点仍保留在 AI 解析 JSON 中。"""
    normalized = normalize_name(name)
    if not normalized:
        return None, False
    tag = (
        session.query(Tag)
        .filter(Tag.type == tag_type, Tag.normalized_name == normalized)
        .first()
    )
    if tag is None:
        return None, False
    return tag, tag.status == "approved"


def _solution_payload(data: dict[str, Any]) -> dict[str, Any]:
    steps = data.get("steps") or []
    if isinstance(steps, str):
        steps = [steps]
    points = data.get("knowledge_points") or []
    if isinstance(points, str):
        points = [points]
    methods = data.get("methods") or []
    if isinstance(methods, str):
        methods = [methods]
    mistakes = data.get("common_mistakes") or []
    if isinstance(mistakes, str):
        mistakes = [mistakes]
    parts = data.get("parts") or []
    if isinstance(parts, dict):
        parts = [parts]
    return {
        "answer": str(data.get("answer") or "").strip(),
        "steps": [str(item).strip() for item in steps if str(item).strip()],
        "knowledge_points": [str(item).strip() for item in points if str(item).strip()],
        "methods": [str(item).strip() for item in methods if str(item).strip()],
        "thinking_path": str(data.get("thinking_path") or "").strip(),
        "difficulty": str(data.get("difficulty") or "medium").strip().lower(),
        "common_mistakes": [str(item).strip() for item in mistakes if str(item).strip()],
        "parts": [item for item in parts if isinstance(item, dict)],
    }


def _solve_and_store(
    session: Session,
    vlm: ExamVLM,
    profile: dict[str, Any],
    problem: Problem,
    images: list[tuple[str, bytes]],
    summary: ImportSummary,
) -> None:
    """调用标准答案 Prompt，并写入 reference/ai 两条 Solution 与命中标签。"""
    payload = vlm.complete_json(
        profile["solution_system"],
        profile["solution_user"].substitute(stem=problem.stem_latex),
        scene="exam_solution",
        images=images,
    )
    solution = _solution_payload(payload)
    session.add(
        Solution(
            problem_id=problem.id,
            kind="reference",
            latex=solution["answer"] or "（模型未给出答案）",
            ink_role="print",
            confidence=0.95,
        )
    )
    session.add(
        Solution(
            problem_id=problem.id,
            kind="ai",
            latex=json.dumps(solution, ensure_ascii=False, indent=2),
            ink_role="ignore",
            confidence=0.9,
        )
    )
    summary.answers += 1

    existing = {
        row.tag_id
        for row in session.query(ProblemTag).filter(ProblemTag.problem_id == problem.id)
    }
    knowledge_points = list(solution["knowledge_points"])
    method_names = list(solution["methods"])
    for part in solution.get("parts") or []:
        for point in part.get("knowledge_points") or []:
            if str(point).strip() and str(point).strip() not in knowledge_points:
                knowledge_points.append(str(point).strip())
        for method in part.get("methods") or []:
            if str(method).strip() and str(method).strip() not in method_names:
                method_names.append(str(method).strip())

    for point in knowledge_points:
        tag, approved = _ensure_tag(session, point)
        if tag is None:
            continue
        if approved and tag.id not in existing:
            session.add(
                ProblemTag(
                    problem_id=problem.id,
                    tag_id=tag.id,
                    weight=1.0,
                    source="ai",
                )
            )
            existing.add(tag.id)
            summary.tags_matched += 1
        elif not approved:
            summary.tags_pending += 1

    for method in method_names:
        tag, approved = _ensure_tag(session, method, tag_type="method")
        if tag is None:
            continue
        if approved and tag.id not in existing:
            session.add(
                ProblemTag(
                    problem_id=problem.id,
                    tag_id=tag.id,
                    weight=1.0,
                    source="ai",
                )
            )
            existing.add(tag.id)
            summary.tags_matched += 1
        elif not approved:
            summary.tags_pending += 1


def import_exam_pdf(
    session: Session,
    pdf_path: str | Path,
    *,
    options: ImportOptions | None = None,
    storage: Storage | None = None,
    progress: Progress | None = None,
) -> ImportSummary:
    pdf_path = Path(pdf_path)
    options = options or ImportOptions()
    page_images = render_pdf_pages(pdf_path)
    if options.page_limit:
        page_images = page_images[: options.page_limit]
    return import_exam_pages(
        session,
        page_images,
        source_name=pdf_path.name,
        options=options,
        storage=storage,
        progress=progress,
    )


def import_exam_pages(
    session: Session,
    page_images: list[bytes],
    *,
    source_name: str,
    options: ImportOptions | None = None,
    storage: Storage | None = None,
    progress: Progress | None = None,
    job: Job | None = None,
    document: Document | None = None,
    finalize: bool = True,
    check_cancelled: Callable[[], None] | None = None,
) -> ImportSummary:
    """把已经渲染好的试卷页图片结构化入库；可复用外部 job/document 以便与答题卡判分串成一次任务。"""
    options = options or ImportOptions()
    storage = storage or Storage()
    profile = get_profile(options.subject)
    say = progress or (lambda _msg: None)

    summary = ImportSummary(source_name=source_name)

    if document is None:
        document = Document(subject=options.subject, source_name=source_name, page_count=0)
        session.add(document)
        session.flush()
    summary.document_id = document.id

    if job is None:
        job = Job(
            document_id=document.id,
            stage="preprocess",
            status="running",
            progress=0.0,
        )
    else:
        job.document_id = document.id
        job.stage = "preprocess"
        job.status = "running"
        job.progress = 0.0
    job.detail_json = json.dumps({"prompt_version": PROMPT_VERSION}, ensure_ascii=False)
    session.add(job)
    session.commit()

    if options.page_limit:
        page_images = page_images[: options.page_limit]
    document.page_count = len(page_images)
    session.add(document)
    session.commit()
    summary.page_count = len(page_images)
    say(f"试卷页渲染完成：{len(page_images)} 页")

    vlm = ExamVLM(session, usage_session=session, job_id=job.id, document_id=document.id)
    solved: list[tuple[Problem, list[str]]] = []
    by_number: dict[str, Problem] = {}
    seen_numbers: set[str] = set()
    previous_problem: Problem | None = None
    previous_continues = False
    problem_passages: dict[str, list[str]] = {}
    problem_text_passages: dict[str, list[str]] = {}
    problem_subquestions: dict[str, dict[str, str]] = {}

    for page_index, png_bytes in enumerate(page_images, start=1):
        say(f"第 {page_index}/{len(page_images)} 页：版面分析与 LaTeX 抽取")
        if job is not None:
            job.progress = 0.58 * (page_index - 1) / len(page_images) + 0.01
            session.add(job)
            session.commit()
        rel, width, height = storage.save_page(document.id, page_index, png_bytes)
        original_rel = f"media/pages/{document.id}/p{page_index}_original.jpg"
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
            page_prompt = profile["page_user"].substitute(
                page_no=page_index, page_count=len(page_images)
            )
            if options.subject == "english" and previous_problem is not None:
                # 单页图片无法判断开头是否为续文，把上一页末尾交给模型做上下文判断。
                page_prompt += (
                    "\n\n上一页最后一道大题的上下文（只用于判断跨页续接，不要重复转录）：\n"
                    f"number: {previous_problem.number}\n"
                    f"section: {previous_problem.section}\n"
                    f"continues: {str(previous_continues).lower()}\n"
                    f"末尾文字：\n{previous_problem.stem_text[-1200:]}\n"
                    "若本页开头延续这段文章、对话、表格或小问，本页第一道 problem 必须设置 "
                    "continued=true，number 沿用上面的主题号，只转录本页新增内容。"
                )
            payload = vlm.complete_json(
                profile["page_system"],
                page_prompt,
                scene="exam_page_extract",
                images=[image_bytes(storage.abs(original_rel))],
            )
        except Exception as exc:  # noqa: BLE001
            summary.errors.append(f"第 {page_index} 页抽取失败：{exc}")
            page.status = "failed"
            session.add(page)
            session.commit()
            say(f"第 {page_index} 页抽取失败：{exc}")
            continue

        handwriting = _handwriting_regions(payload)
        protect_boxes = _figure_boxes(payload)
        clean_stats = save_clean_page(
            storage.abs(original_rel), storage.abs(rel), handwriting, protect_boxes
        )
        summary.clean_stats.append({"page": page_index, **clean_stats.as_dict()})

        with Image.open(storage.abs(rel)) as cleaned:
            page.width, page.height = cleaned.size
        page.status = "ready"
        session.add(page)

        page_problems: list[tuple[Problem, list[float]]] = []
        order_idx = 0
        page_continues = False
        for raw in payload.get("problems") or []:
            if not isinstance(raw, dict):
                continue
            passage_latex = str(raw.get("stem_latex") or "").strip()
            section = str(raw.get("section") or "").strip()
            if _is_listening(section):
                continue
            sub_questions = _sub_questions(raw)
            if not passage_latex and not sub_questions:
                continue
            number = str(raw.get("number") or "").strip()
            if not re.search(r"\d", number) and sub_questions:
                # 阅读大题常只有 A/B/C 字母，主题号统一用第一小问的阿拉伯数字。
                number = sub_questions[0]["number"]
            bbox = _valid_bbox(raw.get("bbox")) or [0.05, 0.05, 0.9, 0.9]

            continued = bool(raw.get("continued")) or passage_latex.startswith("（续）")
            passage_text = str(raw.get("stem_text") or raw.get("stem_latex") or "").strip()
            if options.subject == "english":
                passage_latex = passage_latex.lstrip("（续）").strip()
                passage_text = passage_text.lstrip("（续）").strip()
            stem_text = _stem_with_subquestions(passage_text, sub_questions)
            target = previous_problem if continued and options.subject == "english" else None
            if target is None and options.subject == "english" and number:
                target = by_number.get(number)
            if target is None and options.subject != "english" and number:
                # 其他学科保持原行为：不同大题可重复使用题号，不自动合并。
                if number in seen_numbers:
                    passage_latex = f"（续）{passage_latex}"
                    passage_text = f"（续）{passage_text}"
                    stem_text = _stem_with_subquestions(passage_text, sub_questions)
                else:
                    seen_numbers.add(number)

            if target is not None:
                problem = target
            else:
                problem = Problem(
                    document_id=document.id,
                    subject=options.subject,
                    number=number,
                    section=section,
                    stem_latex="",
                    stem_text="",
                    status=options.status,
                )
                session.add(problem)
                session.flush()
                summary.problem_count += 1
                if options.subject == "english" and number:
                    by_number[number] = problem

            passages = problem_passages.setdefault(problem.id, [])
            text_passages = problem_text_passages.setdefault(problem.id, [])
            parts = problem_subquestions.setdefault(problem.id, {})
            if passage_latex:
                passages.append(passage_latex)
            if passage_text:
                text_passages.append(passage_text)
            for item in sub_questions:
                key = item["number"] or f"_{len(parts) + 1}"
                previous_part = parts.get(key, "")
                if continued and len(item["stem"]) >= len(previous_part):
                    # 续页重复题号时表示补全上一页的未完小问，采用更完整的新版本。
                    parts[key] = item["stem"]
                else:
                    parts[key] = _merge_subquestion_stem(previous_part, item["stem"])
            ordered_parts = [
                {"number": key, "stem": value} for key, value in parts.items()
            ]
            # 语料和小问分别跨页合并，最后统一组装，避免续文插到已抽取小问之后。
            problem.stem_latex = _stem_with_subquestions(
                "\n\n".join(passages), ordered_parts
            )
            problem.stem_text = _stem_with_subquestions(
                "\n\n".join(text_passages), ordered_parts
            )
            session.add(problem)
            page_problems.append((problem, bbox))
            page_continues = bool(raw.get("continues"))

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
                    text=stem_text,
                )
            )
            order_idx += 1

            figure_paths: list[str] = []
            for fig_index, fig in enumerate(raw.get("figures") or [], start=1):
                if not isinstance(fig, dict):
                    continue
                fig_bbox = _valid_bbox(fig.get("bbox"))
                if fig_bbox is None:
                    continue
                caption = str(fig.get("caption") or f"图{fig_index}")
                crop_rel = storage.crop(
                    rel, fig_bbox, f"{problem.id}_fig{fig_index}"
                )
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
                summary.figure_count += 1
            if figure_paths:
                solved.append((problem, [str(path) for path in figure_paths]))

        # 记录本页末尾上下文，供下一页判断是否属于同一篇材料。
        if page_problems:
            previous_problem = page_problems[-1][0]
            previous_continues = page_continues

        for region in handwriting:
            problem = _problem_for_region(page_problems, region["bbox"])
            session.add(
                Region(
                    page_id=page.id,
                    document_id=document.id,
                    problem_id=problem.id if problem else None,
                    block_type="ink",
                    ink_role="handwriting",
                    bbox=region["bbox"],
                    page_start=page_index,
                    page_end=page_index,
                    confidence=0.8,
                    order_idx=order_idx,
                    text=f"{region['kind']}: {region['note']}".strip(": "),
                )
            )
            order_idx += 1

        for loose_index, fig in enumerate(payload.get("loose_figures") or [], start=1):
            if not isinstance(fig, dict):
                continue
            fig_bbox = _valid_bbox(fig.get("bbox"))
            if fig_bbox is None:
                continue
            caption = str(fig.get("caption") or f"未归属图形{loose_index}")
            crop_rel = storage.crop(
                rel, fig_bbox, f"{document.id}_loose_p{page_index}_{loose_index}"
            )
            summary.loose_figures.append(
                {"page": page_index, "caption": caption, "image_path": crop_rel}
            )
            session.add(
                Region(
                    page_id=page.id,
                    document_id=document.id,
                    problem_id=None,
                    block_type="figure",
                    ink_role="print",
                    bbox=fig_bbox,
                    page_start=page_index,
                    page_end=page_index,
                    confidence=0.7,
                    order_idx=order_idx,
                    text=f"{caption}（未归属）",
                )
            )
            order_idx += 1

        job.stage = "recognize"
        job.progress = 0.6 * page_index / len(page_images)
        job.detail_json = json.dumps(summary.as_dict(), ensure_ascii=False)
        session.add(job)
        session.commit()
        say(
            f"第 {page_index} 页完成：题目 {len(page_problems)} 道，"
            f"图形 {sum(len(p.get('figures') or []) for p in payload.get('problems') or [])} 个，"
            f"手写区域 {len(handwriting)} 处（擦除 {clean_stats.removed + clean_stats.filled}，"
            f"保护印刷跳过 {clean_stats.skipped}）"
        )

    if options.skip_solutions:
        job.stage = "tag"
        job.status = "done" if finalize else "running"
        job.progress = 1.0 if finalize else 0.85
        job.detail_json = json.dumps(summary.as_dict(), ensure_ascii=False)
        session.add(job)
        session.commit()
        return summary

    say(f"开始生成标准答案：{len(solved)} 道带图题 + {summary.problem_count - len(solved)} 道无图题")
    all_problems = (
        session.query(Problem)
        .filter(Problem.document_id == document.id)
        .order_by(Problem.created_at.asc())
        .all()
    )
    figure_map = {problem.id: paths for problem, paths in solved}
    for index, problem in enumerate(all_problems, start=1):
        if options.solution_limit and index > options.solution_limit:
            break
        say(f"标准答案 {index}/{len(all_problems)}：{problem.stem_latex[:40]}")
        try:
            images = [
                image_bytes(storage.abs(path)) for path in figure_map.get(problem.id, [])
            ]
            _solve_and_store(session, vlm, profile, problem, images, summary)
        except Exception as exc:  # noqa: BLE001
            summary.errors.append(f"标准答案失败（{problem.stem_latex[:30]}）：{exc}")
            say(f"标准答案失败：{exc}")
            continue

        job.progress = 0.6 + 0.4 * index / max(1, len(all_problems))
        job.detail_json = json.dumps(summary.as_dict(), ensure_ascii=False)
        session.add(job)
        session.commit()

    job.stage = "tag"
    job.status = "done" if finalize else "running"
    job.progress = 1.0 if finalize else 0.85
    job.detail_json = json.dumps(summary.as_dict(), ensure_ascii=False)
    session.add(job)
    session.commit()
    say(
        f"完成：{summary.problem_count} 道题，{summary.figure_count} 张图形，"
        f"{summary.answers} 道标准答案，{len(summary.errors)} 个错误"
    )
    return summary


def backfill_solutions(
    session: Session,
    document_id: str,
    *,
    storage: Storage | None = None,
    progress: Progress | None = None,
) -> ImportSummary:
    """为已入库但缺少标准答案的题目补齐答案，图形附件直接复用库中记录。"""
    storage = storage or Storage()
    say = progress or (lambda _msg: None)

    document = session.get(Document, document_id)
    if document is None:
        raise ValueError(f"找不到文档：{document_id}")
    profile = get_profile(document.subject)
    summary = ImportSummary(
        document_id=document.id,
        source_name=document.source_name,
        page_count=document.page_count,
    )

    problems = (
        session.query(Problem)
        .filter(Problem.document_id == document.id)
        .order_by(Problem.created_at.asc())
        .all()
    )
    summary.problem_count = len(problems)
    problem_ids = [problem.id for problem in problems]
    answered = (
        {
            row[0]
            for row in session.query(Solution.problem_id).filter(
                Solution.problem_id.in_(problem_ids), Solution.kind == "reference"
            )
        }
        if problem_ids
        else set()
    )
    missing = [problem for problem in problems if problem.id not in answered]
    say(f"待补标准答案：{len(missing)}/{len(problems)}")
    if not missing:
        return summary

    vlm = ExamVLM(session, usage_session=session, document_id=document.id)
    for index, problem in enumerate(missing, start=1):
        say(f"补答案 {index}/{len(missing)}：{problem.stem_latex[:40]}")
        try:
            images = [
                image_bytes(storage.abs(image.image_path))
                for image in session.query(ProblemImage)
                .filter(ProblemImage.problem_id == problem.id)
                .order_by(ProblemImage.id.asc())
                .all()
            ]
            _solve_and_store(session, vlm, profile, problem, images, summary)
            session.commit()
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            summary.errors.append(f"标准答案失败（{problem.stem_latex[:30]}）：{exc}")
            say(f"标准答案失败：{exc}")

    say(f"补齐完成：新增 {summary.answers} 道，失败 {len(summary.errors)} 道")
    return summary


# ---------------------------------------------------------------- 答题卡判分


def _problem_number(stem_latex: str) -> str:
    """从题干 LaTeX 里取题号：优先 \\textbf{1.}，其次行首 1.。"""
    match = re.search(r"\\textbf\{\s*(\d+)\s*[.．、]", stem_latex or "")
    if match:
        return match.group(1)
    match = re.match(r"\s*(\d+)\s*[.．、]", stem_latex or "")
    return match.group(1) if match else ""


def _answer_number(raw: str) -> str:
    """把答题卡上的题号归一到题号：20(1) / 第20题 → 20；拿不到数字返回空串。"""
    match = re.match(r"^\s*第?\s*(\d+)", raw or "")
    return match.group(1) if match else ""


def _answer_text(entry: dict[str, Any]) -> str:
    return str(
        entry.get("student_answer_latex") or entry.get("student_answer_text") or ""
    ).strip()


def _join_parts(parts: list[str]) -> str:
    """把同一题在多个切片里抄到的片段按阅读顺序拼起来，去掉重叠部分。"""
    out: list[str] = []
    for raw_text in parts:
        text = raw_text.strip()
        if not text:
            continue
        if not out:
            out.append(text)
            continue
        prev = out[-1]
        if text in prev:
            continue
        if prev in text:
            out[-1] = text
            continue
        limit = min(len(prev), len(text), 120)
        for n in range(limit, 3, -1):
            if prev[-n:] == text[:n]:
                out[-1] = prev + text[n:]
                break
        else:
            out.append(text)
    return "；".join(out)


def _merge_answer(
    entries: dict[str, dict[str, Any]], number: str, raw: dict[str, Any]
) -> None:
    """同一题可能被多个切片抄到（长解答题跨切片、或重叠区重复），合并成一条。

    选择题/填空题是短答案，重复抄录时取置信度更高的一次；
    解答题片段较长，按阅读顺序拼接，避免只剩开头一句。
    """
    text = _answer_text(raw)
    if not text:
        return
    current = entries.get(number)
    if current is None:
        merged = dict(raw)
        merged["_parts"] = [text]
        merged["student_answer_latex"] = text
        entries[number] = merged
        return
    parts = list(current.get("_parts") or [_answer_text(current)])
    if len(text) < 25 and all(len(part) < 25 for part in parts):
        try:
            if float(raw.get("confidence") or 0) > float(current.get("confidence") or 0):
                current.update(raw)
                current["_parts"] = [text]
                current["student_answer_latex"] = text
        except (TypeError, ValueError):
            pass
        return
    parts.append(text)
    current["_parts"] = parts
    combined = _join_parts(parts)
    current["student_answer_latex"] = combined
    current["student_answer_text"] = combined
    try:
        current["confidence"] = max(
            float(current.get("confidence") or 0), float(raw.get("confidence") or 0)
        )
    except (TypeError, ValueError):
        pass


def _panel_boxes(img: Image.Image) -> list[tuple[int, int, int, int]]:
    """找答题卡的竖直分栏。多页拼成一张扫描图（如 3 栏）时返回各栏裁剪框，否则返回空。"""
    width, height = img.size
    if width < 200 or height < 200:
        return []
    sample_w = 360
    sample_h = max(1, round(height * sample_w / width))
    gray = img.convert("L").resize((sample_w, sample_h))
    pixels = gray.load()
    # 忽略最上/最下 8%：装订线与定位块会干扰空列判断
    top = int(sample_h * 0.08)
    bottom = max(top + 1, int(sample_h * 0.92))
    span = bottom - top
    raw = [
        sum(1 for y in range(top, bottom) if pixels[x, y] < 170) / span for x in range(sample_w)
    ]
    # 5 列滑动平均压掉扫描噪点，再取连续空白带
    ink: list[float] = []
    for x in range(sample_w):
        lo, hi = max(0, x - 2), min(sample_w, x + 3)
        ink.append(sum(raw[lo:hi]) / (hi - lo))
    gutters: list[tuple[int, int]] = []
    start: int | None = None
    for x, value in enumerate(ink):
        if value < 0.02:
            start = x if start is None else start
        elif start is not None:
            gutters.append((start, x))
            start = None
    if start is not None:
        gutters.append((start, sample_w))
    # 栏间空白带：不能贴边、不能太窄、也不能宽到是整页留白
    gutters = [
        (a, b)
        for a, b in gutters
        if a > 0
        and b < sample_w
        and sample_w * 0.004 <= b - a <= sample_w * 0.22
    ]
    if not gutters:
        return []
    # 拼页分栏是等宽布局：按 3/2/4 栏假设，在等分位置附近找空白带下刀
    for count in (3, 2, 4):
        step = sample_w / count
        cuts = [0]
        for k in range(1, count):
            target = k * step
            best: tuple[float, tuple[int, int]] | None = None
            for a, b in gutters:
                distance = 0.0 if a <= target <= b else min(abs(target - a), abs(target - b))
                if distance > step * 0.2:
                    continue
                if best is None or distance < best[0]:
                    best = (distance, (a, b))
            if best is None:
                break
            a, b = best[1]
            cuts.append((a + b) // 2)
        if len(cuts) != count:
            continue
        cuts.append(sample_w)
        widths = [cuts[i + 1] - cuts[i] for i in range(count)]
        mean = sample_w / count
        if any(w < mean * 0.7 or w > mean * 1.3 for w in widths):
            continue
        scale = width / sample_w
        boxes = [
            (
                max(0, round(cuts[i] * scale) - 3),
                0,
                min(width, round(cuts[i + 1] * scale) + 3),
                height,
            )
            for i in range(count)
        ]
        if all(b - a >= width / 6 for a, _, b, _ in boxes):
            return boxes
    return []


def _cut_rows(panel: Image.Image, step: int) -> list[int]:
    """沿行方向找下刀位置：优先落在题与题之间的空白行，避免切断手写作答。"""
    width, height = panel.size
    sample_w = 360
    sample_h = max(1, round(height * sample_w / width))
    pixels = panel.convert("L").resize((sample_w, sample_h)).load()
    ink = [
        sum(1 for x in range(sample_w) if pixels[x, y] < 170) / sample_w
        for y in range(sample_h)
    ]
    smooth = []
    for y in range(sample_h):
        lo, hi = max(0, y - 1), min(sample_h, y + 2)
        smooth.append(sum(ink[lo:hi]) / (hi - lo))
    blank = [y for y, value in enumerate(smooth) if value < 0.012]
    scale = height / sample_h
    scale_step = step / scale
    cuts = [0]
    while height - cuts[-1] > step * 1.35:
        target = (cuts[-1] + step) / scale
        window = [
            y
            for y in blank
            if abs(y - target) <= scale_step * 0.45 and y * scale > cuts[-1] + step * 0.5
        ]
        if window:
            pick = min(window, key=lambda y: abs(y - target))
            cuts.append(round(pick * scale))
        else:
            cuts.append(round(target * scale))
    cuts.append(height)
    return cuts


def _split_answer_panels(data: bytes) -> list[bytes]:
    """答题卡切成「栏 × 纵向切片」后分别送模型。

    先按 _panel_boxes 找拼页分栏；再沿题间空白行切成高约为宽 1.35 倍的切片。
    切片接近竖版比例，模型不会把长边压缩掉，手写细节得以保留；
    切点落在空白处，题目不会被切散，题号归属也更稳定。
    """
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception:
        return [data]
    img = img.convert("RGB")
    width, height = img.size
    boxes = _panel_boxes(img) or [(0, 0, width, height)]
    pieces: list[bytes] = []
    for box in boxes:
        panel = img.crop(box)
        panel_w, panel_h = panel.size
        if panel_h <= panel_w * 1.35:
            tops = [0, panel_h]
        else:
            tops = _cut_rows(panel, max(1, int(panel_w * 1.35)))
        for top, bottom in zip(tops, tops[1:]):
            if bottom - top < 40:
                continue
            buf = io.BytesIO()
            panel.crop((0, top, panel_w, bottom)).save(buf, format="PNG")
            pieces.append(buf.getvalue())
    return pieces


def _compare_with_reference(
    vlm: ExamVLM,
    system: str,
    user_template: Any,
    entries: dict[str, dict[str, Any]],
    reference: dict[str, str],
    by_number: dict[str, Problem],
) -> dict[str, dict[str, Any]]:
    """把抄录到的学生作答与标准答案做纯文本比对，返回 题号 -> 判定。"""
    lines: list[str] = []
    for number in sorted(entries, key=lambda n: int(n) if n.isdigit() else 10**6):
        problem = by_number.get(number)
        raw = entries[number]
        student = str(
            raw.get("student_answer_latex") or raw.get("student_answer_text") or ""
        ).strip()
        answer = (reference.get(problem.id) if problem is not None else None) or ""
        stem = (problem.stem_latex if problem is not None else "") or ""
        lines.append(
            f"第{number}题\n题面：{stem.strip()[:400] or '（缺失）'}\n"
            f"学生作答：{student or '（空）'}\n标准答案：{answer or '（缺失）'}"
        )
    payload = vlm.complete_json(
        system,
        user_template.substitute(pairs="\n\n".join(lines)),
        scene="exam_answer_compare",
    )
    verdicts: dict[str, dict[str, Any]] = {}
    for raw in payload.get("answers") or []:
        if not isinstance(raw, dict):
            continue
        number = str(raw.get("number") or "").strip()
        if number:
            verdicts[number] = raw
    return verdicts


def analyze_answer_sheet(
    session: Session,
    document_id: str,
    answer_images: list[bytes],
    *,
    storage: Storage | None = None,
    progress: Progress | None = None,
    job: Job | None = None,
) -> dict[str, Any]:
    """识别答题卡手写作答，按题号与标准答案比对，写入 student Solution 与 Mark。"""
    storage = storage or Storage()
    say = progress or (lambda _msg: None)
    document = session.get(Document, document_id)
    if document is None:
        raise ValueError(f"找不到文档：{document_id}")
    profile = get_profile(document.subject)

    problems = (
        session.query(Problem)
        .filter(Problem.document_id == document.id)
        .order_by(Problem.created_at.asc())
        .all()
    )
    by_number: dict[str, Problem] = {}
    for problem in problems:
        number = _problem_number(problem.stem_latex)
        if number and number not in by_number:
            by_number[number] = problem

    problem_ids = [problem.id for problem in problems]
    reference: dict[str, str] = {}
    if problem_ids:
        for row in (
            session.query(Solution)
            .filter(Solution.problem_id.in_(problem_ids), Solution.kind == "reference")
            .all()
        ):
            reference[row.problem_id] = row.latex

    summary: dict[str, Any] = {
        "page_count": 0,
        "matched": 0,
        "right": 0,
        "wrong": 0,
        "partial": 0,
        "unknown": 0,
        "unmatched_numbers": [],
        "saved_pages": [],
    }
    if not answer_images:
        return summary

    vlm = ExamVLM(
        session,
        usage_session=session,
        job_id=job.id if job else None,
        document_id=document.id,
    )
    entries: dict[str, dict[str, Any]] = {}
    panels_done = 0
    known = sorted((int(n) for n in by_number if n.isdigit()))
    scope = f"{known[0]}–{known[-1]}" if known else "未知"
    last_number = ""

    # 第一步：只抄录学生手写作答（不给标准答案，避免模型照着答案反推卷面）
    page_panels = [
        (idx, data, _split_answer_panels(data))
        for idx, data in enumerate(answer_images, start=1)
    ]
    total_panels = sum(len(panels) for _idx, _data, panels in page_panels) or 1
    for idx, data, panels in page_panels:
        rel, _width, _height = storage.save_answer_page(document.id, idx, data)
        summary["saved_pages"].append(rel)
        summary["page_count"] += 1
        for panel_no, panel in enumerate(panels, start=1):
            say(
                f"答题卡第 {idx}/{len(answer_images)} 页"
                f"第 {panel_no}/{len(panels)} 片：抄录作答"
            )
            if last_number:
                prev_hint = (
                    f"上一个切片最后抄到的题号是 {last_number}；"
                    f"本卷题号共 {len(known)} 题（{scope}）。"
                )
            else:
                prev_hint = f"本切片是答题卡开头；本卷题号共 {len(known)} 题（{scope}）。"
            payload = vlm.complete_json(
                profile["answer_read_system"],
                profile["answer_read_user"].substitute(
                    page_no=idx,
                    page_count=len(answer_images),
                    panel_no=panel_no,
                    panel_count=len(panels),
                    prev_hint=prev_hint,
                ),
                scene="exam_answer_read",
                images=[("image/png", panel)],
            )
            for raw in payload.get("answers") or []:
                if not isinstance(raw, dict):
                    continue
                number = _answer_number(str(raw.get("number") or ""))
                if number:
                    _merge_answer(entries, number, raw)
                    last_number = number
            panels_done += 1
            if job is not None:
                job.progress = 0.85 + 0.13 * panels_done / total_panels
                job.detail_json = json.dumps(
                    {
                        "phase": "grading",
                        "stage": "read",
                        "panels": panels_done,
                        "grading": summary,
                    },
                    ensure_ascii=False,
                )
                session.add(job)
                session.commit()

    # 第二步：抄录结果与标准答案做纯文本比对
    if entries:
        say(f"抄录完成 {len(entries)} 题，开始与标准答案比对")
        verdicts = _compare_with_reference(
            vlm,
            profile["answer_compare_system"],
            profile["answer_compare_user"],
            entries,
            reference,
            by_number,
        )
        for number, verdict in verdicts.items():
            entries.setdefault(number, {}).update(verdict)
        if job is not None:
            job.progress = 0.98
            job.detail_json = json.dumps(
                {"phase": "grading", "stage": "compare", "grading": summary},
                ensure_ascii=False,
            )
            session.add(job)
            session.commit()

    if problem_ids:
        session.query(Mark).filter(Mark.problem_id.in_(problem_ids)).delete(
            synchronize_session=False
        )
        session.query(Solution).filter(
            Solution.problem_id.in_(problem_ids), Solution.kind == "student"
        ).delete(synchronize_session=False)
        session.commit()

    for number, raw in entries.items():
        problem = by_number.get(number)
        if problem is None:
            summary["unmatched_numbers"].append(number)
            continue
        verdict = str(raw.get("verdict") or "unknown").strip().lower()
        if verdict not in ("right", "wrong", "partial", "unknown"):
            verdict = "unknown"
        student_latex = str(
            raw.get("student_answer_latex") or raw.get("student_answer_text") or ""
        ).strip()
        try:
            confidence = float(raw.get("confidence") or 0.6)
        except (TypeError, ValueError):
            confidence = 0.6
        solution = Solution(
            problem_id=problem.id,
            kind="student",
            latex=student_latex,
            ink_role="answer",
            confidence=confidence,
        )
        session.add(solution)
        session.flush()
        try:
            score = float(raw["score"]) if raw.get("score") is not None else None
        except (TypeError, ValueError):
            score = None
        session.add(
            Mark(
                problem_id=problem.id,
                solution_id=solution.id,
                verdict=verdict,
                raw_symbol="",
                score=score,
            )
        )
        if verdict in ("right", "wrong", "partial"):
            problem.status = "confirmed"
        summary["matched"] += 1
        summary[verdict] = summary.get(verdict, 0) + 1

    session.commit()
    say(
        f"判分完成：匹配 {summary['matched']} 题，"
        f"对 {summary['right']} / 错 {summary['wrong']} / 部分对 {summary['partial']}"
    )
    return summary
