"""跨学科共享的提示词片段。

只放真正与学科无关的内容：JSON 输出约束、忽略手写、文件角色识别。
学科特有的提取/分析/判分规则请放到各学科的独立模块。
"""

from __future__ import annotations

from string import Template

JSON_ONLY_RULE = "你只输出一个 JSON 对象，不要 Markdown 代码围栏，不要解释。"

IGNORE_HANDWRITING_RULE = (
    "只识别印刷内容，完全忽略所有手写痕迹（学生作答、草稿、批改符号、划线、涂改）。"
)

# 用户可以把试卷和答题卡混在一起上传，先由模型判断每个文件是什么。
FILE_CLASSIFY_SYSTEM = """你是一名试卷归档助手，负责判断一份扫描件是试卷还是答题卡。
你不做题、不评价对错。你只输出一个 JSON 对象，不要 Markdown 代码围栏，不要解释。"""

FILE_CLASSIFY_USER = Template(
    """这是用户上传的一份文件「$file_name」的首页扫描图。请先观察，再判断类型。

先回答观察项：
- bubble_grid：是否有答题卡特征——考号/准考证号填涂格、选择题涂卡表（[A][B][C][D] 方格）、条形码区、得分栏、注意事项框、页脚“第X页 共X页”。
- printed_questions：是否有成段、完整的印刷题干与选项（完整题目文字，而不是只有“17.（12分）”这样的题号）。
- answer_areas：版面是否以留白的作答区（横线、空格、方框、解答区）为主体。
- handwriting：是否有学生手写的答案、解题过程或涂卡痕迹（老师红笔批改不算学生作答，但要记录）。

判断规则（严格按顺序）：
1. bubble_grid 为 true → answer（答题卡常有考号格、涂卡表、得分栏）；
2. 有完整成段的印刷题干与选项，且不是以作答区为主体 → paper；
3. 版面对应“题号 + 大块留白作答区”，题干缺失或只是简短提示 → answer；
4. 仍不确定时：有手写作答 → answer，否则 paper。

注意：考生直接在试卷上作答的卷子仍然是 paper（题目完整、选项齐全）；答题卡即使印了题号或简短题干，主体仍是作答区。

输出严格 JSON：
{"bubble_grid": false, "printed_questions": true, "answer_areas": false, "handwriting": true, "kind": "paper", "confidence": 0.9, "reason": "一句话说明依据"}"""
)
