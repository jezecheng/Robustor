"""新学科接入模板（不参与注册）。

接入步骤：
1. 复制本文件为 `apps/api/app/exam/prompts/<subject>.py`；
2. 填齐 `SCENARIO_KEYS` 里的 7 个场景：
   extract / analysis / page / solution / answer_read / answer_compare / file_classify；
3. 在 `__init__.py` 的 `_PACKS` 中追加该学科的 PACK；
4. 在 `apps/web/src/constants/subjects.ts` 的 SUBJECT_LABELS / SUBJECT_OPTIONS 各补一行；
5. 在 `apps/api/tests/test_prompts.py` 里补一个模板渲染用例。

未注册前，该学科不会出现在科目识别、提示词页面和上传流程中。
"""

from __future__ import annotations

from string import Template

from .base import SubjectPack
from .shared import FILE_CLASSIFY_SYSTEM, FILE_CLASSIFY_USER

# 用下面的骨架替换成真实内容；未注册时保持 PACK = None。
#
# _EXTRACT_SYSTEM = """你是一名初中<学科>试卷结构化助手。..."""
# _EXTRACT_USER = Template("""请提取这张试卷页面（第 $page_no 页，共 $page_count 页）...""")
# _ANALYSIS_SYSTEM = """你是一名资深初中<学科>教师..."""
# _ANALYSIS_USER = Template("""题目：\n$stem\n...""")
# ... page / solution / answer_read / answer_compare ...
#
# PACK = SubjectPack(
#     key="<subject>",
#     label="初中<学科>",
#     short_label="<学科>",
#     text_mode="plain",  # 或 "latex"
#     curriculum="义务教育<学科>课程标准",
#     detect_hint="一句话描述该学科卷面的典型特征",
#     scenarios={
#         "extract": (_EXTRACT_SYSTEM, _EXTRACT_USER),
#         "analysis": (_ANALYSIS_SYSTEM, _ANALYSIS_USER),
#         "page": (_PAGE_SYSTEM, _PAGE_USER),
#         "solution": (_SOLUTION_SYSTEM, _SOLUTION_USER),
#         "answer_read": (_ANSWER_READ_SYSTEM, _ANSWER_READ_USER),
#         "answer_compare": (_ANSWER_COMPARE_SYSTEM, _ANSWER_COMPARE_USER),
#         "file_classify": (FILE_CLASSIFY_SYSTEM, FILE_CLASSIFY_USER),
#     },
# )

PACK: SubjectPack | None = None
