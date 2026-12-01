import { useEffect, useMemo, useState, useRef, useCallback } from 'react'
import type { ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { mediaUrl } from '../api/client'
import {
  useAnalyzeDocument,
  useDeleteDocument,
  useDocuments,
  useExportDocument,
  useJob,
  useLatexStatus,
  useRenameDocument,
} from '../api/queries/documents'
import type { DocumentListItem } from '../api/queries/documents'
import {
  useAnalyzeProblem,
  usePatchProblem,
  useProblems,
  usePutProblemAnalysis,
  useMergeProblems,
  useAddProblemImage,
  useDeleteProblemImage,
  useReorderProblems,
} from '../api/queries/problems'
import type { ProblemOut, ProblemOrderItem } from '../api/queries/problems'
import Latex from '../components/common/Latex'
import { StemRenderer } from '../components/common/StemRenderer'
import { Button } from '../ui/Button'
import { Sheet } from '../ui/Sheet'
import { SUBJECT_LABELS as SUBJECT_LABEL, SUBJECT_ORDER } from '../constants/subjects'
import { parseStem, inferProblemType } from '../constants/english'

const STAGES = [
  { value: 'primary', label: '小学' },
  { value: 'junior', label: '初中' },
  { value: 'senior', label: '高中' },
  { value: 'unknown', label: '未标注' },
]
const STAGE_LABEL: Record<string, string> = Object.fromEntries(
  STAGES.map((item) => [item.value, item.label]),
)

const DIFFICULTY_LABEL: Record<string, string> = {
  easy: '简单',
  medium: '中等',
  hard: '困难',
}

type StageGroup = { stage: string; label: string; documents: DocumentListItem[] }
type SubjectGroup = { subject: string; label: string; stages: StageGroup[] }

type AnalysisStep = { step?: number; content?: string; reason?: string }
type AnalysisMistake = { error?: string; reason?: string }
type AnalysisPart = {
  number?: string
  answer?: string
  methods?: string[]
  steps?: AnalysisStep[]
  knowledge?: { direct?: string[]; prerequisites?: string[] }
  mistakes?: AnalysisMistake[]
  difficulty?: { level?: string; reason?: string }
}
type ProblemAnalysis = {
  answer?: string
  confidence?: number
  methods?: string[]
  steps?: AnalysisStep[]
  thinking?: {
    key_conditions?: string[]
    problem_type?: string
    method?: string
    breakthrough?: string
  }
  knowledge?: { direct?: string[]; prerequisites?: string[] }
  mistakes?: AnalysisMistake[]
  difficulty?: { level?: string; reason?: string }
  parts?: AnalysisPart[]
}

type Draft = {
  stem: string
  answer: string
  steps: string
  problemType: string
  method: string
  methods: string
  breakthrough: string
  keyConditions: string
  direct: string
  prerequisites: string
  mistakes: string
  difficulty: string
  difficultyReason: string
}

/** 上传文件名常带附件前缀（uuid_...），展示时去掉。 */
function prettyName(name: string): string {
  return name.replace(/^(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_)+/i, '')
}

/** 从题干里取印刷题号，用于按 1、2、3… 排列。 */
function questionNumber(stem: string): number | null {
  const match = stem.match(/\\textbf\{\s*(\d+)\s*[.．、]/) ?? stem.match(/^\s*(\d+)\s*[.．、]/)
  return match ? Number(match[1]) : null
}

function problemRank(problem: ProblemOut): number {
  const numeric = Number((problem.number || '').match(/\d+/)?.[0])
  if (Number.isFinite(numeric)) return numeric
  return questionNumber(problem.stem_latex) ?? 9999
}

function problemLabel(problem: ProblemOut): string {
  const number = problem.number || questionNumber(problem.stem_latex)?.toString()
  return number ? `第 ${number} 题` : '题目'
}

function stemSource(problem: ProblemOut): string {
  return problem.stem_text || problem.stem_latex || ''
}

function parseAnalysis(problem: ProblemOut): ProblemAnalysis | null {
  const solution = (problem.solutions ?? []).find((item) => (item.kind as string) === 'analysis')
  if (!solution?.latex) return null
  try {
    const parsed = JSON.parse(solution.latex)
    if (!parsed || typeof parsed !== 'object') return null
    const analysis = parsed as ProblemAnalysis
    // 旧数据没有 confidence，回退到 analysis solution 自带的置信度
    if (analysis.confidence == null) analysis.confidence = solution.confidence
    return analysis
  } catch {
    return null
  }
}

function groupDocuments(documents: DocumentListItem[]): SubjectGroup[] {
  const bySubject = new Map<string, Map<string, DocumentListItem[]>>()
  for (const document of documents) {
    const subject = document.subject || 'other'
    const stage = STAGE_LABEL[document.stage] ? document.stage : 'unknown'
    if (!bySubject.has(subject)) bySubject.set(subject, new Map())
    const stages = bySubject.get(subject) as Map<string, DocumentListItem[]>
    stages.set(stage, [...(stages.get(stage) ?? []), document])
  }

  const subjectRank = (subject: string) => {
    const index = SUBJECT_ORDER.indexOf(subject)
    return index === -1 ? SUBJECT_ORDER.length : index
  }

  return [...bySubject.entries()]
    .sort(([a], [b]) => subjectRank(a) - subjectRank(b) || a.localeCompare(b))
    .map(([subject, stages]) => ({
      subject,
      label: SUBJECT_LABEL[subject] ?? subject,
      stages: STAGES.filter((item) => stages.has(item.value)).map((item) => ({
        stage: item.value,
        label: item.label,
        documents: stages.get(item.value) ?? [],
      })),
    }))
}

function splitLines(text: string): string[] {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
}

function splitPair(line: string): [string, string] {
  const [first, second] = line.split('|')
  return [(first ?? '').trim(), (second ?? '').trim()]
}

function toDraft(problem: ProblemOut, analysis: ProblemAnalysis | null): Draft {
  return {
    stem: problem.stem_latex || '',
    answer: analysis?.answer ?? '',
    steps: (analysis?.steps ?? [])
      .map((step) => [step.content ?? '', step.reason ?? ''].filter(Boolean).join(' | '))
      .join('\n'),
    problemType: analysis?.thinking?.problem_type ?? '',
    method: analysis?.thinking?.method ?? '',
    methods: (analysis?.methods ?? []).join('\n'),
    breakthrough: analysis?.thinking?.breakthrough ?? '',
    keyConditions: (analysis?.thinking?.key_conditions ?? []).join('\n'),
    direct: (analysis?.knowledge?.direct ?? []).join('\n'),
    prerequisites: (analysis?.knowledge?.prerequisites ?? []).join('\n'),
    mistakes: (analysis?.mistakes ?? [])
      .map((item) => [item.error ?? '', item.reason ?? ''].filter(Boolean).join(' | '))
      .join('\n'),
    difficulty: analysis?.difficulty?.level ?? 'medium',
    difficultyReason: analysis?.difficulty?.reason ?? '',
  }
}

function buildPayload(draft: Draft, confidence?: number): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    answer: draft.answer.trim(),
    methods: splitLines(draft.methods),
    steps: splitLines(draft.steps).map((line, index) => {
      const [content, reason] = splitPair(line)
      return { step: index + 1, content, reason }
    }),
    thinking: {
      key_conditions: splitLines(draft.keyConditions),
      problem_type: draft.problemType.trim(),
      method: draft.method.trim(),
      breakthrough: draft.breakthrough.trim(),
    },
    knowledge: {
      direct: splitLines(draft.direct),
      prerequisites: splitLines(draft.prerequisites),
    },
    mistakes: splitLines(draft.mistakes).map((line) => {
      const [error, reason] = splitPair(line)
      return { error, reason }
    }),
    difficulty: { level: draft.difficulty, reason: draft.difficultyReason.trim() },
  }
  // 人工编辑保留原 AI 自评信心指数，供展示与导出使用
  if (confidence != null) payload.confidence = confidence
  return payload
}

