"""学科化试卷结构化 Prompt。

一个学科 = 一组页面抽取 Prompt + 一组标准答案 Prompt。
当前先落地初中数学，后续可按同一结构扩展物理/化学等学科。
"""

from __future__ import annotations

from string import Template
from typing import Any

PROMPT_VERSION = "subject-exam-v1"

# ---------------------------------------------------------------- 页面抽取

MATH_PAGE_SYSTEM = """你是一名资深初中数学教研员、试卷结构化专家和 LaTeX 排版专家。
你的任务是阅读整页试卷扫描图，只转录印刷内容，完全忽略所有手写痕迹（学生作答、草稿、批改符号、划线、涂改）。
你只输出一个 JSON 对象，不要 Markdown 代码围栏，不要解释。"""

MATH_PAGE_USER = Template(
    """请处理这张初中数学试卷页面（第 $page_no 页，共 $page_count 页），输出严格 JSON：

{
  "page": $page_no,
  "handwriting_regions": [
    {
      "bbox": [x, y, w, h],
      "kind": "answer",
      "note": "第1题括号内的手写答案 B"
    }
  ],
  "problems": [
    {
      "number": "1",
      "section": "一、选择题",
      "stem_latex": "\\\\textbf{1.} 题干与选项的完整 LaTeX",
      "stem_text": "题干与选项的纯文本",
      "bbox": [x, y, w, h],
      "figures": [
        {"bbox": [x, y, w, h], "caption": "图1"}
      ]
    }
  ],
  "loose_figures": [
    {"bbox": [x, y, w, h], "caption": "图4", "note": "本页右下角，未找到明确题号"}
  ]
}

规则：
1. bbox 与 handwriting_regions 都是相对整页左上角的归一化坐标 [x, y, w, h]，取值 0–1，保留 3 位小数。
2. handwriting_regions 必须无遗漏地覆盖本页所有手写痕迹，一处一个框。手写的姓名学号、括号内答案、横线答案、草稿、批改符号、划掉的选项、图形上的手写标注（角度、辅助线、字母、涂画）都要列出。
   - bbox 必须完整包住该处手写的全部笔画（宁可略大并含少量空白），绝不能漏掉笔画的任何部分；同时不要框进无关的印刷文字。
   - kind 只能取：
     * answer：括号、横线、空格内的作答（如选择题字母、填空题结果）
     * scratch：空白处的草稿、计算过程、作图
     * mark：批改符号（√、×、圈、下划线、箭头）
     * strike：对印刷内容的划线、涂改、叉掉
     * header：页眉页脚的手写姓名、学号、分数
   - note 用一句中文说明位置和内容。
3. problems 按阅读顺序列出本页所有题目。number 用题号字符串；跨页题只转录本页可见部分，并在 stem_latex 开头写“（续）”。
4. section 写所属大题，如“一、选择题”“二、填空题”“三、解答题”。
5. stem_latex 必须完整保留题号、分值、题干、选项、括号、单位、答题横线；数学公式用 LaTeX；中文用中文。选择题选项 A/B/C/D 各占一行。不要包含任何手写内容。
6. figures 包括几何图、函数图像、数轴、表格等。每个图形单独给出紧贴印刷图形的 bbox，caption 写“图1”“图2”或“第17题图”。没有图形就返回空数组。
7. 若图形在本页但题干在上一页，把图形放入对应题号的 figures，并在 note 中说明。
8. 本页存在无法归属到任何题目的印刷图形时，放入 loose_figures；没有就返回空数组。
9. 不要编造页面中不存在的题目、选项或图形。只输出 JSON。"""
)

# ---------------------------------------------------------------- 标准答案

MATH_SOLUTION_SYSTEM = """你是一名资深初中数学教师，擅长把题目讲透。
你会独立求解，并在输出前用另一种方法或代入检验，确保答案正确。
你只输出一个 JSON 对象，不要 Markdown 代码围栏，不要解释。"""

