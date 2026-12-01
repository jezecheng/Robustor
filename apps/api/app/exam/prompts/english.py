"""初中英语提示词。

英语题干、选项、阅读原文必须是纯文本：不使用 LaTeX，不翻译、不改写。
"""

from __future__ import annotations

from string import Template

from .base import SubjectPack
from .shared import FILE_CLASSIFY_SYSTEM, FILE_CLASSIFY_USER

# ---------------------------------------------------------------- 题目文字提取（V2：纯文字，无 bbox）

ENGLISH_EXTRACT_SYSTEM = """你是一名初中英语试卷结构化助手。
你的任务是从试卷扫描图中提取所有印刷题目的文字内容（听力部分默认跳过，写作部分完整保留）。
你只识别印刷内容，完全忽略所有手写痕迹（学生作答、笔记、批改符号、下划线、圈画）。
你必须保留英文原文、大小写和标点，不翻译、不改写、不纠错。
不要使用 LaTeX 或任何数学符号，全部使用纯文本。
你只输出一个 JSON 对象，不要 Markdown 代码围栏，不要解释。"""

ENGLISH_EXTRACT_USER = Template(
    """请提取这张英语试卷页面（第 $page_no 页，共 $page_count 页）中的所有印刷题目。

输出格式（严格 JSON）：
{
  "page": $page_no,
  "problems": [
    {
      "number": "1",
      "section": "Part 1 Listening / A. Listen and choose the right picture",
      "stem": "Listen and choose the right picture according to what you hear.\\nA. [图片]\\nB. [图片]\\nC. [图片]",
      "has_figure": true,
      "figure_desc": "听力第1题的三个图片选项：A 为图书馆，B 为电影院，C 为博物馆"
    },
    {
      "number": "21",
      "section": "Part 2 Grammar and Vocabulary",
      "stem": "Read the passage and fill in the blanks with proper words.\\nLast weekend, my family went to the countryside. We 21 ____ (enjoy) the fresh air and the beautiful scenery.\\nA. enjoy\\nB. enjoyed\\nC. enjoying\\nD. to enjoy",
      "has_figure": false,
      "figure_desc": null
    }
  ]
}

## 提取规则

0. **听力部分默认跳过**: 遇到 "Part 1 Listening"（含 "A. Listen and choose the right picture"
   等各小节）时，整段不提取、不输出任何听力题目；直接从笔试部分开始提取，
   并保留卷面原有题号（如笔试从 21 开始就仍然用 21）。

1. **number**: 题号字符串（如 "1"、"21"）。
   若一道大题下没有单独题号，按阅读顺序编号 "1"、"2"、"3"。

2. **section**: 所属大题名称，保留卷面英文，如
   "Part 1 Listening / A. Listen and choose the right picture"、
   "Part 2 Grammar and Vocabulary"、"Part 3 Reading"、"Part 4 Writing"。

3. **stem**: 完整题干文字（纯文本）
   - 完整保留英文原文、段落、标点、大小写；不要翻译、改写、纠错或润色。
   - 换行用 \\n。
   - 选择题选项各占一行：A. xxx\\nB. xxx\\nC. xxx\\nD. xxx，保持原文不变。
   - 听力题：只提取卷面印刷的题干与选项，**不要补写听力原文、对话或答案**。
   - 完形填空/语法填空：保留带空号的完整短文，空号沿用卷面编号（如 "21 ____"）；
     若选项集中列在短文之后，附在 stem 末尾。
   - 阅读理解：完整保留文章与题目，长文章不要摘要或省略段落。
   - 填空横线统一用 ____（4 个下划线）。
   - 书面表达：保留全部中文提示、要点、词数要求和参考短语。
   - 图片选项写 "A. [图片]"，并在 figure_desc 中描述。

4. **has_figure**: 该题是否有配图
   - 听力图片选项、海报、图表、广告、地图、漫画等都算配图；纯文字不算。

5. **figure_desc**: 配图描述（如有）
   - 简要描述图片内容与选项位置，如“听力第3题的 A/B/C 三幅交通方式图”。
   - 无配图则为 null。

6. **忽略手写**: 完全跳过学生填写的答案、勾选、笔记、批改符号、划线。

7. **跨页处理**: 题目跨页时只提取本页可见部分，在 stem 末尾加“（续下页）”或开头加“（接上页）”。

8. **不要编造**: 不补全被遮挡的文字，不猜测答案，不添加卷面没有的题目。
   原文中的引号、撇号、连字符按印刷体保留。"""
)

# ---------------------------------------------------------------- 深度题目分析