function Chips({ items, tone }: { items: string[]; tone?: 'accent' }) {
  if (!items.length) return null
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
      {items.map((item) => (
        <span
          key={item}
          className="chip chip-static"
          style={{
            fontSize: 11,
            ...(tone === 'accent'
              ? { background: 'var(--accent-soft)', color: 'var(--accent-ink)' }
              : {}),
          }}
        >
          <Latex value={item} mixed inline />
        </span>
      ))}
    </div>
  )
}

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <div className="muted" style={{ fontSize: 11, letterSpacing: '0.08em' }}>
        {title}
      </div>
      {children}
    </section>
  )
}

function AnalysisBanner({
  problem,
  analysis,
}: {
  problem: ProblemOut
  analysis: ProblemAnalysis
}) {
  if (problem.analysis_source === 'manual') {
    return (
      <div
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 6,
          padding: '4px 10px',
          borderRadius: 999,
          background: 'var(--ok-soft)',
          color: 'var(--ok)',
          fontSize: 12,
          fontWeight: 600,
        }}
      >
        ✍️ 已人工校正
      </div>
    )
  }

  const confidence = analysis.confidence
  const percent = confidence != null ? Math.round(confidence * 100) : null
  const low = confidence != null && confidence < 0.7

  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
      <span
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 6,
          padding: '4px 10px',
          borderRadius: 999,
          background: low ? 'var(--warn-soft)' : 'var(--accent-soft)',
          color: low ? 'var(--warn)' : 'var(--accent-ink)',
          fontSize: 12,
          fontWeight: 600,
        }}
      >
        🤖 答案由 AI 生成{percent != null ? ` · 信心指数 ${percent}%` : ''}
      </span>
      {low && (
        <span style={{ color: 'var(--warn)', fontSize: 11 }}>信心偏低，建议人工复核</span>
      )}
    </div>
  )
}

function AnalysisView({ analysis }: { analysis: ProblemAnalysis }) {
  const steps = analysis.steps ?? []
  const thinking = analysis.thinking ?? {}
  const knowledge = analysis.knowledge ?? {}
  const mistakes = analysis.mistakes ?? []
  const difficulty = analysis.difficulty ?? {}

  const hasThinking =
    Boolean(thinking.problem_type || thinking.method || thinking.breakthrough) ||
    (thinking.key_conditions ?? []).length > 0
  const hasKnowledge =
    (knowledge.direct ?? []).length > 0 || (knowledge.prerequisites ?? []).length > 0

  const methods = (analysis.methods ?? []).filter(Boolean)
  const methodChips = methods.length ? methods : thinking.method ? [thinking.method] : []

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
      {analysis.answer && (
        <Block title="答案">
          <Latex value={analysis.answer} block mixed className="library-stem" />
        </Block>
      )}

      {steps.length > 0 && (
        <Block title="解题步骤">
          <ol style={{ margin: 0, paddingLeft: 20, display: 'flex', flexDirection: 'column', gap: 8 }}>
            {steps.map((step, index) => (
              <li key={index} style={{ fontSize: 13, lineHeight: 1.6 }}>
                <Latex value={step.content ?? ''} mixed />
                {step.reason && (
                  <div className="muted" style={{ fontSize: 11, marginTop: 2 }}>
                    依据：<Latex value={step.reason} mixed inline />
                  </div>
                )}
              </li>
            ))}
          </ol>
        </Block>
      )}

      {hasThinking && (
        <Block title="解题思路">
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 13 }}>
            {thinking.problem_type && (
              <div>
                <span className="muted">题型：</span>
                <Latex value={thinking.problem_type} mixed inline />
              </div>
            )}
            {thinking.method && (
              <div>
                <span className="muted">方法：</span>
                <Latex value={thinking.method} mixed inline />
              </div>
            )}
            {thinking.breakthrough && (
              <div>
                <span className="muted">突破点：</span>
                <Latex value={thinking.breakthrough} mixed inline />
              </div>
            )}
            <Chips items={thinking.key_conditions ?? []} />
          </div>
        </Block>
      )}

      {methodChips.length > 0 && (
        <Block title="核心方法论">
          <Chips items={methodChips} tone="accent" />
        </Block>
      )}

      {hasKnowledge && (
        <Block title="知识点">
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <Chips items={knowledge.direct ?? []} tone="accent" />
            {(knowledge.prerequisites ?? []).length > 0 && (
              <div style={{ fontSize: 11 }}>
                <span className="muted">前置：</span>
                <Latex value={(knowledge.prerequisites ?? []).join('、')} mixed inline />
              </div>
            )}
          </div>
        </Block>
      )}

      {mistakes.length > 0 && (
        <Block title="易错点">
          <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13, lineHeight: 1.6 }}>
            {mistakes.map((item, index) => (
              <li key={index}>
                <Latex value={item.error ?? ''} mixed inline />
                {item.reason && (
                  <div className="muted" style={{ fontSize: 11 }}>
                    <Latex value={item.reason} mixed inline />
                  </div>
                )}
              </li>
            ))}
          </ul>
        </Block>
      )}

      {difficulty.level && (
        <Block title="难度">
          <div style={{ fontSize: 13 }}>
            <span className="tag" style={{ background: 'var(--accent-soft)', color: 'var(--accent-ink)' }}>
              {DIFFICULTY_LABEL[difficulty.level] ?? difficulty.level}
            </span>
            {difficulty.reason && (
              <span className="muted" style={{ fontSize: 12, marginLeft: 8 }}>
                <Latex value={difficulty.reason} mixed inline />
              </span>
            )}
          </div>
        </Block>
      )}

      {/* 逐小问详解：母题（完形填空/阅读理解）才会有 parts */}
      {(() => {
        const parts = (analysis.parts ?? []).filter((p) => p && (p.answer || p.methods?.length || p.knowledge?.direct?.length || p.mistakes?.length || p.steps?.length))
        if (parts.length === 0) return null
        return (
          <Block title={`逐小问详解（${parts.length} 小题）`}>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
              {parts.map((part, idx) => {
                const pMethods = (part.methods ?? []).filter(Boolean)
                const pKnowledge = part.knowledge ?? {}
                const pMistakes = part.mistakes ?? []
                const pSteps = part.steps ?? []
                const pDiff = part.difficulty ?? {}
                return (
                  <details
                    key={idx}
                    style={{
                      border: '1px solid var(--border)',
                      borderRadius: 8,
                      padding: '10px 14px',
                      background: 'var(--surface-soft)',
                    }}
                  >
                    <summary
                      style={{
                        cursor: 'pointer',
                        fontSize: 13,
                        fontWeight: 600,
                        userSelect: 'none',
                        outline: 'none',
                      }}
                    >
                      {part.number ? `第 ${part.number} 空` : `小题 ${idx + 1}`}
                      {part.answer && (
                        <span style={{ marginLeft: 10, fontWeight: 400, color: 'var(--accent)' }}>
                          答案：<Latex value={part.answer} mixed inline />
                        </span>
                      )}
                      {pDiff.level && (
                        <span
                          style={{
                            marginLeft: 8,
                            fontSize: 10,
                            padding: '1px 6px',
                            borderRadius: 999,
                            background: 'var(--accent-soft)',
                            color: 'var(--accent-ink)',
                          }}
                        >
                          {DIFFICULTY_LABEL[pDiff.level] ?? pDiff.level}
                        </span>
                      )}
                    </summary>
                    <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 10 }}>
                      {pMethods.length > 0 && (
                        <div>
                          <span className="muted" style={{ fontSize: 11 }}>方法论</span>
                          <Chips items={pMethods} tone="accent" />
                        </div>
                      )}
                      {(pKnowledge.direct?.length ?? 0) > 0 && (
                        <div>
                          <span className="muted" style={{ fontSize: 11 }}>知识点</span>
                          <Chips items={pKnowledge.direct ?? []} tone="accent" />
                        </div>
                      )}
                      {pSteps.length > 0 && (
                        <div>
                          <span className="muted" style={{ fontSize: 11 }}>解题步骤</span>
                          <ol style={{ margin: '4px 0 0', paddingLeft: 18, fontSize: 12, lineHeight: 1.6 }}>
                            {pSteps.map((step, sIdx) => (
                              <li key={sIdx}>
                                <Latex value={step.content ?? ''} mixed />
                                {step.reason && (
                                  <div className="muted" style={{ fontSize: 10, marginTop: 1 }}>
                                    依据：<Latex value={step.reason} mixed inline />
                                  </div>
                                )}
                              </li>
                            ))}
                          </ol>
                        </div>
                      )}
                      {pMistakes.length > 0 && (
                        <div>
                          <span className="muted" style={{ fontSize: 11 }}>易错点</span>
                          <ul style={{ margin: '4px 0 0', paddingLeft: 18, fontSize: 12, lineHeight: 1.5 }}>
                            {pMistakes.map((m, mIdx) => (
                              <li key={mIdx}>
                                <Latex value={m.error ?? ''} mixed inline />
                                {m.reason && (
                                  <span className="muted" style={{ fontSize: 10, marginLeft: 4 }}>
                                    （<Latex value={m.reason} mixed inline />）
                                  </span>
                                )}
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </div>
                  </details>
                )
              })}
            </div>
          </Block>
        )
      })()}
    </div>
  )
}

function Editor({ draft, onChange }: { draft: Draft; onChange: (next: Draft) => void }) {
  const set = (patch: Partial<Draft>) => onChange({ ...draft, ...patch })
  const textarea = (label: string, key: keyof Draft, hint?: string) => (
    <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12 }}>
      <span className="muted">
        {label}
        {hint && <span style={{ marginLeft: 6, fontSize: 10 }}>{hint}</span>}
      </span>
      <textarea
        className="input"
        value={draft[key]}
        onChange={(event) => set({ [key]: event.target.value } as Partial<Draft>)}
        rows={3}
        style={{ resize: 'vertical', fontFamily: 'var(--font-mono)', fontSize: 12 }}
      />
    </label>
  )

  /** 带 LaTeX 实时预览的编辑区：左侧源码，右侧渲染效果。 */
  const latexTextarea = (label: string, key: keyof Draft, hint?: string) => {
    const raw = draft[key] ?? ''
    return (
      <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12 }}>
        <span className="muted">
          {label}
          {hint && <span style={{ marginLeft: 6, fontSize: 10 }}>{hint}</span>}
        </span>
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: '1fr 1fr',
            gap: 'var(--space-2)',
            border: '1px solid var(--line)',
            borderRadius: 'var(--radius-sm)',
            overflow: 'hidden',
          }}
        >
          <textarea
            className="input"
            value={raw}
            onChange={(event) => set({ [key]: event.target.value } as Partial<Draft>)}
            rows={4}
            spellCheck={false}
            style={{
              resize: 'vertical',
              fontFamily: 'var(--font-mono)',
              fontSize: 12,
              border: 'none',
              borderRadius: 0,
            }}
          />
          <div
            style={{
              padding: 'var(--space-2)',
              minHeight: 60,
              background: 'var(--surface-2)',
              borderLeft: '1px solid var(--line)',
              fontSize: 13,
              lineHeight: 1.6,
              overflow: 'auto',
            }}
          >
            {raw ? (
              <Latex value={raw} mixed block />
            ) : (
              <span className="muted" style={{ fontSize: 11 }}>
                （预览区 — 左侧输入 LaTeX 或纯文本后实时显示）
              </span>
            )}
          </div>
        </div>
      </label>
    )
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
      {latexTextarea('题干（LaTeX）', 'stem', '支持 $$...$$ / $...$ 与纯文本混排')}
      {latexTextarea('答案（LaTeX）', 'answer')}
      {textarea('解题步骤', 'steps', '每行一步，格式：步骤内容 | 依据')}
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 'var(--space-3)' }}>
        <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12 }}>
          <span className="muted">题型</span>
          <input
            className="input"
            value={draft.problemType}
            onChange={(event) => set({ problemType: event.target.value })}
          />
        </label>
        <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12 }}>
          <span className="muted">解题方法</span>
          <input
            className="input"
            value={draft.method}
            onChange={(event) => set({ method: event.target.value })}
          />
        </label>
      </div>
      {textarea('核心突破点', 'breakthrough')}
      {textarea('核心方法论', 'methods', '每行一个，如：韦达定理、倍长中线法')}
      {textarea('关键条件', 'keyConditions', '每行一个')}
      {textarea('直接知识点', 'direct', '每行一个')}
      {textarea('前置知识点', 'prerequisites', '每行一个')}
      {textarea('易错点', 'mistakes', '每行一个，格式：错误描述 | 原因')}
      <div style={{ display: 'grid', gridTemplateColumns: '140px 1fr', gap: 'var(--space-3)' }}>
        <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12 }}>
          <span className="muted">难度</span>
          <select
            className="input"
            value={draft.difficulty}
            onChange={(event) => set({ difficulty: event.target.value })}
          >
            <option value="easy">简单</option>
            <option value="medium">中等</option>
            <option value="hard">困难</option>
          </select>
        </label>
        <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12 }}>
          <span className="muted">难度依据</span>
          <input
            className="input"
            value={draft.difficultyReason}
            onChange={(event) => set({ difficultyReason: event.target.value })}
          />
        </label>
      </div>
    </div>
  )
}

