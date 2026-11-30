"""提示词查看（只读）：管理员在侧栏查看各学科、各场景实际使用的提示词。"""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from ..exam.prompts import PROMPT_VERSION, SUBJECT_PROFILES, get_profile
from .auth import require_admin

router = APIRouter(prefix="/prompts", tags=["prompts"])

# 使用场景说明：key 对应 profile 里的 {key}_system / {key}_user
SCENARIOS: list[dict[str, str]] = [
    {
        "key": "extract",
        "name": "整卷题目提取",
        "scene": "管理员上传试卷后，逐页从扫描图中提取全部印刷题目，自动忽略手写痕迹",
    },
    {
        "key": "analysis",
        "name": "题目 AI 深度分析",
        "scene": "整卷入库后逐题生成 AI 详细解答：答案、解题步骤、思路、知识点、易错点与难度",
    },
    {
        "key": "file_classify",
        "name": "文件角色识别",
        "scene": "一次上传多个文件时，判断每份扫描件是试卷还是答题卡",
    },
    {
        "key": "answer_read",
        "name": "答题卡作答抄录",
        "scene": "从答题卡扫描图中抄录学生手写作答，供后续判分使用",
    },
    {
        "key": "answer_compare",
        "name": "作答判分",
        "scene": "将学生作答与标准答案比对，判定对、错、部分正确或无法判断",
    },
    {
        "key": "page",
        "name": "分页题目结构化抽取（旧版）",
        "scene": "旧版导入流程：按页抽取题目文字与版面信息",
    },
    {
        "key": "solution",
        "name": "标准答案生成（旧版）",
        "scene": "旧版导入流程：为每道题生成标准答案与完整解法",
    },
]

# 模板变量：$name / ${name}；前面是 $ 的属于 LaTeX 公式（$$...$$），跳过
_VARIABLE_RE = re.compile(r"(?<!\$)\$(?:\{([a-zA-Z_][a-zA-Z0-9_]*)\}|([a-zA-Z_][a-zA-Z0-9_]*))")


def _variables(template: str) -> list[str]:
    names: list[str] = []
    for match in _VARIABLE_RE.finditer(template):
        name = match.group(1) or match.group(2)
        if name not in names:
            names.append(name)
    return names


def _scenarios_of(profile: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for meta in SCENARIOS:
        system_key = f"{meta['key']}_system"
        user_key = f"{meta['key']}_user"
        if system_key not in profile or user_key not in profile:
            continue
        user_template = profile[user_key].template
        items.append(
            {
                **meta,
                "system": profile[system_key],
                "user": user_template,
                "variables": _variables(user_template),
            }
        )
    return items


@router.get("/subjects")
def list_prompt_subjects(_admin=Depends(require_admin)) -> list[dict[str, Any]]:
    """可选学科列表（用于下拉菜单）。"""
    return [
        {
            "subject": key,
            "label": value["label"],
            "scenario_count": len(_scenarios_of(value)),
        }
        for key, value in SUBJECT_PROFILES.items()
    ]


@router.get("")
def get_prompts(
    subject: str = Query("math", description="学科 key，默认 math"),
    _admin=Depends(require_admin),
) -> dict[str, Any]:
    """返回指定学科下所有场景的提示词原文（只读）。"""
    try:
        profile = get_profile(subject)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {
        "subject": subject,
        "label": profile["label"],
        "version": PROMPT_VERSION,
        "scenarios": _scenarios_of(profile),
    }