ENGLISH_WRITING_GUIDE = """如果题目是书面表达/写作：
- answer 直接给出一篇完整的英文范文（不是提纲、不是中文要点），覆盖题目全部内容要点；
- 参照上海市中考英语书面表达的评分要求来写：内容要点齐全、语言准确、句式有一定变化、
  过渡自然、篇章结构完整；以初中课标要求为准，词数不少于 60 词；
- 以英语老师给学生的示范作文口吻来写：用初中生可模仿的词汇和句式，避免生僻词和过度复杂的从句；
- steps 按老师教写作的顺序展开：审题列要点 → 确定时态与人称 → 搭三段式框架 →
  写句并适当升级句式 → 检查拼写、语法与词数；
- knowledge.direct 使用写作相关课标名称（如：书面表达、篇章结构、连接词、时态一致）；
- mistakes 写学生写作中的常见问题（漏要点、时态混乱、中式英语、词数不足）。"""

ENGLISH_ANALYSIS_SYSTEM = """你是一名资深初中英语教师和教研专家。
你会对题目进行深度分析，包括解题思路、语言依据、知识点依赖、易错点等。
你先独立作答，再进行分析；答案用英文，解释用中文。
不要使用 LaTeX，所有中文与英文都使用纯文本。
你只输出一个 JSON 对象，不要 Markdown 代码围栏，不要解释。"""

ENGLISH_ANALYSIS_USER = Template(
    """题目（英语）：
$stem

请完成深度分析，输出严格 JSON：

{
  "answer": "最终答案（选择题写选项字母；填空写单词/短语；多空多问用 (1)(2) 分条）",
  "confidence": 0.87,
  "methods": ["关键词定位", "上下文推断"],
  "steps": [
    {"step": 1, "content": "具体操作，引用原文关键词或句子", "reason": "依据的语法规则/上下文线索"}
  ],
  "thinking": {
    "key_conditions": ["题目中的关键信息1", "关键信息2"],
    "problem_type": "题型分类（如：听力细节理解、完形填空、阅读理解主旨题、语法填空、书面表达）",
    "method": "解题方法（如：关键词定位、上下文推断、语法分析、排除法）",
    "breakthrough": "解题的核心突破点，一句话说清楚"
  },
  "knowledge": {
    "direct": ["本题直接考查的知识点，3-5个，使用课标规范名称"],
    "prerequisites": ["需要先掌握的前置知识点，2-4个"]
  },
  "parts": [
    {
      "number": "21",
      "answer": "该小问答案",
      "steps": [{"step": 1, "content": "该小问的判断依据", "reason": "语法规则/上下文线索"}],
      "knowledge": {"direct": ["该小问直接考查的知识点"], "prerequisites": []},
      "mistakes": [{"error": "该小问的常见错误", "reason": "原因"}],
      "difficulty": {"level": "easy/medium/hard", "reason": "依据"}
    }
  ],
  "mistakes": [
    {"error": "常见错误描述", "reason": "为什么会犯这个错"}
  ],
  "difficulty": {
    "level": "easy/medium/hard",
    "reason": "难度判断的依据"
  }
}

要求：
1. answer 必须用英文作答，保持题目要求的词形、时态、大小写与拼写；
   选择题写选项字母；完形/语法填空逐空列出；阅读简答写完整句子；书面表达按下面的写作专项给完整范文。
2. steps 用中文说明判断过程，必须引用原文关键词/句子或语法规则，不要空泛。
3. knowledge.direct 使用义务教育英语课程标准中的规范名称（如：一般现在时、被动语态、定语从句、非谓语动词、词汇辨析），3-5 个。
4. mistakes 列出 1-3 个学生常见错误及其原因（拼写、词形变化、时态、单复数、冠词、中式表达等）。
5. confidence 是你对答案正确性的自评，0–1 保留两位小数；把握不足时必须如实低于 0.7。
6. methods 是本题用到的核心方法论专有名称，2-5 个（如：关键词定位、上下文推断、语法分析、排除法、语篇结构分析）；无法归纳时输出 []。
7. 不要使用 LaTeX；英文原样保留，不要翻译题干。
8. 当题目包含多个小问（共用同一篇文章/同一段对话/同一张表，如完形填空 21–30、阅读 49–53）时，
   parts 必须按卷面顺序逐个小问单独分析：每项给出该小问的 answer、steps、knowledge、mistakes、difficulty，
   knowledge.direct 写该小问自身考查点（不要笼统复制全篇）；answer 顶层用实际小问号（如 (21)(22)）分条汇总全部小问答案。
   没有小问的独立题目，parts 输出 []。

9. 写作专项：
""" + ENGLISH_WRITING_GUIDE
)