function ProblemDetail({
  problem,
  allProblems,
  onClose,
  onMerged,
  autoEdit = false,
}: {
  problem: ProblemOut
  allProblems: ProblemOut[]
  onClose: () => void
  onMerged?: () => void
  autoEdit?: boolean
}) {
  const analysis = useMemo(() => parseAnalysis(problem), [problem])
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState<Draft>(() => toDraft(problem, analysis))
  const [error, setError] = useState<string | null>(null)
  const [overwriteOpen, setOverwriteOpen] = useState(false)
  const [analyzeJobId, setAnalyzeJobId] = useState<string | null>(null)
  const [mergeOpen, setMergeOpen] = useState(false)
  const [imageUploadOpen, setImageUploadOpen] = useState(false)
  const queryClient = useQueryClient()

  // 题目基本信息编辑
  const [infoEditing, setInfoEditing] = useState(false)
  const [infoSection, setInfoSection] = useState(problem.section || '')
  const [infoNumber, setInfoNumber] = useState(problem.number || '')

  const patch = usePatchProblem(problem.id)
  const putAnalysis = usePutProblemAnalysis(problem.id)
  const analyze = useAnalyzeProblem(problem.id)
  const mergeMutation = useMergeProblems()
  const addImage = useAddProblemImage(problem.id)
  const deleteImage = useDeleteProblemImage(problem.id)
  const analyzeJob = useJob(analyzeJobId ?? undefined, 3000)
  const saving = patch.isPending || putAnalysis.isPending
  const analyzing = analyze.isPending || Boolean(analyzeJobId)
  const images = problem.images ?? []

  // 同一份试卷的其他题目（用于合并）
  const otherProblems = useMemo(
    () => allProblems.filter((p) => p.id !== problem.id),
    [allProblems, problem.id],
  )

  // 所有大题名称（用于下拉）
  const allSections = useMemo(() => {
    const sections = new Set<string>()
    for (const p of allProblems) {
      if (p.section) sections.add(p.section)
    }
    return Array.from(sections)
  }, [allProblems])

  useEffect(() => {
    const status = analyzeJob.data?.status
    if (!analyzeJobId || (status !== 'done' && status !== 'failed')) return
    void queryClient.invalidateQueries({ queryKey: ['problems'] })
    void queryClient.invalidateQueries({ queryKey: ['problem', problem.id] })
    setAnalyzeJobId(null)
  }, [analyzeJobId, analyzeJob.data, problem.id, queryClient])

  // 重置基本信息编辑状态
  useEffect(() => {
    setInfoSection(problem.section || '')
    setInfoNumber(problem.number || '')
    setInfoEditing(false)
  }, [problem.id, problem.section, problem.number])

  // 外部请求直接进入编辑模式
  useEffect(() => {
    if (autoEdit) {
      setDraft(toDraft(problem, analysis))
      setError(null)
      setEditing(true)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoEdit, problem.id])

  const startEdit = () => {
    setDraft(toDraft(problem, analysis))
    setError(null)
    setEditing(true)
  }

  const runAnalyze = async (force: boolean) => {
    setError(null)
    try {
      const result = await analyze.mutateAsync(force)
      setAnalyzeJobId(result.job_id)
      setOverwriteOpen(false)
    } catch (err) {
      setError(err instanceof Error ? err.message : '重新生成失败，请重试')
    }
  }

  const requestAnalyze = () => {
    if (problem.analysis_source === 'manual') {
      setError(null)
      setOverwriteOpen(true)
      return
    }
    void runAnalyze(false)
  }

  const save = async () => {
    setError(null)
    try {
      if (draft.stem !== problem.stem_latex) {
        await patch.mutateAsync({ stem_latex: draft.stem })
      }
      await putAnalysis.mutateAsync(buildPayload(draft, analysis?.confidence))
      setEditing(false)
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存失败，请重试')
    }
  }

  const clearAnalysis = async () => {
    if (!window.confirm('确定清空这道题的 AI 详细解答？')) return
    setError(null)
    try {
      await putAnalysis.mutateAsync({})
      setEditing(false)
    } catch (err) {
      setError(err instanceof Error ? err.message : '清空失败，请重试')
    }
  }

  const saveInfo = async () => {
    setError(null)
    try {
      await patch.mutateAsync({ section: infoSection, number: infoNumber })
      setInfoEditing(false)
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存失败，请重试')
    }
  }

  const handleMerge = async (targetId: string) => {
    setError(null)
    try {
      await mergeMutation.mutateAsync({ source_id: problem.id, target_id: targetId })
      setMergeOpen(false)
      onMerged?.()
    } catch (err) {
      setError(err instanceof Error ? err.message : '合并失败，请重试')
    }
  }

  const handleDeleteImage = async (imageId: string) => {
    if (!window.confirm('确定删除这张配图？')) return
    setError(null)
    try {
      await deleteImage.mutateAsync(imageId)
    } catch (err) {
      setError(err instanceof Error ? err.message : '删除失败，请重试')
    }
  }

  return (
    <aside className="card library-detail" style={{ padding: 'var(--space-4)' }}>
      {/* 头部：题号和大题 */}
      <div className="row" style={{ gap: 8, flexWrap: 'wrap', marginBottom: 'var(--space-3)' }}>
        {infoEditing ? (
          <>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flex: 1 }}>
              <input
                type="text"
                value={infoSection}
                onChange={(e) => setInfoSection(e.target.value)}
                placeholder="大题（如：一、选择题）"
                className="input"
                style={{ width: 140, fontSize: 12 }}
                list="section-options"
              />
              <datalist id="section-options">
                {allSections.map((s) => (
                  <option key={s} value={s} />
                ))}
              </datalist>
              <span style={{ fontSize: 12 }}>第</span>
              <input
                type="text"
                value={infoNumber}
                onChange={(e) => setInfoNumber(e.target.value)}
                placeholder="题号"
                className="input"
                style={{ width: 50, fontSize: 12 }}
              />
              <span style={{ fontSize: 12 }}>题</span>
            </div>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={saveInfo}
              disabled={patch.isPending}
            >
              保存
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => {
                setInfoSection(problem.section || '')
                setInfoNumber(problem.number || '')
                setInfoEditing(false)
              }}
            >
              取消
            </button>
          </>
        ) : (
          <>
            <span
              className="tag"
              style={{ background: 'var(--accent-soft)', color: 'var(--accent-ink)' }}
            >
              {problemLabel(problem)}
            </span>
            {problem.section && (
              <span className="muted" style={{ fontSize: 11 }}>
                {problem.section}
              </span>
            )}
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => setInfoEditing(true)}
              title="编辑题号"
              style={{ padding: '2px 6px', fontSize: 11 }}
            >
              ✏️
            </button>
            <span className="grow" />
            <button type="button" className="btn btn-ghost btn-sm" onClick={onClose}>
              关闭
            </button>
          </>
        )}
      </div>

      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          gap: 'var(--space-4)',
        }}
      >
        {editing ? (
          <>
            <Editor draft={draft} onChange={setDraft} />
            {error && <div style={{ color: 'var(--danger)', fontSize: 12 }}>{error}</div>}
            <div className="row" style={{ gap: 8 }}>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={save}
                disabled={saving}
              >
                {saving ? '保存中…' : '保存'}
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => setEditing(false)}
                disabled={saving}
              >
                取消
              </button>
              {analysis && (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={clearAnalysis}
                  disabled={saving}
                >
                  清空解答
                </button>
              )}
            </div>
          </>
        ) : (
          <>
            <Block title="题干">
              <StemRenderer
                content={problem.stem_latex || problem.stem_text || ''}
                className="library-stem"
                section={problem.section}
              />
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 10,
                  marginTop: 12,
                  padding: '8px 12px',
                  border: '1px dashed var(--line-strong)',
                  borderRadius: 'var(--radius-sm)',
                  background: 'var(--surface-2)',
                }}
              >
                <span className="muted" style={{ fontSize: 11, flex: 1, lineHeight: 1.4 }}>
                  AI 抽取的题干可能不完全准确；如需修正文章标题、空号、选项或原文，可直接手动编辑。
                </span>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm tip tip-top"
                  onClick={startEdit}
                  style={{ padding: '4px 10px', fontSize: 12 }}
                  data-tip="进入编辑模式，可直接修改题干 LaTeX，保存后立即生效"
                >
                  ✏️ 手动编辑题干
                </button>
              </div>
            </Block>

            {/* 配图区域 */}
            <Block title={`配图（${images.length}）`}>
              {images.length > 0 ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
                  {images.map((image) => (
                    <figure key={image.id} style={{ margin: 0, position: 'relative' }}>
                      <a href={mediaUrl(image.image_path)} target="_blank" rel="noreferrer">
                        <img
                          src={mediaUrl(image.image_path)}
                          alt={image.caption || '题目附图'}
                          loading="lazy"
                          style={{
                            display: 'block',
                            width: 'auto',
                            maxWidth: '100%',
                            height: 'auto',
                            objectFit: 'contain',
                            background: '#fff',
                            border: '1px solid var(--line)',
                            borderRadius: 'var(--radius-sm)',
                          }}
                        />
                      </a>
                      <button
                        type="button"
                        className="tip tip-left"
                        onClick={() => handleDeleteImage(image.id)}
                        style={{
                          position: 'absolute',
                          top: 4,
                          right: 4,
                          width: 20,
                          height: 20,
                          borderRadius: '50%',
                          background: 'var(--danger)',
                          color: 'white',
                          border: 'none',
                          cursor: 'pointer',
                          fontSize: 12,
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                        }}
                        data-tip="删除这张配图"
                      >
                        ×
                      </button>
                      {image.caption && (
                        <figcaption className="muted" style={{ fontSize: 11, marginTop: 4 }}>
                          {image.caption}
                        </figcaption>
                      )}
                    </figure>
                  ))}
                  {/* 有配图时也保留醒目入口 */}
                  <button
                    type="button"
                    className="tip tip-top"
                    onClick={() => setImageUploadOpen(true)}
                    style={{
                      width: '100%',
                      padding: '14px 16px',
                      border: '2px dashed var(--accent)',
                      borderRadius: 'var(--radius-sm)',
                      background: 'var(--accent-soft)',
                      color: 'var(--accent-ink)',
                      cursor: 'pointer',
                      fontSize: 13,
                      fontWeight: 600,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      gap: 8,
                    }}
                    data-tip="支持直接把图片拖到下一页，或按 Ctrl+V 粘贴"
                  >
                    🖼️ 再添加一张配图
                  </button>
                </div>
              ) : (
                // 空态：更大更醒目的上传入口
                <button
                  type="button"
                  className="tip tip-bottom"
                  onClick={() => setImageUploadOpen(true)}
                  style={{
                    width: '100%',
                    padding: '28px 20px',
                    border: '2px dashed var(--accent)',
                    borderRadius: 'var(--radius-sm)',
                    background: 'var(--accent-soft)',
                    color: 'var(--accent-ink)',
                    cursor: 'pointer',
                    fontSize: 14,
                    fontWeight: 700,
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    gap: 6,
                  }}
                  data-tip="支持直接把图片拖到下一页，或按 Ctrl+V 粘贴"
                >
                  <span style={{ fontSize: 26, lineHeight: 1 }}>🖼️</span>
                  <span>添加配图</span>
                  <span
                    style={{
                      fontSize: 11,
                      fontWeight: 400,
                      opacity: 0.75,
                      color: 'var(--ink-2)',
                    }}
                  >
                    拖入图片或 Ctrl+V 粘贴均可
                  </span>
                </button>
              )}
            </Block>

            <Block title="AI 详细解答">
              {analysis ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
                  <AnalysisBanner problem={problem} analysis={analysis} />
                  <AnalysisView analysis={analysis} />
                </div>
              ) : (
                <div className="muted" style={{ fontSize: 12 }}>
                  暂无 AI 详细解答
                </div>
              )}
            </Block>

            {error && <div style={{ color: 'var(--danger)', fontSize: 12 }}>{error}</div>}
            <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
              <button type="button" className="btn btn-primary btn-sm" onClick={startEdit}>
                {analysis ? '编辑题目与解答' : '手动添加解答'}
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={requestAnalyze}
                disabled={analyzing || saving}
              >
                {analyzing ? 'AI 生成中…' : analysis ? 'AI 重新生成' : 'AI 生成解答'}
              </button>
              {otherProblems.length > 0 && (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => setMergeOpen(true)}
                >
                  🔗 合并到其他题
                </button>
              )}
            </div>
          </>
        )}
      </div>

      {/* 覆盖人工校正确认 */}
      <Sheet
        open={overwriteOpen}
        title="覆盖人工校正？"
        onClose={() => setOverwriteOpen(false)}
        footer={
          <div className="row" style={{ gap: 8, justifyContent: 'flex-end' }}>
            <Button variant="ghost" onClick={() => setOverwriteOpen(false)}>
              取消
            </Button>
            <Button
              variant="danger"
              onClick={() => void runAnalyze(true)}
              disabled={analyze.isPending}
            >
              {analyze.isPending ? '提交中…' : '仍然重新生成'}
            </Button>
          </div>
        }
      >
        <div
          style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)', fontSize: 13 }}
        >
          <div>
            这道题已经人工校正过。重新用 AI 生成会
            <strong style={{ margin: '0 4px', color: 'var(--danger)' }}>覆盖你当前的解答</strong>
            ，且无法恢复。
          </div>
          <div className="muted" style={{ fontSize: 12 }}>
            如果只想补充题目或知识点，建议直接编辑。
          </div>
          {error && <div style={{ color: 'var(--danger)', fontSize: 12 }}>{error}</div>}
        </div>
      </Sheet>

      {/* 合并题目对话框 */}
      <Sheet open={mergeOpen} title="合并题目" onClose={() => setMergeOpen(false)}>
        <MergeDialog
          sourceProblem={problem}
          otherProblems={otherProblems}
          onConfirm={handleMerge}
          onCancel={() => setMergeOpen(false)}
          isPending={mergeMutation.isPending}
          error={error}
        />
      </Sheet>

      {/* 添加配图对话框 */}
      <Sheet open={imageUploadOpen} title="添加配图" onClose={() => setImageUploadOpen(false)}>
        <ImageUploadDialog
          onUpload={async (data) => {
            setError(null)
            try {
              await addImage.mutateAsync({ image_data: data })
              setImageUploadOpen(false)
            } catch (err) {
              setError(err instanceof Error ? err.message : '上传失败，请重试')
            }
          }}
          onCancel={() => setImageUploadOpen(false)}
          isPending={addImage.isPending}
          error={error}
        />
      </Sheet>
    </aside>
  )
}

