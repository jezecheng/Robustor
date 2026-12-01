/**
 * 英语试卷辅助：题目类型推断与题干结构解析。
 *
 * 后端 extraction 会把英语试卷的大题名原样写入 section（如
 * "Part 2 Grammar and Vocabulary"、"Part 3 Reading and Writing / II. Cloze"），
 * 并把 (letter)、title、正文用 \n\n 拼进 stem。前端需要根据这些信息做
 * 中文题型标注和标题行样式化。
 */

// ---------------------------------------------------------------------------
// 题型推断：从 section 英文名映射到中文题型标签
// ---------------------------------------------------------------------------

/** section 关键词 → 中文题型。按优先级排序，先匹配到的生效。 */
const SECTION_TYPE_MAP: { patterns: RegExp[]; label: string }[] = [
  { patterns: [/cloze/i, /完形/], label: '完形填空' },
  { patterns: [/vocabulary.*fill|选词填空/i, /词填空/], label: '选词填空' },
  { patterns: [/grammar.*fill|语法填空/i], label: '语法填空' },
  { patterns: [/首字母/i, /first.?letter/i], label: '首字母填空' },
  { patterns: [/information.*match|信息匹配/i, /match.*information/i], label: '信息匹配' },
  { patterns: [/reading/i, /阅读/], label: '阅读理解' },
  { patterns: [/phrases.*translation|短语翻译/i], label: '短语翻译' },
  { patterns: [/sentence.*translation|句子翻译/i, /翻译/i], label: '翻译' },
  { patterns: [/writing/i, /书面表达/i, /作文/i], label: '书面表达' },
  { patterns: [/phonetics|语音/i], label: '语音' },
  { patterns: [/grammar.*and.*vocabulary|语法与词汇/i, /grammar/i], label: '语法' },
  { patterns: [/listening/i, /听力/], label: '听力' },
  { patterns: [/error.*correction|短文改错/i, /改错/], label: '短文改错' },
  { patterns: [/task.*reading|任务型阅读/i], label: '任务型阅读' },
  { patterns: [/reply|回答问题/i, /简答/], label: '阅读简答' },
]

/**
 * 根据大题英文名推断中文题型；section 匹配到宽泛标签（如"语法"）时，
 * 再用 stem 内容做二次判定（是否有空号占位、阅读指令等），兜底给出更精确的题型。
 * 匹配不到时返回空字符串。
 */
export function inferProblemType(section?: string | null, stem?: string | null): string {
  if (!section) return _inferFromStem(stem)
  const text = section.trim()
  for (const entry of SECTION_TYPE_MAP) {
    if (entry.patterns.some((re) => re.test(text))) {
      // "语法" 是 Grammar and Vocabulary 大题的宽泛占位，实际可能装着完形/选词填空。
      // 当 stem 里有更精确的线索时，优先用 stem 的判定覆盖。
      if (entry.label === '语法') {
        const refined = _inferFromStem(stem)
        return refined || entry.label
      }
      return entry.label
    }
  }
  return _inferFromStem(stem)
}

/** stem 内容兜底：检测完形/选词填空/阅读等的正文特征。 */
function _inferFromStem(stem?: string | null): string {
  if (!stem) return ''
  const text = stem
  // 空号占位（__21__ / ____ / (21) ____）：完形填空最典型特征
  const blankCount = (text.match(/_{2,}/g) ?? []).length
  const numberedBlanks = (text.match(/\(\d+\)\s*_{2,}|__\d+__/g) ?? []).length
  if (blankCount >= 3 || numberedBlanks >= 2) {
    // 有候选词框提示词 → 选词填空；否则默认完形填空
    if (/选词|框中|方框|A—F|A-F|choose.*from/i.test(text)) return '选词填空'
    return '完形填空'
  }
  // 大题指令关键词
  if (/complete\s+the\s+passage/i.test(text)) return '完形填空'
  if (/read\s+the\s+passage\s+and\s+choose/i.test(text)) return '阅读理解'
  if (/read\s+the\s+passage/i.test(text)) return '阅读理解'
  if (/choose\s+the\s+best\s+answer/i.test(text)) return '阅读理解'
  if (/complete\s+the\s+following\s+passage/i.test(text)) return '完形填空'
  if (/complete\s+the\s+sentences?/i.test(text)) return '语法填空'
  if (/write\s+an?\s+essay|书面表达/i.test(text)) return '书面表达'
  return ''
}

// ---------------------------------------------------------------------------
// 题干结构解析：从 stem 中分离 (letter)、title 和正文
// ---------------------------------------------------------------------------

export type ParsedStem = {
  /** 题组字母，如 "II"、"A"、"B"；没有则为空。 */
  letter: string
  /** 文章标题，如 "The True Value of Work"；没有则为空。 */
  title: string
  /** 去掉 letter 和 title 之后的正文（包含大题指令、文章、小问等）。 */
  body: string
}

/** 匹配开头的 (letter) 或 罗马/阿拉伯数字题组编号。 */
const LETTER_RE = /^\s*[（(]\s*([A-Za-z0-9]+|[IVXLCDM]+|[一二三四五六七八九十]+)\s*[)）]\s*$/

/**
 * 把 flatten_problem 序列化后的 stem 拆成 letter / title / body 三部分。
 *
 * 约定（与后端结构一致）：
 *   (II)\n\nThe True Value of Work\n\nRead the passage...
 *   → { letter: "II", title: "The True Value of Work", body: "Read the passage..." }
 *
 * 没有 letter 或 title 时对应字段为空字符串，body 就是原 stem。
 */
export function parseStem(content: string): ParsedStem {
  const raw = (content ?? '').replace(/\\n/g, '\n').trim()
  if (!raw) return { letter: '', title: '', body: '' }

  // flatten_problem 用 \n\n 分隔 letter / title / stem。
  const blocks = raw.split(/\n{2,}/)
  let idx = 0
  let letter = ''
  let title = ''

  // 1) 题组字母
  const first = blocks[idx]?.trim() ?? ''
  const letterMatch = first.match(LETTER_RE)
  if (letterMatch) {
    letter = letterMatch[1]
    idx++
  }

  // 2) 标题：非空、且不是以空号/小题号/大写指令开头的短行
  const second = blocks[idx]?.trim() ?? ''
  if (second && !_looksLikeBodyStart(second)) {
    title = second
    idx++
  }

  // 3) 剩下的拼回正文（可能有多段 \n\n）
  const body = blocks.slice(idx).join('\n\n').trim()

  return { letter, title, body }
}

/** 粗略判断一段文字是不是正文/指令开头，而不是标题。 */
function _looksLikeBodyStart(text: string): boolean {
  // 包含空号占位：__49__ / (49) / ____ / blanks 等 → 大概率是完形/选词填空的正文
  if (/_{2,}/.test(text)) return true
  // 包含常见大题指令关键词
  const instructionKeywords = [
    /read\s+the\s+passage/i,
    /choose\s+the\s+best\s+answer/i,
    /complete\s+the\s+passage/i,
    /fill\s+in/i,
    /translate/i,
    /write\s+an?\s+essay/i,
    /answer\s+the\s+question/i,
    /从.*中选|阅读下面|根据材料|完成句子|书面表达/i,
  ]
  if (instructionKeywords.some((re) => re.test(text))) return true
  // 开头是数字/括号+数字（小题号）
  if (/^\s*[（(]?\s*\d+\s*[.．、)）)]/.test(text)) return true
  return false
}