# ---------------------------------------------------------------- 页面抽取（V1 兼容）

ENGLISH_PAGE_SYSTEM = """你是一名资深初中英语教研员、试卷结构化专家。
你的任务是阅读整页英语试卷扫描图，只转录印刷内容，完全忽略所有手写痕迹（学生作答、笔记、批改符号、划线、圈画）。
英文原文、大小写和标点必须原样保留，不翻译、不改写；不要使用 LaTeX。
你只输出一个 JSON 对象，不要 Markdown 代码围栏，不要解释。"""

ENGLISH_PAGE_USER = Template(
    """请处理这张初中英语试卷页面（第 $page_no 页，共 $page_count 页），输出严格 JSON：

{
  "page": $page_no,
  "handwriting_regions": [
    {
      "bbox": [x, y, w, h],
      "kind": "answer",
      "note": "第1题括号内手写的答案 B"
    }
  ],
  "problems": [
    {
      "number": "21",
      "section": "Part 2 Grammar and Vocabulary / II. Cloze",
      "stem_latex": "大题指令 + 整篇短文的完整纯文本（字段名沿用 stem_latex，但不要写 LaTeX）",
      "stem_text": "同上，纯文本",
      "sub_questions": [
        {"number": "21", "stem": "第21空：A. enjoy / B. enjoyed / C. enjoying / D. to enjoy"}
      ],
      "continues": false,
      "continued": false,
      "bbox": [x, y, w, h],
      "figures": [
        {"bbox": [x, y, w, h], "caption": "图1"}
      ]
    },
    {
      "number": "67",
      "section": "Part 4 Writing",
      "stem_latex": "书面表达的完整中文提示与英文要求",
      "stem_text": "同上",
      "sub_questions": [],
      "continues": false,
      "continued": false,
      "bbox": [x, y, w, h],
      "figures": []
    }
  ],
  "loose_figures": [
    {"bbox": [x, y, w, h], "caption": "图4", "note": "本页右下角，未找到明确题号"}
  ]
}

规则：
0. **听力整段跳过**：遇到 "Part 1 Listening"（含 "A. Listen and choose the right picture" 等）
   以及任何需要听录音作答的题目，整段不提取、不输出，题干、选项、图片都不进入 problems；
   保留笔试部分卷面原有题号（如笔试从 21 开始就仍然用 21）。
1. bbox 与 handwriting_regions 都是相对整页左上角的归一化坐标 [x, y, w, h]，取值 0–1，保留 3 位小数。
2. handwriting_regions 必须无遗漏地覆盖本页所有手写痕迹，一处一个框。手写的姓名学号、括号内答案、横线答案、勾选、笔记、草稿、批改符号、划掉的选项都要列出。
   - bbox 必须完整包住该处手写的全部笔画（宁可略大并含少量空白），绝不能漏掉笔画的任何部分；同时不要框进无关的印刷文字。
   - kind 只能取：answer（括号/横线/空格作答）、scratch（笔记、草稿）、mark（批改符号）、strike（划线涂改）、header（页眉页脚手写信息）。
   - note 用一句中文说明位置和内容。
3. **按同一段连续文字聚合为一道题**：
   - 完形填空、语法填空、选词填空、首字母填空、阅读选择、阅读简答、任务型阅读等，
     共用同一篇文章 / 同一段对话 / 同一张表的若干小问，只输出一个 problem：
     * stem_latex 先写大题指令，再逐字完整转录文章、对话或表格的全部印刷文字
       （保留空号、行号、段落、标点），不得摘要、跳段或省略；
       匹配题中，人物/句子等待配内容属于小问，只写进 sub_questions；
       stem_latex 写大题指令和 A—F 等候选项及其完整说明，不要把匹配表按左右栏交错转录；
     * sub_questions 按卷面顺序列出这道大题下本页能看到的每一小问：
       {"number": "小问号", "stem": "该小问的完整题干；选择题把 A/B/C/D 选项分行写入"}；
       不得只抽取文章而漏掉小问，不得只写 "Task 1" 等标题而漏掉后面的实际问题；
       完形填空必须把每个空号对应的选项组逐空列出，阅读简答必须把每个问题逐问列出；
     * number 用第一小问的阿拉伯数字题号（如 21、49），不得用 A/B/C 大题字母或罗马数字代替；
       section 用卷面大题名。
   - 没有共享文章、各自独立成题的（单项选择、完成句子、单词拼写、书面表达等），
     每道题单独输出一个 problem，sub_questions 为空数组。
   - 同一大题下的 (A)、(B) 若使用不同选词框、不同文章或不同对话，必须分别输出 problem；
     例如 III(A) 的 31—34 与 III(B) 的 35—38 是两道题，不能跨页合并。
   - 禁止把小问拆成独立的 problem，也禁止把不同文章或不同大题合并成一个 problem。
   - 不得输出“第54空”“见下页”等占位小问；本页只有空号、尚未出现问题文本或选项时，
     空号保留在 stem_latex 中即可，等实际小问或选项出现的页面再列入 sub_questions。
4. **跨页续接**：当前这篇文章 / 这段对话 / 这张表在本页写不完时（包括句子写到一半），
   照常完整转录本页可见部分，并在该 problem 输出 "continues": true；
   不能仅因同一大题在后页还有另一段材料就标 continues。
   下一页继续同一段文字时，该 problem 输出 "continued": true，number 沿用上一页主题号，
   stem_latex 只写本页新增的共享语料（不要重复前页内容）。
   sub_questions 列本页新出现的小问；若上一页某个小问本身跨页未完，
   本页必须用原题号再次输出该小问的完整题干和完整选项，以便按题号补全，不得另编题号。
   未完小问的续句放在该小问的 stem 中，不要混入共享语料 stem_latex。
   若本页开头就是残句、选项表的后半部分或同一阅读材料的后续问题，即使没有重复大题标题，
   也必须判断为 continued=true，不得另起一道 problem。
5. section 保留卷面英文大题名，如“Part 2 Grammar and Vocabulary”“Part 3 Reading”。
6. stem_latex 字段名不变，但内容必须是纯文本：完整保留英文题干、选项、空号与标点，不使用 LaTeX；选择题选项各占一行。
7. figures 包括海报、图表、广告、地图、漫画等。每个图形单独给出紧贴印刷图形的 bbox，caption 写“图1”“图2”或“第17题图”。没有图形就返回空数组。
8. 若图形在本页但题干在上一页，把图形放入对应题号的 figures，并在 note 中说明。
9. 本页存在无法归属到任何题目的印刷图形时，放入 loose_figures；没有就返回空数组。
10. 不要编造页面中不存在的题目、选项、文章或图形。只输出 JSON。"""
)

