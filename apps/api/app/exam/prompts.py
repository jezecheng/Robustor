"""学科化试卷结构化 Prompt。

一个学科 = 一组页面抽取 Prompt + 一组标准答案 Prompt。
当前先落地初中数学，后续可按同一结构扩展物理/化学等学科。
"""

from __future__ import annotations

from string import Template
from typing import Any

PROMPT_VERSION = "subject-exam-v3"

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
# 判分拆成两步：先只抄录学生作答（不给标准答案，避免模型照着答案反推卷面），
# 再拿抄录结果与标准答案做纯文本比对。

MATH_ANSWER_READ_SYSTEM = """你是一名初中数学阅卷助手，只负责抄录学生答题卡上的手写作答。
你不判断对错，也没有标准答案可参考；你看到的任何印刷内容都不是答案。
你只输出一个 JSON 对象，不要 Markdown 代码围栏，不要解释。"""

MATH_ANSWER_READ_USER = Template(
    """这是学生答题卡第 $page_no 张扫描图（共 $page_count 张）切出的第 $panel_no 个切片（共 $panel_count 个）。
切片沿题与题之间的空白处切开；某道题被切片截断时，只抄录本切片里看得见的部分，不要补全。
题号提示：$prev_hint

请只抄录本切片中学生手写的作答，输出严格 JSON：

{
  "answers": [
    {
      "number": "1",
      "student_answer_latex": "学生的最终作答，公式用 LaTeX",
      "student_answer_text": "学生的最终作答纯文本",
      "confidence": 0.9,
      "note": "抄录说明，如：第2问末尾；字迹潦草等"
    }
  ]
}

规则：
1. number 必须用整道题的题号（如 18），不要用小问号（如 (2)、2）冒充题号。
   如果本切片开头只看到（2）（3）这类小问，按上面的题号提示归属到该大题；
   完全没有线索时 number 留空字符串，不要猜测。
   切片从某题中间开始时，开头这段续写一律归到提示里的题号，
   不要因为它后面又出现了新的题号，就把这段续写算到新题上。
2. 只抄录学生真实写下的内容，不补全、不纠正、不美化。
3. 选择题写学生填涂或写出的选项字母；填空题写学生填在横线/括号里的结果；
   解答题写学生的最终结论（如 △ABC∽△DEC、CD=10），过程可不抄。
4. 空白未作答的题目不要输出。
5. 忽略批改符号（√ × 圈 分数），它们不是学生作答。
6. 抄不准的地方照实写，并在 note 中说明。只输出 JSON。"""
)

MATH_ANSWER_COMPARE_SYSTEM = """你是一名资深初中数学阅卷老师。
你会拿到每道题的学生作答文本与标准答案文本，逐题比对并判定对错。
你只输出一个 JSON 对象，不要 Markdown 代码围栏，不要解释。"""

MATH_ANSWER_COMPARE_USER = Template(
    """下面是各题（题面 + 学生作答 + 标准答案）：

$pairs

请逐题比对，输出严格 JSON：

{
  "answers": [
    {
      "number": "1",
      "verdict": "right",
      "score": null,
      "confidence": 0.9,
      "note": "判定依据，如：与标准答案一致 / 结果错误，标准答案为 16 / 缺少第2问"
    }
  ]
}

规则：
1. verdict 只能取 right / wrong / partial / unknown：
   - right：学生作答满足题面每一问的要求，最终结果与标准答案等价（写法不同但数学上等价也算对）；
   - wrong：结果错误、空白或答非所问；
   - partial：多问中部分正确，或关键结论正确但缺项；
   - unknown：标准答案缺失、学生作答无法辨认，或题面要求作图而学生只有文字描述（note 注明“需人工核对图形”）。
2. 以题面要求为准：参考答案可能不完整（例如“所有可能值”类问题只列了一个值），
   只要学生给出的值都正确、且覆盖题面要求，即使比参考答案多，也判 right。
3. 学生给出多个可能值且都正确时判 right；只看学生作答文本，不要猜测学生没写的内容；
   学生多写了一个错误的值才判 partial 或 wrong。
4. 证明题：学生写出正确结论（如“△ABC∽△DEC”）即视为正确，不因未抄过程扣分；
   结论错误或缺失才判 wrong / partial。
5. 作图题：学生用文字写出作法与结论、且与参考答案等价时判 right；只有无法判断图形是否正确时判 unknown。
6. score 题面没有明确分值时填 null。
7. 每道题都要给出判定。只输出 JSON。"""
)

# ---------------------------------------------------------------- 文件角色识别
# 用户可以把试卷和答题卡混在一起上传，先由模型判断每个文件是什么。

MATH_FILE_CLASSIFY_SYSTEM = """你是一名试卷归档助手，负责判断一份扫描件是试卷还是答题卡。
你不做题、不评价对错。你只输出一个 JSON 对象，不要 Markdown 代码围栏，不要解释。"""

MATH_FILE_CLASSIFY_USER = Template(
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

# ---------------------------------------------------------------- 学科注册表

SUBJECT_PROFILES: dict[str, dict[str, Any]] = {
    "math": {
        "label": "初中数学",
        "page_system": MATH_PAGE_SYSTEM,
        "page_user": MATH_PAGE_USER,
        "solution_system": MATH_SOLUTION_SYSTEM,
        "solution_user": MATH_SOLUTION_USER,
        "answer_read_system": MATH_ANSWER_READ_SYSTEM,
        "answer_read_user": MATH_ANSWER_READ_USER,
        "answer_compare_system": MATH_ANSWER_COMPARE_SYSTEM,
        "answer_compare_user": MATH_ANSWER_COMPARE_USER,
        "file_classify_system": MATH_FILE_CLASSIFY_SYSTEM,
        "file_classify_user": MATH_FILE_CLASSIFY_USER,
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
        "answer_read_system": profile["answer_read_system"],
        "answer_read_user": profile["answer_read_user"].template,
        "answer_compare_system": profile["answer_compare_system"],
        "answer_compare_user": profile["answer_compare_user"].template,
        "file_classify_system": profile["file_classify_system"],
        "file_classify_user": profile["file_classify_user"].template,
    }
