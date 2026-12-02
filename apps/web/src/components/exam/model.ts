import type { ProblemOut } from '../../api/queries/problems'
import type {
  AnalysisFieldsOut, AnalysisMistakeOut, AnalysisPartOut, AnalysisPayloadOut, AnalysisStepOut, ContentPartOut,
  ProblemContentOut, WorkflowProblemOut,
} from '../../api/queries/workflow'
import { parseStem } from '../../constants/english'

export function asRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown> : null
}

export function stringValue(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

export function stringList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : []
}

export function emptyContent(): ProblemContentOut {
  return { schema_version: 1, stem: '', options: [], title: null, letter: null, text_mode: 'latex', parts: [], page_start: null, page_end: null, figure_desc: null }
}

export function emptyAnalysis(): AnalysisPayloadOut {
  return { answer: '', steps: [], thinking: null, knowledge: { direct: [], prerequisites: [] }, methods: [], mistakes: [], difficulty: null, confidence: null, parts: [] }
}

function analysisFields(value: Record<string, unknown>): AnalysisFieldsOut {
  const thinking = asRecord(value.thinking)
  const knowledge = asRecord(value.knowledge)
  const difficulty = asRecord(value.difficulty)
  const confidence = value.confidence
  return {
    ...value,
    answer: stringValue(value.answer),
    steps: Array.isArray(value.steps) ? value.steps.flatMap<AnalysisStepOut | string>((item) => {
      const step = asRecord(item)
      return typeof item === 'string' ? [item] : step ? [{ ...step, step: typeof step.step === 'number' ? step.step : null, content: stringValue(step.content), reason: stringValue(step.reason) }] : []
    }) : [],
    thinking: typeof value.thinking === 'string' ? value.thinking : thinking ? {
      ...thinking, key_conditions: stringList(thinking.key_conditions),
      problem_type: stringValue(thinking.problem_type), method: stringValue(thinking.method), breakthrough: stringValue(thinking.breakthrough),
    } : null,
    knowledge: { ...knowledge, direct: stringList(knowledge?.direct), prerequisites: stringList(knowledge?.prerequisites) },
    methods: stringList(value.methods),
    mistakes: Array.isArray(value.mistakes) ? value.mistakes.flatMap<AnalysisMistakeOut | string>((item) => {
      const mistake = asRecord(item)
      return typeof item === 'string' ? [item] : mistake ? [{ ...mistake, error: stringValue(mistake.error), reason: stringValue(mistake.reason) }] : []
    }) : [],
    difficulty: typeof value.difficulty === 'string' ? value.difficulty : difficulty ? {
      ...difficulty, level: stringValue(difficulty.level), reason: stringValue(difficulty.reason),
    } : null,
    confidence: typeof confidence === 'number' && Number.isFinite(confidence) && confidence >= 0 && confidence <= 1 ? confidence : null,
  }
}

/** Legacy JSON is parsed before rendering. Unknown fields are retained, not sent to KaTeX. */
export function parseAnalysisPayload(raw: unknown): AnalysisPayloadOut | null {
  let value = raw
  if (typeof raw === 'string') {
    try { value = JSON.parse(raw) } catch { return null }
  }
  const object = asRecord(value)
  if (!object) return null
  const parts: AnalysisPartOut[] = Array.isArray(object.parts) ? object.parts.flatMap((item, index) => {
    const part = asRecord(item)
    // The legacy viewer key is presentation-only. Never use it in a write or binding.
    return part ? [{ ...analysisFields(part), part_id: stringValue(part.part_id) || `legacy-view-${index}`, number: stringValue(part.number) }] : []
  }) : []
  return { ...analysisFields(object), parts }
}

export function legacyAnalysis(problem: ProblemOut): AnalysisPayloadOut | null {
  for (const kind of ['analysis', 'ai']) {
    const row = problem.solutions?.find((item) => item.kind === kind)
    if (!row?.latex) continue
    const parsed = parseAnalysisPayload(row.latex)
    if (parsed) return parsed
    // Non-JSON legacy AI text is an answer, not a structured payload.
    if (kind === 'ai' && !row.latex.trim().startsWith('{')) return { ...emptyAnalysis(), answer: row.latex }
  }
  const reference = problem.solutions?.find((item) => item.kind === 'reference')?.latex
  if (!reference) return null
  return parseAnalysisPayload(reference) ?? { ...emptyAnalysis(), answer: reference }
}

export function legacyContent(problem: ProblemOut): ProblemContentOut {
  const raw = problem.stem_latex || problem.stem_text || ''
  const english = problem.subject === 'english'
  const parsed = english ? parseStem(raw) : null
  const hasTitle = Boolean(parsed?.title && parsed.body && parsed.title.length <= 160 && !parsed.title.includes('\n'))
  const header = Boolean(parsed?.letter || hasTitle)
  const body = header ? hasTitle ? parsed?.body : [parsed?.title, parsed?.body].filter(Boolean).join('\n\n') : raw
  return {
    ...emptyContent(), stem: body || '',
    title: hasTitle ? parsed?.title || null : null, letter: header ? parsed?.letter || null : null,
    text_mode: english ? 'plain' : 'latex',
  }
}

export function isWorkflowProblem(problem: ProblemOut | WorkflowProblemOut): problem is WorkflowProblemOut {
  return 'publication_status' in problem
}

export function problemContent(problem: ProblemOut | WorkflowProblemOut): ProblemContentOut {
  return isWorkflowProblem(problem) ? problem.content ?? emptyContent() : legacyContent(problem)
}

export function problemAnalysis(problem: ProblemOut | WorkflowProblemOut): AnalysisPayloadOut | null {
  return isWorkflowProblem(problem) ? parseAnalysisPayload(problem.analysis) : legacyAnalysis(problem)
}

export function problemTitle(problem: Pick<WorkflowProblemOut, 'section' | 'number'>): string {
  return [problem.section, problem.number ? `第 ${problem.number} 题` : '未标题号'].filter(Boolean).join(' · ')
}

export function partTitle(part: Pick<ContentPartOut, 'part_id' | 'number'>, index: number): string {
  return part.number ? `小问 ${part.number}` : `小问 ${index + 1}`
}

/** Read/preview traversal only. Every write still carries the existing stable ID. */
export function contentParts(content: { parts?: ContentPartOut[] } | null | undefined): ContentPartOut[] {
  return (content?.parts ?? []).flatMap((part) => [part, ...contentParts(part)])
}

export function examSubjectLabel(subject: string): string {
  return { math: '数学', phy: '物理', physics: '物理', english: '英语' }[subject] ?? subject
}

export function resourcePath(assetId: string | null | undefined, url: string | null | undefined): string | null {
  return assetId ? `/assets/${encodeURIComponent(assetId)}/content` : url || null
}