/** 合并题目对话框 */
function MergeDialog({
  sourceProblem,
  otherProblems,
  onConfirm,
  onCancel,
  isPending,
  error,
}: {
  sourceProblem: ProblemOut
  otherProblems: ProblemOut[]
  onConfirm: (targetId: string) => void
  onCancel: () => void
  isPending: boolean
  error: string | null
}) {
  const [selectedId, setSelectedId] = useState<string | null>(null)

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
      <div style={{ fontSize: 13 }}>
        将 <strong>{problemLabel(sourceProblem)}</strong> 合并到：
      </div>

      <div
        style={{
          maxHeight: 300,
          overflow: 'auto',
          border: '1px solid var(--line)',
          borderRadius: 'var(--radius-sm)',
        }}
      >
        {otherProblems.map((p) => {
          const isSelected = selectedId === p.id
          return (
            <div
              key={p.id}
              onClick={() => setSelectedId(p.id)}
              style={{
                padding: 'var(--space-2) var(--space-3)',
                cursor: 'pointer',
                background: isSelected ? 'var(--accent-soft)' : 'transparent',
                borderBottom: '1px solid var(--line)',
                display: 'flex',
                alignItems: 'center',
                gap: 'var(--space-2)',
              }}
            >
              <input
                type="radio"
                checked={isSelected}
                onChange={() => setSelectedId(p.id)}
                style={{ margin: 0 }}
              />
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ fontWeight: 500, fontSize: 13 }}>
                  {p.section && <span style={{ color: 'var(--fg-2)' }}>{p.section} · </span>}
                  第 {p.number || '?'} 题
                </div>
                <div
                  style={{
                    fontSize: 12,
                    color: 'var(--fg-3)',
                    whiteSpace: 'nowrap',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                  }}
                >
                  {stemSource(p).slice(0, 60)}...
                </div>
              </div>
            </div>
          )
        })}
      </div>

      <div
        style={{
          fontSize: 12,
          color: 'var(--fg-2)',
          background: 'var(--surface-2)',
          padding: 'var(--space-2)',
          borderRadius: 'var(--radius-sm)',
        }}
      >
        <div style={{ marginBottom: 4 }}>合并后：</div>
        <ul style={{ margin: 0, paddingLeft: 20 }}>
          <li>当前题的题干追加到目标题之后</li>
          <li>当前题的配图转移到目标题</li>
          <li>当前题将被删除</li>
        </ul>
      </div>

      {error && <div style={{ color: 'var(--danger)', fontSize: 12 }}>{error}</div>}

      <div style={{ display: 'flex', gap: 'var(--space-2)', justifyContent: 'flex-end' }}>
        <Button variant="ghost" onClick={onCancel}>
          取消
        </Button>
        <Button onClick={() => selectedId && onConfirm(selectedId)} disabled={!selectedId || isPending}>
          {isPending ? '合并中…' : '确认合并'}
        </Button>
      </div>
    </div>
  )
}

