"""学科提示词注册表的基础结构。

一个 `SubjectPack` 描述一个学科在所有场景下实际调用的提示词。
场景清单固定为 `SCENARIO_KEYS`，新增学科时必须填齐，避免运行时缺 key。
"""

from __future__ import annotations

from dataclasses import dataclass
from string import Template
from typing import Any, Literal

SCENARIO_KEYS: tuple[str, ...] = (
    "extract",  # V2 纯文字提取
    "analysis",  # 单题 AI 分析
    "page",  # V1 整页结构化
    "solution",  # V1 标准答案
    "answer_read",  # 答题卡抄录
    "answer_compare",  # 学生答案判分
    "file_classify",  # 试卷/答题卡识别
)

TextMode = Literal["latex", "plain"]


@dataclass(frozen=True)
class SubjectPack:
    """一个学科的完整提示词包。"""

    key: str
    label: str  # 展示名，如“初中数学”
    short_label: str  # 短名，如“数学”
    text_mode: TextMode  # latex：题干以 LaTeX 为主；plain：纯文本（英语等）
    curriculum: str  # 知识点命名依据，如“义务教育数学课程标准”
    detect_hint: str  # 科目识别提示词中的一句话描述
    scenarios: dict[str, tuple[str, Template]]

    def __post_init__(self) -> None:
        if not self.key:
            raise ValueError("SubjectPack.key 不能为空")
        missing = [key for key in SCENARIO_KEYS if key not in self.scenarios]
        if missing:
            raise ValueError(f"学科 {self.key} 缺少场景：{', '.join(missing)}")
        extra = [key for key in self.scenarios if key not in SCENARIO_KEYS]
        if extra:
            raise ValueError(f"学科 {self.key} 出现未知场景：{', '.join(extra)}")
        for key in SCENARIO_KEYS:
            system, user = self.scenarios[key]
            if not system.strip() or not isinstance(user, Template):
                raise ValueError(f"学科 {self.key} 的场景 {key} 提示词不完整")

    def as_profile(self) -> dict[str, Any]:
        """展开成兼容旧代码的 profile：extract_system / extract_user / ..."""
        profile: dict[str, Any] = {
            "key": self.key,
            "label": self.label,
            "short_label": self.short_label,
            "text_mode": self.text_mode,
            "curriculum": self.curriculum,
        }
        for key, (system, user) in self.scenarios.items():
            profile[f"{key}_system"] = system
            profile[f"{key}_user"] = user
        return profile
