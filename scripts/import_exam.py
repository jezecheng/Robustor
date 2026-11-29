#!/usr/bin/env python3
"""导入一份 PDF 试卷，或检查已入库的题目。

用法：
  .venv/bin/python scripts/import_exam.py --pdf /path/to/exam.pdf
  .venv/bin/python scripts/import_exam.py --pdf /path/to/exam.pdf --print-prompts
  .venv/bin/python scripts/import_exam.py --verify <document_id>
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps/api"))

from app.db import SessionLocal, init_db  # noqa: E402
from app.exam.importer import ImportOptions, backfill_solutions, import_exam_pdf  # noqa: E402
from app.exam.prompts import render_profile_prompts  # noqa: E402
from app.models import Document, Problem, ProblemImage, ProblemTag, Solution, Tag  # noqa: E402


def print_prompts(subject: str) -> None:
    prompts = render_profile_prompts(subject)
    print(f"Prompt 版本：{prompts['version']}  学科：{prompts['label']}（{subject}）\n")
    for key, title in (
        ("page_system", "页面抽取 · System"),
        ("page_user", "页面抽取 · User"),
        ("solution_system", "标准答案 · System"),
        ("solution_user", "标准答案 · User"),
    ):
        print("=" * 78)
        print(title)
        print("=" * 78)
        print(prompts[key])
        print()


def verify(document_id: str) -> None:
    session = SessionLocal()
    try:
        document = session.get(Document, document_id)
        if document is None:
            raise SystemExit(f"找不到文档：{document_id}")
        problems = (
            session.query(Problem)
            .filter(Problem.document_id == document_id)
            .order_by(Problem.created_at.asc())
            .all()
        )
        print(f"文档：{document.source_name}")
        print(f"ID：{document.id}")
        print(f"学科：{document.subject}  页数：{document.page_count}  题目：{len(problems)}")
        print("=" * 78)
        for index, problem in enumerate(problems, start=1):
            images = (
                session.query(ProblemImage)
                .filter(ProblemImage.problem_id == problem.id)
                .all()
            )
            solutions = (
                session.query(Solution)
                .filter(Solution.problem_id == problem.id)
                .all()
            )
            reference = next((s for s in solutions if s.kind == "reference"), None)
            analysis = next((s for s in solutions if s.kind == "ai"), None)
            tags = (
                session.query(Tag)
                .join(ProblemTag, ProblemTag.tag_id == Tag.id)
                .filter(ProblemTag.problem_id == problem.id)
                .all()
            )
            print(f"\n[{index}] {problem.stem_latex}")
            print(f"    状态：{problem.status}")
            if images:
                print("    图形附件：")
                for image in images:
                    print(f"      - {image.caption}: {image.image_path}")
            if reference:
                print(f"    标准答案：{reference.latex}")
            if analysis:
                try:
                    data = json.loads(analysis.latex)
                except json.JSONDecodeError:
                    data = {}
                for step_index, step in enumerate(data.get("steps") or [], start=1):
                    print(f"    步骤{step_index}：{step}")
                if data.get("knowledge_points"):
                    print(f"    知识点：{'、'.join(data['knowledge_points'])}")
                if data.get("thinking_path"):
                    print(f"    思考路径：{data['thinking_path']}")
                if data.get("difficulty"):
                    print(f"    难度：{data['difficulty']}")
                if data.get("common_mistakes"):
                    print(f"    常见错误：{'；'.join(data['common_mistakes'])}")
            if tags:
                print(f"    题库标签：{'、'.join(tag.name for tag in tags)}")
    finally:
        session.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="PDF 试卷结构化导入")
    parser.add_argument("--pdf", help="试卷 PDF 路径")
    parser.add_argument("--subject", default="math", help="学科，默认 math")
    parser.add_argument("--status", default="draft", choices=["draft", "confirmed"], help="入库状态")
    parser.add_argument("--limit-pages", type=int, default=None, help="只处理前 N 页")
    parser.add_argument("--limit-solutions", type=int, default=None, help="只生成前 N 题答案")
    parser.add_argument("--skip-solutions", action="store_true", help="只做抽取，不生成标准答案")
    parser.add_argument("--print-prompts", action="store_true", help="打印当前学科使用的全部 Prompt")
    parser.add_argument("--verify", metavar="DOCUMENT_ID", help="检查已入库文档")
    parser.add_argument(
        "--solutions", metavar="DOCUMENT_ID", help="为已入库文档补齐缺失的标准答案"
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出导入摘要")
    args = parser.parse_args()

    if args.print_prompts:
        print_prompts(args.subject)
        if not args.pdf:
            return

    if args.verify:
        verify(args.verify)
        return

    if args.solutions:
        init_db()
        session = SessionLocal()
        try:
            summary = backfill_solutions(
                session,
                args.solutions,
                progress=lambda message: print(f"  · {message}", flush=True),
            )
        finally:
            session.close()
        print("\n补齐完成")
        print(f"  文档 ID：{summary.document_id}  题目：{summary.problem_count}")
        print(f"  新增标准答案：{summary.answers}  命中标签：{summary.tags_matched}")
        if summary.errors:
            print(f"  错误：{len(summary.errors)} 个")
            for message in summary.errors:
                print(f"    - {message}")
        print(f"\n检查：.venv/bin/python scripts/import_exam.py --verify {summary.document_id}")
        return

    if not args.pdf:
        parser.error("需要 --pdf 或 --verify")

    init_db()
    session = SessionLocal()
    try:
        summary = import_exam_pdf(
            session,
            args.pdf,
            options=ImportOptions(
                subject=args.subject,
                status=args.status,
                page_limit=args.limit_pages,
                solution_limit=args.limit_solutions,
                skip_solutions=args.skip_solutions,
            ),
            progress=lambda message: print(f"  · {message}", flush=True),
        )
    finally:
        session.close()

    if args.json:
        print(json.dumps(summary.as_dict(), ensure_ascii=False, indent=2))
    else:
        print("\n导入完成")
        print(f"  文档 ID：{summary.document_id}")
        print(f"  页数：{summary.page_count}  题目：{summary.problem_count}  图形：{summary.figure_count}")
        print(f"  标准答案：{summary.answers}  命中标签：{summary.tags_matched}  未命中知识点：{summary.tags_pending}")
        if summary.loose_figures:
            print(f"  未归属图形：{len(summary.loose_figures)} 个")
            for item in summary.loose_figures:
                print(f"    - 第{item['page']}页 {item['caption']}: {item['image_path']}")
        if summary.errors:
            print(f"  错误：{len(summary.errors)} 个")
            for message in summary.errors:
                print(f"    - {message}")
        print(f"\n检查：.venv/bin/python scripts/import_exam.py --verify {summary.document_id}")


if __name__ == "__main__":
    main()
