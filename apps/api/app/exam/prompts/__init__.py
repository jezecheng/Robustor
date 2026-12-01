"""学科化试卷结构化 Prompt 注册表。

一个学科 = 一个 `SubjectPack`，包含 7 个场景的 (system, user) 提示词。
新增学科：
1. 复制 `_template.py` 为 `<subject>.py` 并填齐场景；
2. 在本文件 `_PACKS` 中注册；
3. 在前端 `apps/web/src/constants/subjects.ts` 补一行标签。
科目识别、提示词接口、上传流程会自动感知新学科。
"""

from __future__ import annotations

from typing import Any

from .base import SCENARIO_KEYS, SubjectPack, TextMode
from .english import PACK as ENGLISH_PACK
from .math import PACK as MATH_PACK
from .physics import PACK as PHYSICS_PACK

PROMPT_VERSION = "subject-exam-v8"

__all__ = [
    "PROMPT_VERSION",
    "SCENARIO_KEYS",
    "SUBJECT_CATALOG",
    "SUBJECT_PROFILES",
    "SubjectPack",
    "TextMode",
    "detect_subject_system",
    "detect_subject_user",
    "get_profile",
    "render_profile_prompts",
    "supported_subjects_text",
    "unsupported_subject_message",
]

_PACKS: tuple[SubjectPack, ...] = (MATH_PACK, PHYSICS_PACK, ENGLISH_PACK)

_keys = [pack.key for pack in _PACKS]
if len(_keys) != len(set(_keys)):
    raise ValueError(f"学科 key 重复：{_keys}")

SUBJECT_PROFILES: dict[str, dict[str, Any]] = {pack.key: pack.as_profile() for pack in _PACKS}

SUBJECT_CATALOG: list[dict[str, Any]] = [
    {
        "key": pack.key,
        "label": pack.label,
        "short_label": pack.short_label,
        "text_mode": pack.text_mode,
        "curriculum": pack.curriculum,
    }
    for pack in _PACKS
]


def supported_subjects_text() -> str:
    """给错误提示/日志用：初中数学（math）、初中物理（physics）、初中英语（english）。"""
    return "、".join(f"{pack.label}（{pack.key}）" for pack in _PACKS)


def unsupported_subject_message(subject: str) -> str:
    label = subject or "未知"
    return f"暂不支持该科目：{label}。当前支持：{supported_subjects_text()}"


def get_profile(subject: str = "math") -> dict[str, Any]:
    profile = SUBJECT_PROFILES.get(subject)
    if profile is None:
        raise ValueError(unsupported_subject_message(subject))
    return profile


def render_profile_prompts(subject: str = "math") -> dict[str, str]:
    """给 CLI/接口展示用：返回未填充变量的 Prompt 原文。"""
    profile = get_profile(subject)
    rendered = {
        "version": PROMPT_VERSION,
        "subject": subject,
        "label": profile["label"],
        "text_mode": profile["text_mode"],
        "curriculum": profile["curriculum"],
    }
    for key in SCENARIO_KEYS:
        rendered[f"{key}_system"] = profile[f"{key}_system"]
        rendered[f"{key}_user"] = profile[f"{key}_user"].template
    return rendered


def detect_subject_system() -> str:
    return "你是试卷科目识别助手。只输出 JSON，不要 Markdown 代码围栏，不要解释。"


def detect_subject_user() -> str:
    candidates = "\n".join(
        f"- {pack.key}（{pack.short_label}）：{pack.detect_hint}" for pack in _PACKS
    )
    return (
        "请根据这份试卷首页的内容判断科目。\n"
        '返回 JSON 对象：{"subject": "math"}\n'
        "subject 只能取以下值之一：\n"
        f"{candidates}\n"
        '无法判断时输出 {"subject": ""}。只返回 JSON。'
    )
