"""Helpers for serializing structured extraction results into one stored problem."""

from __future__ import annotations

from typing import Any
from copy import deepcopy
from uuid import NAMESPACE_URL, uuid5


def flatten_problem(data: dict[str, Any]) -> str:
    """Flatten an English parent question and its children into a single stem.

    The database intentionally stores a shared passage and its subquestions as one
    problem. Structured fields are retained through preview, then serialized here
    on confirmation so existing analysis and library flows can consume the record.
    """
    stem = str(data.get("stem") or "").strip()
    title = str(data.get("title") or "").strip()
    letter = str(data.get("letter") or "").strip()
    parts: list[str] = []

    if letter:
        parts.append(f"({letter})")
    if title:
        parts.append(title)
    if stem:
        parts.append(stem)

    for question in data.get("sub_questions") or []:
        if not isinstance(question, dict):
            continue
        number = str(question.get("number") or "").strip()
        question_stem = str(question.get("stem") or "").strip()
        heading = (
            f"{number}. {question_stem}"
            if number and question_stem
            else f"{number}." if number else question_stem
        )
        lines = [heading] if heading else []
        options = question.get("options") or []
        lines.extend(str(option).strip() for option in options if str(option).strip())
        if lines:
            parts.append("\n".join(lines))

    return "\n\n".join(part for part in parts if part)


def extraction_identity(document_id: str, source_job_id: str, page: int, slot: int) -> tuple[str, str]:
    """Identity is allocated from the persisted source slot, never edited labels."""
    source_key = f"extract:{source_job_id}:page:{page}:slot:{slot}"
    return source_key, uuid5(NAMESPACE_URL, f"robustor:{document_id}:{source_key}").hex


def extracted_content(data: dict[str, Any], source_key: str, page: int) -> dict[str, Any]:
    """Adapt the unchanged extraction Prompt output to M0 canonical content."""
    children = data.get("parts") or data.get("sub_questions") or []
    if not children and data.get("subject") in {"math", "physics"}:
        from .continuation import printed_parts

        children = printed_parts(str(data.get("stem") or ""))

    def adapt(items, prefix=""):
        parts = []
        for index, child in enumerate(items, start=1):
            if not isinstance(child, dict):
                continue
            path = f"{prefix}:{index}" if prefix else str(index)
            part = deepcopy(child)
            part["part_id"] = uuid5(NAMESPACE_URL, f"robustor:{source_key}:part:{path}").hex
            part["number"] = str(child.get("number") or "")
            part["stem"] = str(child.get("stem") or "")
            part["options"] = [str(option) for option in child.get("options") or []]
            nested = child.get("parts") or child.get("sub_questions") or []
            if nested:
                part["parts"] = adapt(nested, path)
            part.pop("sub_questions", None)
            parts.append(part)
        return parts

    parts = adapt(children)
    stem = str(data.get("stem") or "")
    embedded = bool(parts and data.get("subject") != "english" and all(part["stem"] in stem for part in parts))
    extra = {key: deepcopy(value) for key, value in data.items() if key not in {
        "problem_id", "source_key", "parts", "sub_questions", "raw", "subject", "number", "section"}}
    return {**extra,
        "schema_version": 1,
        "stem": str(data.get("stem") or ""),
        "options": [str(option) for option in data.get("options") or []],
        "title": data.get("title"),
        "letter": data.get("letter"),
        "text_mode": "plain" if data.get("subject") == "english" else "latex",
        "parts": parts,
        "parts_embedded_in_stem": embedded,
        "page_start": page,
        "page_end": int(data.get("page_end") or page),
        "figure_desc": data.get("figure_desc"),
    }


def content_stem(content: dict[str, Any]) -> str:
    from ..workflow.content import flatten_content

    return flatten_content(content)
