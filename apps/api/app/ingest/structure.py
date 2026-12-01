"""Helpers for serializing structured extraction results into one stored problem."""

from __future__ import annotations

from typing import Any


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