/** 上传配图对话框 */
function ImageUploadDialog({
  onUpload,
  onCancel,
  isPending,
  error,
}: {
  onUpload: (imageData: string) => void
  onCancel: () => void
  isPending: boolean
  error: string | null
}) {
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [preview, setPreview] = useState<string | null>(null)

  const handleFileChange = useCallback((e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file) return

    const reader = new FileReader()
    reader.onload = () => {
      setPreview(reader.result as string)
    }
    reader.readAsDataURL(file)
  }, [])

  const handlePaste = useCallback((e: React.ClipboardEvent) => {
    const items = e.clipboardData.items
    for (const item of items) {
      if (item.type.startsWith('image/')) {
        const file = item.getAsFile()
        if (!file) continue
        const reader = new FileReader()
        reader.onload = () => {
          setPreview(reader.result as string)
        }
        reader.readAsDataURL(file)
        break
      }
    }
  }, [])

  return (
    <div
      style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}
      onPaste={handlePaste}
    >
      <div style={{ fontSize: 13 }}>选择图片或粘贴剪贴板中的图片：</div>

      <input
        ref={fileInputRef}
        type="file"
        accept="image/*"
        onChange={handleFileChange}
        style={{ display: 'none' }}
      />

      <div
        onClick={() => fileInputRef.current?.click()}
        style={{
          border: '2px dashed var(--line)',
          borderRadius: 'var(--radius-sm)',
          padding: 'var(--space-4)',
          textAlign: 'center',
          cursor: 'pointer',
          background: 'var(--surface-2)',
        }}
      >
        {preview ? (
          <img
            src={preview}
            alt="预览"
            style={{ maxWidth: '100%', maxHeight: 200, objectFit: 'contain' }}
          />
        ) : (
          <div className="muted">点击选择图片或 Ctrl+V 粘贴</div>
        )}
      </div>

      {error && <div style={{ color: 'var(--danger)', fontSize: 12 }}>{error}</div>}

      <div style={{ display: 'flex', gap: 'var(--space-2)', justifyContent: 'flex-end' }}>
        <Button variant="ghost" onClick={onCancel}>
          取消
        </Button>
        <Button onClick={() => preview && onUpload(preview)} disabled={!preview || isPending}>
          {isPending ? '上传中…' : '上传'}
        </Button>
      </div>
    </div>
  )
}