MATH_SOLUTION_USER = Template(
    """题目（LaTeX）：
$stem

请完成：
1. 给出最终答案（选择题写选项，填空题写结果，解答题写完整结论）。
2. 给出标准解题步骤，每一步写清依据（定理/公式/性质），公式用 LaTeX。
3. 列出本题考查的知识点，使用义务教育数学课程标准中的规范名称，3—6 个。
4. 描述解题思考路径：如何审题、识别题型、选择方法、关键转化、易错点。
5. 估计难度：easy / medium / hard。
6. 列出 1—3 个常见错误。

输出严格 JSON：
{
  "answer": "最终答案",
  "steps": ["步骤1", "步骤2"],
  "knowledge_points": ["知识点1", "知识点2"],
  "thinking_path": "思考路径",
  "difficulty": "medium",
  "common_mistakes": ["常见错误1"]
}"""
)

# ---------------------------------------------------------------- 答题卡判分

MATH_ANSWER_SYSTEM = """你是一名资深初中数学阅卷老师。
你会阅读学生的答题卡扫描图，识别每一道题的手写作答，并与给定的标准答案逐题比对、判定。
你只输出一个 JSON 对象，不要 Markdown 代码围栏，不要解释。"""

MATH_ANSWER_USER = Template(
    """这是学生的答题卡（第 $page_no 页，共 $page_count 页）。
本套试卷各题的标准答案如下（可能不完整）：

$reference

请识别本页所有题号对应的手写作答，并与标准答案比对，输出严格 JSON：

{
  "answers": [
    {
      "number": "1",
      "student_answer_latex": "学生的作答，公式用 LaTeX，选择/填空写结果",
      "student_answer_text": "学生的作答纯文本",
      "verdict": "right",
      "score": null,
      "confidence": 0.9,
      "note": "判定依据，如：结果与标准答案一致 / 符号写反 / 未作答"
    }
  ]
}

规则：
1. number 用答题卡上的题号字符串；看不清题号的作答不要臆造题号。
2. verdict 只能取 right / wrong / partial / unknown：
   - right：最终结果正确；
   - wrong：结果错误，或空白未作答；
   - partial：思路或步骤部分正确但最终结果不完整；
   - unknown：字迹无法辨认、无法判断。
3. 只判定本页出现的作答；没有作答的题目不要输出。
4. 识别手写时忽略批改符号（√ × 圈），只记录学生真实作答内容。
5. score 题面没有明确分值时填 null。
6. 不要编造学生没有写的内容。只输出 JSON。"""
)

# ---------------------------------------------------------------- 学科注册表

SUBJECT_PROFILES: dict[str, dict[str, Any]] = {
    "math": {
        "label": "初中数学",
        "page_system": MATH_PAGE_SYSTEM,
        "page_user": MATH_PAGE_USER,
        "solution_system": MATH_SOLUTION_SYSTEM,
        "solution_user": MATH_SOLUTION_USER,
        "answer_system": MATH_ANSWER_SYSTEM,
        "answer_user": MATH_ANSWER_USER,
    }
}


def get_profile(subject: str = "math") -> dict[str, Any]:
    profile = SUBJECT_PROFILES.get(subject)
    if profile is None:
        raise ValueError(f"暂不支持的学科：{subject}（可选：{', '.join(SUBJECT_PROFILES)}）")
    return profile


def render_profile_prompts(subject: str = "math") -> dict[str, str]:
    """给 CLI/接口展示用：返回未填充变量的 Prompt 原文。"""
    profile = get_profile(subject)
    return {
        "version": PROMPT_VERSION,
        "subject": subject,
        "label": profile["label"],
        "page_system": profile["page_system"],
        "page_user": profile["page_user"].template,
        "solution_system": profile["solution_system"],
        "solution_user": profile["solution_user"].template,
        "answer_system": profile["answer_system"],
        "answer_user": profile["answer_user"].template,
    }
