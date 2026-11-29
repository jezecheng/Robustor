"""把一份 PDF 试卷结构化入库：去手写 → 逐题 LaTeX → 图形附件 → AI 标准答案。"""

from __future__ import annotations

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


def render_pdf_pages(pdf_path: str | Path) -> list[bytes]:
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:  # pragma: no cover - 环境缺依赖时的提示
        raise RuntimeError("缺少 pypdfium2，请先执行：pip install pypdfium2") from exc

    pdf = pdfium.PdfDocument(str(pdf_path))
    pages: list[bytes] = []
    try:
        for i in range(len(pdf)):
            bitmap = pdf[i].render(scale=2.2)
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


def _ensure_tag(session: Session, name: str) -> tuple[Tag | None, bool]:
    """返回 (词表中的标签, 是否已审核)。未命中时不新建标签，知识点仍保留在 AI 解析 JSON 中。"""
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


def _solution_payload(data: dict[str, Any]) -> dict[str, Any]:
    steps = data.get("steps") or []
    if isinstance(steps, str):
        steps = [steps]
    points = data.get("knowledge_points") or []
    if isinstance(points, str):
        points = [points]
    mistakes = data.get("common_mistakes") or []
    if isinstance(mistakes, str):
        mistakes = [mistakes]
    return {
        "answer": str(data.get("answer") or "").strip(),
        "steps": [str(item).strip() for item in steps if str(item).strip()],
        "knowledge_points": [str(item).strip() for item in points if str(item).strip()],
        "thinking_path": str(data.get("thinking_path") or "").strip(),
        "difficulty": str(data.get("difficulty") or "medium").strip().lower(),
        "common_mistakes": [str(item).strip() for item in mistakes if str(item).strip()],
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
    for point in solution["knowledge_points"]:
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

    vlm = ExamVLM(session, document_id=document.id)
    solved: list[tuple[Problem, list[str]]] = []
    seen_numbers: set[str] = set()

    for page_index, png_bytes in enumerate(page_images, start=1):
        say(f"第 {page_index}/{len(page_images)} 页：版面分析与 LaTeX 抽取")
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
            payload = vlm.complete_json(
                profile["page_system"],
                profile["page_user"].substitute(page_no=page_index, page_count=len(page_images)),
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
        for raw in payload.get("problems") or []:
            if not isinstance(raw, dict):
                continue
            stem_latex = str(raw.get("stem_latex") or "").strip()
            if not stem_latex:
                continue
            number = str(raw.get("number") or "").strip()
            if number and number in seen_numbers:
                stem_latex = "（续）" + stem_latex
            elif number:
                seen_numbers.add(number)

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
            summary.problem_count += 1
            page_problems.append((problem, bbox))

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

    vlm = ExamVLM(session, document_id=document.id)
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

    reference_lines: list[str] = []
    for number, problem in sorted(
        by_number.items(), key=lambda item: int(item[0]) if item[0].isdigit() else 10**6
    ):
        answer = reference.get(problem.id)
        if answer:
            reference_lines.append(f"第{number}题：{answer}")
    reference_text = "\n".join(reference_lines) or "（暂无标准答案，请仅识别作答，verdict 填 unknown）"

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

    vlm = ExamVLM(session, document_id=document.id)
    entries: dict[str, dict[str, Any]] = {}

    for idx, data in enumerate(answer_images, start=1):
        rel, _width, _height = storage.save_answer_page(document.id, idx, data)
        summary["saved_pages"].append(rel)
        summary["page_count"] += 1
        say(f"答题卡第 {idx}/{len(answer_images)} 页：识别与判分")
        payload = vlm.complete_json(
            profile["answer_system"],
            profile["answer_user"].substitute(
                page_no=idx,
                page_count=len(answer_images),
                reference=reference_text,
            ),
            scene="exam_answer_grade",
            images=[image_bytes(storage.abs(rel))],
        )
        for raw in payload.get("answers") or []:
            if not isinstance(raw, dict):
                continue
            number = str(raw.get("number") or "").strip()
            if number:
                entries[number] = raw
        if job is not None:
            job.detail_json = json.dumps(
                {"phase": "grading", "grading": summary}, ensure_ascii=False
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