export default function Library() {
  const documentsQuery = useDocuments()
  const renameDocument = useRenameDocument()
  const deleteDocument = useDeleteDocument()
  const analyzeDocument = useAnalyzeDocument()
  const exportDocument = useExportDocument()
  const latexStatus = useLatexStatus()
  const reorderProblems = useReorderProblems()
  const queryClient = useQueryClient()
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [selectedProblemId, setSelectedProblemId] = useState<string | null>(null)
  const [autoEditProblemId, setAutoEditProblemId] = useState<string | null>(null)
  const [renameOpen, setRenameOpen] = useState(false)
  const [renameDraft, setRenameDraft] = useState('')
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [analyzeOpen, setAnalyzeOpen] = useState(false)
  const [analyzeSummary, setAnalyzeSummary] = useState<string | null>(null)
  const [analyzeJobId, setAnalyzeJobId] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [exportOpen, setExportOpen] = useState(false)
  
  // 排序模式
  const [reorderMode, setReorderMode] = useState(false)

  const analyzeJob = useJob(analyzeJobId ?? undefined, 4000)
  const analyzeRunning = Boolean(analyzeJobId)

  useEffect(() => {
    const status = analyzeJob.data?.status
    if (!analyzeJobId || (status !== 'done' && status !== 'failed')) return
    void queryClient.invalidateQueries({ queryKey: ['problems'] })
    setAnalyzeJobId(null)
  }, [analyzeJobId, analyzeJob.data, queryClient])

  const documents = documentsQuery.data ?? []
  const groups = useMemo(() => groupDocuments(documents), [documents])

  useEffect(() => {
    if (!documents.length) {
      if (selectedId) setSelectedId(null)
      return
    }
    if (selectedId && documents.some((document) => document.id === selectedId)) return
    setSelectedId(documents[0].id)
  }, [documents, selectedId])

  useEffect(() => {
    setSelectedProblemId(null)
    setAutoEditProblemId(null)
    setRenameOpen(false)
    setDeleteOpen(false)
    setAnalyzeOpen(false)
    setAnalyzeSummary(null)
    setActionError(null)
  }, [selectedId])

  const selected = documents.find((document) => document.id === selectedId) ?? null
  const problemsQuery = useProblems(
    { documentId: selectedId ?? undefined, status: 'confirmed', size: 100 },
    Boolean(selectedId),
    { refetchInterval: analyzeJobId ? 4000 : false },
  )

  const problems = useMemo(() => {
    const items = [...(problemsQuery.data?.items ?? [])]
    return items.sort((a, b) => {
      const diff = problemRank(a) - problemRank(b)
      if (diff !== 0) return diff
      return a.created_at.localeCompare(b.created_at)
    })
  }, [problemsQuery.data])

  const sections = useMemo(() => {
    const map = new Map<string, ProblemOut[]>()
    for (const problem of problems) {
      const key = problem.section?.trim() || '未分类'
      map.set(key, [...(map.get(key) ?? []), problem])
    }
    return [...map.entries()].map(([section, items]) => ({ section, problems: items }))
  }, [problems])

  const selectedProblem = problems.find((problem) => problem.id === selectedProblemId) ?? null

  const openRename = () => {
    if (!selected) return
    setActionError(null)
    setRenameDraft(prettyName(selected.source_name))
    setRenameOpen(true)
  }

  const submitRename = async () => {
    if (!selected) return
    const name = renameDraft.trim()
    if (!name) return
    setActionError(null)
    try {
      await renameDocument.mutateAsync({ documentId: selected.id, sourceName: name })
      setRenameOpen(false)
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '重命名失败，请重试')
    }
  }

  const openDelete = () => {
    if (!selected) return
    setActionError(null)
    setDeleteOpen(true)
  }

  const confirmDelete = async () => {
    if (!selected) return
    setActionError(null)
    try {
      await deleteDocument.mutateAsync({ documentId: selected.id, deleteProblems: true })
      setDeleteOpen(false)
      setSelectedProblemId(null)
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '删除失败，请重试')
    }
  }

  const openAnalyze = () => {
    if (!selected) return
    setActionError(null)
    setAnalyzeSummary(null)
    setAnalyzeOpen(true)
  }

  const confirmAnalyze = async () => {
    if (!selected) return
    setActionError(null)
    try {
      const result = await analyzeDocument.mutateAsync(selected.id)
      if (result.job_id) setAnalyzeJobId(result.job_id)
      const parts = [`已提交 ${result.queued} 道题`]
      if (result.skipped_manual) parts.push(`跳过 ${result.skipped_manual} 道人工校正题`)
      if (result.skipped_active) parts.push(`跳过 ${result.skipped_active} 道分析中的题`)
      setAnalyzeSummary(
        result.queued ? `${parts.join('，')}。` : '没有可重新生成的题目（均已人工校正或正在分析）。',
      )
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '提交失败，请重试')
    }
  }

  // 移动题目（在同一 section 内上移或下移）
  const moveProblem = async (problemId: string, direction: 'up' | 'down') => {
    // 找到当前题目所在的 section
    const sectionData = sections.find((s) => s.problems.some((p) => p.id === problemId))
    if (!sectionData) return

    const sectionProblems = [...sectionData.problems]
    const index = sectionProblems.findIndex((p) => p.id === problemId)
    if (index === -1) return

    const newIndex = direction === 'up' ? index - 1 : index + 1
    if (newIndex < 0 || newIndex >= sectionProblems.length) return

    // 交换位置
    const temp = sectionProblems[index]
    sectionProblems[index] = sectionProblems[newIndex]
    sectionProblems[newIndex] = temp

    // 重新分配题号（保持原有格式，只改变数字部分）
    const items: ProblemOrderItem[] = sectionProblems.map((p, i) => ({
      id: p.id,
      section: p.section || '',
      number: String(i + 1),
    }))

    try {
      await reorderProblems.mutateAsync({ items })
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '移动失败，请重试')
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1 className="page-title">题库</h1>
          <p className="page-desc">按 科目 → 学段 → 试卷 → 大题 → 题目 浏览、查看 AI 详解并编辑</p>
        </div>
        <div className="page-actions muted" style={{ fontSize: 12 }}>
          共 {documents.length} 份试卷
        </div>
      </div>

      <div className="library-layout">
        <aside
          style={{
            position: 'sticky',
            top: 'var(--space-4)',
            display: 'flex',
            flexDirection: 'column',
            gap: 'var(--space-3)',
            maxHeight: 'calc(100vh - 120px)',
            overflow: 'auto',
          }}
        >
          {documentsQuery.isLoading && <div className="muted" style={{ fontSize: 12 }}>加载中…</div>}
          {!documentsQuery.isLoading && groups.length === 0 && (
            <div className="empty" style={{ padding: 'var(--space-5)' }}>
              <div className="empty-title">暂无试卷</div>
              <div className="empty-hint">先到“上传”导入一份试卷</div>
            </div>
          )}
          {groups.map((group) => (
            <div key={group.subject} className="card" style={{ padding: 'var(--space-3)' }}>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 4 }}>{group.label}</div>
              {group.stages.map((stage) => (
                <div key={stage.stage} style={{ marginTop: 'var(--space-2)' }}>
                  <div
                    className="muted"
                    style={{ fontSize: 11, letterSpacing: '0.08em', margin: '0 0 4px 8px' }}
                  >
                    {stage.label} · {stage.documents.length}
                  </div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                    {stage.documents.map((document) => {
                      const active = document.id === selectedId
                      return (
                        <button
                          key={document.id}
                          type="button"
                          onClick={() => setSelectedId(document.id)}
                          style={{
                            display: 'flex',
                            flexDirection: 'column',
                            gap: 2,
                            width: '100%',
                            textAlign: 'left',
                            padding: '6px 8px',
                            borderRadius: 'var(--radius-sm)',
                            border: '1px solid transparent',
                            background: active ? 'var(--accent-soft)' : 'transparent',
                            color: active ? 'var(--accent-ink)' : 'var(--ink-2)',
                            cursor: 'pointer',
                            fontSize: 12,
                            lineHeight: 1.45,
                          }}
                        >
                          <span
                            style={{
                              overflow: 'hidden',
                              textOverflow: 'ellipsis',
                              whiteSpace: 'nowrap',
                            }}
                            title={prettyName(document.source_name)}
                          >
                            {prettyName(document.source_name)}
                          </span>
                          <span className="muted" style={{ fontSize: 11 }}>
                            {document.page_count} 页 · {document.problem_count} 题
                          </span>
                        </button>
                      )
                    })}
                  </div>
                </div>
              ))}
            </div>
          ))}
        </aside>

        <section style={{ minWidth: 0 }}>
          {!selected && !documentsQuery.isLoading && (
            <div className="empty">
              <div className="empty-title">选择左侧试卷</div>
              <div className="empty-hint">选中试卷后，这里按大题 → 题号展示整卷题目</div>
            </div>
          )}

          {selected && (
            <div className="library-body" style={selectedProblem ? undefined : { gridTemplateColumns: 'minmax(0, 1fr)' }}>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)', minWidth: 0 }}>
                <div className="card" style={{ padding: 'var(--space-4)' }}>
                  <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
                    <span style={{ fontSize: 15, fontWeight: 600 }}>{prettyName(selected.source_name)}</span>
                    <span className="chip chip-static">{SUBJECT_LABEL[selected.subject] ?? selected.subject}</span>
                    <span className="chip chip-static">{STAGE_LABEL[selected.stage] ?? '未标注'}</span>
                    <span className="grow" />
                    <span className="muted" style={{ fontSize: 12 }}>
                      {selected.page_count} 页 · {selected.problem_count} 题
                    </span>
                    {reorderMode ? (
                      <>
                        <Button
                          size="sm"
                          variant="primary"
                          onClick={() => setReorderMode(false)}
                          disabled={reorderProblems.isPending}
                        >
                          {reorderProblems.isPending ? '保存中…' : '完成排序'}
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => {
                            setReorderMode(false)
                            void queryClient.invalidateQueries({ queryKey: ['problems'] })
                          }}
                        >
                          取消
                        </Button>
                      </>
                    ) : (
                      <>
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => setReorderMode(true)}
                          disabled={problems.length < 2}
                        >
                          调整顺序
                        </Button>
                        <Button size="sm" variant="ghost" onClick={openRename}>
                          重命名
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          onClick={() => setExportOpen(true)}
                          disabled={problems.length === 0}
                        >
                          导出 PDF
                        </Button>
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={openAnalyze}
                          disabled={analyzeRunning}
                        >
                          {analyzeRunning ? 'AI 生成中…' : 'AI 重新生成'}
                        </Button>
                        <Button size="sm" variant="danger" onClick={openDelete}>
                          删除整卷
                        </Button>
                      </>
                    )}
                  </div>
                  {reorderMode && (
                    <div style={{ marginTop: 'var(--space-2)', fontSize: 12, color: 'var(--accent)' }}>
                      📌 排序模式：点击题目右侧的 ↑↓ 按钮调整顺序
                    </div>
                  )}
                </div>

                {problemsQuery.isLoading && <div className="muted" style={{ fontSize: 13 }}>加载题目中…</div>}
                {problemsQuery.isError && (
                  <div className="empty">
                    <div className="empty-title">题目加载失败</div>
                    <div className="empty-hint">请确认后端服务正常后刷新重试</div>
                  </div>
                )}
                {!problemsQuery.isLoading && !problemsQuery.isError && problems.length === 0 && (
                  <div className="empty">
                    <div className="empty-title">这份试卷还没有题目</div>
                    <div className="empty-hint">可能是抽取尚未完成，稍后刷新看看</div>
                  </div>
                )}

                {sections.map((section) => (
                  <div key={section.section} className="card" style={{ padding: 'var(--space-3)' }}>
                    <div
                      className="row"
                      style={{ gap: 8, padding: '0 4px 6px', borderBottom: '1px solid var(--line)' }}
                    >
                      <span style={{ fontSize: 13, fontWeight: 600 }}>{section.section}</span>
                      <span className="muted" style={{ fontSize: 11 }}>
                        {section.problems.length} 题
                      </span>
                    </div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 8 }}>
                      {section.problems.map((problem, problemIndex) => {
                        const active = problem.id === selectedProblemId
                        const hasAnalysis = Boolean(parseAnalysis(problem))
                        const imageCount = (problem.images ?? []).length
                        const isFirst = problemIndex === 0
                        const isLast = problemIndex === section.problems.length - 1
                        return (
                          <div
                            key={problem.id}
                            style={{ display: 'flex', alignItems: 'stretch', gap: 4 }}
                          >
                            <button
                              type="button"
                              className="library-problem"
                              data-active={active}
                              onClick={() => !reorderMode && setSelectedProblemId(problem.id)}
                              style={{ flex: 1, cursor: reorderMode ? 'default' : 'pointer' }}
                            >
                              <span
                                className="tag"
                                style={{
                                  background: 'var(--accent-soft)',
                                  color: 'var(--accent-ink)',
                                  flexShrink: 0,
                                  height: 'fit-content',
                                }}
                              >
                                {problemLabel(problem)}
                              </span>
                              <span style={{ flex: 1, minWidth: 0 }}>
                                {/* 中文题型标签（列表项也显示） */}
                                {(() => {
                                  const pt = inferProblemType(problem.section, stemSource(problem))
                                  return pt ? (
                                    <span
                                      style={{
                                        display: 'inline-block',
                                        padding: '0 8px',
                                        borderRadius: 999,
                                        background: 'var(--accent-soft)',
                                        color: 'var(--accent-ink)',
                                        fontSize: 10,
                                        fontWeight: 600,
                                        marginRight: 6,
                                        verticalAlign: 'middle',
                                      }}
                                    >
                                      {pt}
                                    </span>
                                  ) : null
                                })()}
                                <span className="library-problem-title">
                                  {(() => {
                                    const raw = stemSource(problem)
                                    if (!raw) return '（空题干）'
                                    const parsed = parseStem(raw)
                                    // 优先显示 title + body 前 60 字
                                    const previewBody = (parsed.body || raw).replace(/\s+/g, ' ')
                                    const previewText = parsed.title
                                      ? `${parsed.title} · ${previewBody.slice(0, 60)}`
                                      : previewBody
                                    return <Latex value={previewText} mixed />
                                  })()}
                                </span>
                                <span className="muted" style={{ display: 'block', fontSize: 11, marginTop: 2 }}>
                                  {problem.status === 'confirmed' ? '已入库' : '草稿'}
                                  {imageCount > 0 && ` · ${imageCount} 张附图`}
                                  {hasAnalysis && ' · 有 AI 详解'}
                                  {problem.analysis_source === 'manual' && ' · 已人工校正'}
                                  {problem.analysis_status === 'analyzing' && ' · 分析中…'}
                                </span>
                              </span>
                            </button>
                            {reorderMode && (
                              <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                                <button
                                  type="button"
                                  className="btn btn-ghost btn-sm"
                                  style={{ padding: '2px 6px', fontSize: 12 }}
                                  onClick={() => moveProblem(problem.id, 'up')}
                                  disabled={isFirst || reorderProblems.isPending}
                                  title="上移"
                                >
                                  ↑
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-ghost btn-sm"
                                  style={{ padding: '2px 6px', fontSize: 12 }}
                                  onClick={() => moveProblem(problem.id, 'down')}
                                  disabled={isLast || reorderProblems.isPending}
                                  title="下移"
                                >
                                  ↓
                                </button>
                              </div>
                            )}
                            {!reorderMode && (
                              <button
                                type="button"
                                className="btn btn-ghost btn-sm"
                                style={{
                                  padding: '2px 6px',
                                  fontSize: 12,
                                  alignSelf: 'center',
                                  opacity: active ? 1 : 0.6,
                                }}
                                onClick={(e) => {
                                  e.stopPropagation()
                                  setSelectedProblemId(problem.id)
                                  setAutoEditProblemId(problem.id)
                                }}
                                title="直接进入编辑模式"
                              >
                                ✏️
                              </button>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  </div>
                ))}
              </div>

              {selectedProblem && (
                <ProblemDetail
                  key={selectedProblem.id}
                  problem={selectedProblem}
                  allProblems={problems}
                  autoEdit={autoEditProblemId === selectedProblem.id}
                  onClose={() => {
                    setSelectedProblemId(null)
                    setAutoEditProblemId(null)
                  }}
                  onMerged={() => setSelectedProblemId(null)}
                />
              )}
            </div>
          )}
        </section>
      </div>

      <Sheet
        open={renameOpen}
        title="重命名试卷"
        onClose={() => setRenameOpen(false)}
        footer={
          <div className="row" style={{ gap: 8, justifyContent: 'flex-end' }}>
            <Button variant="ghost" onClick={() => setRenameOpen(false)}>
              取消
            </Button>
            <Button
              variant="primary"
              onClick={() => void submitRename()}
              disabled={!renameDraft.trim() || renameDocument.isPending}
            >
              {renameDocument.isPending ? '保存中…' : '保存'}
            </Button>
          </div>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12 }}>
            <span className="muted">试卷名称</span>
            <input
              className="input"
              value={renameDraft}
              onChange={(event) => setRenameDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') void submitRename()
              }}
              autoFocus
              maxLength={200}
            />
          </label>
          <div className="muted" style={{ fontSize: 12 }}>
            仅修改题库中显示的试卷名称，不影响题目内容。
          </div>
          {actionError && <div style={{ color: 'var(--danger)', fontSize: 12 }}>{actionError}</div>}
        </div>
      </Sheet>

      <Sheet
        open={deleteOpen}
        title="删除整卷"
        onClose={() => setDeleteOpen(false)}
        footer={
          <div className="row" style={{ gap: 8, justifyContent: 'flex-end' }}>
            <Button variant="ghost" onClick={() => setDeleteOpen(false)}>
              取消
            </Button>
            <Button
              variant="danger"
              onClick={() => void confirmDelete()}
              disabled={deleteDocument.isPending}
            >
              {deleteDocument.isPending ? '删除中…' : '删除整卷'}
            </Button>
          </div>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)', fontSize: 13 }}>
          <div>
            将删除试卷
            <strong style={{ margin: '0 4px' }}>
              {selected ? prettyName(selected.source_name) : ''}
            </strong>
            以及其中的 {selected?.problem_count ?? 0} 道题目、AI 详解和知识点关联。
          </div>
          <div style={{ color: 'var(--danger)', fontSize: 12 }}>此操作不可恢复。</div>
          {actionError && <div style={{ color: 'var(--danger)', fontSize: 12 }}>{actionError}</div>}
        </div>
      </Sheet>

      <Sheet
        open={analyzeOpen}
        title="整卷重新生成 AI 解答"
        onClose={() => setAnalyzeOpen(false)}
        footer={
          <div className="row" style={{ gap: 8, justifyContent: 'flex-end' }}>
            {analyzeSummary ? (
              <Button variant="primary" onClick={() => setAnalyzeOpen(false)}>
                知道了
              </Button>
            ) : (
              <>
                <Button variant="ghost" onClick={() => setAnalyzeOpen(false)}>
                  取消
                </Button>
                <Button
                  variant="primary"
                  onClick={() => void confirmAnalyze()}
                  disabled={analyzeDocument.isPending || analyzeRunning}
                >
                  {analyzeDocument.isPending ? '提交中…' : '开始重新生成'}
                </Button>
              </>
            )}
          </div>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)', fontSize: 13 }}>
          {analyzeSummary ? (
            <div>{analyzeSummary}</div>
          ) : (
            <>
              <div>
                将对整卷
                <strong style={{ margin: '0 4px' }}>
                  {selected ? prettyName(selected.source_name) : ''}
                </strong>
                重新调用 AI 生成解答。
              </div>
              <div className="muted" style={{ fontSize: 12 }}>
                已人工校正的题目会自动跳过；正在分析中的题目也会跳过，避免重复排队。
              </div>
            </>
          )}
          {actionError && <div style={{ color: 'var(--danger)', fontSize: 12 }}>{actionError}</div>}
        </div>
      </Sheet>

      <Sheet
        open={exportOpen}
        title="导出试卷"
        onClose={() => setExportOpen(false)}
        footer={
          <div className="row" style={{ gap: 8, justifyContent: 'flex-end' }}>
            <Button variant="ghost" onClick={() => setExportOpen(false)}>
              取消
            </Button>
            <Button
              variant="ghost"
              onClick={() => {
                if (!selected) return
                void exportDocument.mutateAsync({
                  documentId: selected.id,
                  format: 'latex',
                  title: prettyName(selected.source_name),
                }).then(() => setExportOpen(false))
              }}
              disabled={exportDocument.isPending}
            >
              {exportDocument.isPending ? '导出中…' : '导出 LaTeX 源码'}
            </Button>
            <Button
              variant="primary"
              onClick={() => {
                if (!selected) return
                void exportDocument.mutateAsync({
                  documentId: selected.id,
                  format: 'pdf',
                  title: prettyName(selected.source_name),
                }).then(() => setExportOpen(false))
              }}
              disabled={exportDocument.isPending || !latexStatus.data?.available}
              title={!latexStatus.data?.available ? '服务器未安装 LaTeX 环境' : undefined}
            >
              {exportDocument.isPending ? '导出中…' : '导出 PDF'}
            </Button>
          </div>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)', fontSize: 13 }}>
          <div>
            将整卷
            <strong style={{ margin: '0 4px' }}>
              {selected ? prettyName(selected.source_name) : ''}
            </strong>
            导出为 LaTeX 格式或 PDF 文件。
          </div>
          {latexStatus.data?.available ? (
            <div className="muted" style={{ fontSize: 12 }}>
              • <strong>PDF</strong>：服务器端渲染，生成格式完美的 PDF 文件<br />
              • <strong>LaTeX 源码</strong>：导出 .tex 文件和配图，可自行编辑
            </div>
          ) : (
            <div style={{ fontSize: 12, color: 'var(--warning)', background: 'var(--warning-soft)', padding: '8px 12px', borderRadius: 'var(--radius-sm)' }}>
              ⚠️ 服务器未安装 LaTeX 环境，仅支持导出 LaTeX 源码。
              {latexStatus.data?.error && <div style={{ marginTop: 4, opacity: 0.8 }}>{latexStatus.data.error}</div>}
            </div>
          )}
          <div className="muted" style={{ fontSize: 12 }}>
            共 {problems.length} 道题目，{problems.filter(p => (p.images?.length ?? 0) > 0).length} 道有配图
          </div>
          {actionError && <div style={{ color: 'var(--danger)', fontSize: 12 }}>{actionError}</div>}
        </div>
      </Sheet>
    </div>
  )
}