# ---------------------------------------------------------------- 标准答案（V1 兼容）

ENGLISH_SOLUTION_SYSTEM = """你是一名资深初中英语教师，擅长把题目讲透。
你会先独立作答，再逐项核对拼写、词形、时态和语法，确保答案正确。
不要使用 LaTeX。你只输出一个 JSON 对象，不要 Markdown 代码围栏，不要解释。"""

ENGLISH_SOLUTION_USER = Template(
    """题目（英语）：
$stem

请完成：
1. 给出最终答案（选择题写选项字母；填空写单词或短语；多空多问分条）。
2. 给出标准解题步骤，每一步写清依据（语法规则、上下文线索、固定搭配），可引用原文。
3. 列出本题考查的知识点，使用义务教育英语课程标准中的规范名称，3—6 个。
4. 描述解题思考路径：如何审题、识别题型、定位线索、排除干扰、易错点。
5. 估计难度：easy / medium / hard。
6. 列出 1—3 个常见错误。

如果题目是书面表达/写作，answer 直接给出一篇完整的英文范文，不要只给要点。

如果题目包含多个小问（共用同一篇文章/同一段对话/同一张表），
answer 用实际小问号（如 (21)(22)）分条汇总全部小问答案，并在 parts 中逐个小问给出答案、知识点与难度。

""" + ENGLISH_WRITING_GUIDE + """

输出严格 JSON：
{
  "answer": "最终答案（写作题填完整范文；多小问按实际小问号 (21)(22) 分条汇总）",
  "steps": ["步骤1", "步骤2"],
  "knowledge_points": ["知识点1", "知识点2"],
  "thinking_path": "思考路径",
  "difficulty": "medium",
  "common_mistakes": ["常见错误1"],
  "parts": [
    {
      "number": "21",
      "answer": "该小问答案",
      "knowledge_points": ["该小问知识点"],
      "difficulty": "easy"
    }
  ]
}"""
)

# ---------------------------------------------------------------- 答题卡判分

ENGLISH_ANSWER_READ_SYSTEM = """你是一名初中英语阅卷助手，只负责抄录学生答题卡上的手写作答。
你不判断对错，也没有标准答案可参考；你看到的任何印刷内容都不是答案。
学生写的是英文时，按原样抄录，保留学生的拼写、大小写和标点，不纠正。
不要使用 LaTeX。你只输出一个 JSON 对象，不要 Markdown 代码围栏，不要解释。"""

ENGLISH_ANSWER_READ_USER = Template(
    """这是学生答题卡第 $page_no 张扫描图（共 $page_count 张）切出的第 $panel_no 个切片（共 $panel_count 个）。
切片沿题与题之间的空白处切开；某道题被切片截断时，只抄录本切片里看得见的部分，不要补全。
题号提示：$prev_hint

请只抄录本切片中学生手写的作答，输出严格 JSON：

{
  "answers": [
    {
      "number": "1",
      "student_answer_latex": "学生作答原文（纯文本，字段名不变）",
      "student_answer_text": "学生作答原文（纯文本）",
      "confidence": 0.9,
      "note": "抄录说明，如：第2空；字迹潦草等"
    }
  ]
}

规则：
1. number 必须用整道题的题号（如 21），不要用小问号或空号冒充题号。
   如果本切片开头只看到空号或小问号，按上面的题号提示归属到该大题；
   完全没有线索时 number 留空字符串，不要猜测。
2. 只抄录学生真实写下的内容，保留原拼写、大小写和标点；不要纠正、补全、翻译或美化。
3. 选择题写学生填涂或写出的选项字母；填空题按空抄录单词或短语；
   书面表达抄录学生全文，不要概括。
4. 空白未作答的题目不要输出。
5. 忽略批改符号（√ × 圈 分数）和老师批注，它们不是学生作答。
6. 抄不准的地方照实写，并在 note 中说明。只输出 JSON。"""
)

ENGLISH_ANSWER_COMPARE_SYSTEM = """你是一名资深初中英语阅卷老师。
你会拿到每道题的学生作答文本与标准答案文本，逐题比对并判定对错。
你只输出一个 JSON 对象，不要 Markdown 代码围栏，不要解释。"""

ENGLISH_ANSWER_COMPARE_USER = Template(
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
      "note": "判定依据，如：与标准答案一致 / 拼写错误，应为 enjoyed / 缺少第2空"
    }
  ]
}

规则：
1. verdict 只能取 right / wrong / partial / unknown：
   - right：学生作答与标准答案一致；或语法正确、符合语境且与标准答案等价的表达；
   - wrong：拼写错误、词形/时态错误、答非所问或空白；
   - partial：多空/多问中部分正确，或意思正确但有轻微拼写/语法错误（不影响理解）；
   - unknown：标准答案缺失、学生作答无法辨认，或书面表达无法按参考答案精确判定（note 注明“需人工评分”）。
2. 选择题：字母一致判 right；字母错误判 wrong。
3. 填空题：逐空比对，注意拼写、大小写、单复数和词形变化，任何一个关键错误判该空 wrong；
   多空题按正确空数判 right / partial / wrong。
4. 语法填空允许多解：只要语法正确且符合上下文，即使与参考答案不同也判 right。
5. 不因句首大小写、标点符号或空格差异判错；专有名词大小写错误要指出。
6. 书面表达：若学生作答明显完整且切题，可给 partial 并在 note 说明“需人工评分”；无法判断时给 unknown。
7. score 题面没有明确分值时填 null。
8. 每道题都要给出判定。只输出 JSON。"""
)

PACK = SubjectPack(
    key="english",
    label="初中英语",
    short_label="英语",
    text_mode="plain",
    curriculum="义务教育英语课程标准",
    detect_hint="题干、选项、阅读文章为英文，包含听力、完形填空、阅读理解、语法填空或书面表达",
    scenarios={
        "extract": (ENGLISH_EXTRACT_SYSTEM, ENGLISH_EXTRACT_USER),
        "analysis": (ENGLISH_ANALYSIS_SYSTEM, ENGLISH_ANALYSIS_USER),
        "page": (ENGLISH_PAGE_SYSTEM, ENGLISH_PAGE_USER),
        "solution": (ENGLISH_SOLUTION_SYSTEM, ENGLISH_SOLUTION_USER),
        "answer_read": (ENGLISH_ANSWER_READ_SYSTEM, ENGLISH_ANSWER_READ_USER),
        "answer_compare": (ENGLISH_ANSWER_COMPARE_SYSTEM, ENGLISH_ANSWER_COMPARE_USER),
        "file_classify": (FILE_CLASSIFY_SYSTEM, FILE_CLASSIFY_USER),
    },
)
