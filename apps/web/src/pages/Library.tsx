import { useEffect, useMemo, useState } from 'react'
import { mediaUrl } from '../api/client'
import { useDocuments } from '../api/queries/documents'
import type { DocumentListItem } from '../api/queries/documents'
import { useProblems } from '../api/queries/problems'
import type { ProblemOut } from '../api/queries/problems'
import Latex from '../components/common/Latex'

const SUBJECT_ORDER = ['math', 'physics', 'chemistry']
const SUBJECT_LABEL: Record<string, string> = {
  math: '数学',
  physics: '物理',
  chemistry: '化学',
}

const STAGES = [
  { value: 'primary', label: '小学' },
  { value: 'junior', label: '初中' },
  { value: 'senior', label: '高中' },
  { value: 'unknown', label: '未标注' },
]
const STAGE_LABEL: Record<string, string> = Object.fromEntries(
  STAGES.map((item) => [item.value, item.label]),
)

type StageGroup = { stage: string; label: string; documents: DocumentListItem[] }
type SubjectGroup = { subject: string; label: string; stages: StageGroup[] }

/** 上传文件名常带附件前缀（uuid_...），展示时去掉。 */
function prettyName(name: string): string {
  return name.replace(/^(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_)+/i, '')
}

/** 从题干里取印刷题号，用于按 1、2、3… 排列。 */
function questionNumber(stem: string): number | null {
  const match = stem.match(/\\textbf\{\s*(\d+)\s*[.．、]/) ?? stem.match(/^\s*(\d+)\s*[.．、]/)
  return match ? Number(match[1]) : null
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

function ProblemCard({ problem }: { problem: ProblemOut }) {
  const number = questionNumber(problem.stem_latex)
  const stem = problem.stem_latex || problem.stem_text || ''
  const images = problem.images ?? []

  return (
    <article className="card">
      <div
        className="card-head"
        style={{ padding: 'var(--space-3) var(--space-4)', gap: 8, flexWrap: 'wrap' }}
      >
        <span className="tag" style={{ background: 'var(--accent-soft)', color: 'var(--accent-ink)' }}>
          {number === null ? '题目' : `第 ${number} 题`}
        </span>
        {images.length > 0 && (
          <span className="muted" style={{ fontSize: 11 }}>
            {images.length} 张附图
          </span>
        )}
        <span className="grow" />
        <span className="muted" style={{ fontSize: 11 }}>
          {problem.status === 'confirmed' ? '已入库' : '草稿'}
        </span>
      </div>
      <div className="card-body" style={{ padding: 'var(--space-4)', display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
        <Latex value={stem} block mixed className="library-stem" />
        {images.length > 0 && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--space-3)' }}>
            {images.map((image) => (
              <figure key={image.id} style={{ margin: 0, display: 'flex', flexDirection: 'column', gap: 6 }}>
                <a href={mediaUrl(image.image_path)} target="_blank" rel="noreferrer">
                  <img
                    src={mediaUrl(image.image_path)}
                    alt={image.caption || '题目附图'}
                    loading="lazy"
                    style={{
                      maxWidth: 'min(100%, 380px)',
                      maxHeight: 320,
                      objectFit: 'contain',
                      background: '#fff',
                      border: '1px solid var(--line)',
                      borderRadius: 'var(--radius-sm)',
                    }}
                  />
                </a>
                <figcaption className="muted" style={{ fontSize: 11 }}>
                  {image.caption || '附图'}
                </figcaption>
              </figure>
            ))}
          </div>
        )}
      </div>
    </article>
  )
}

export default function Library() {
  const documentsQuery = useDocuments()
  const [selectedId, setSelectedId] = useState<string | null>(null)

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

  const selected = documents.find((document) => document.id === selectedId) ?? null
  const problemsQuery = useProblems({ documentId: selectedId ?? undefined, status: 'all', size: 100 }, Boolean(selectedId))

  const problems = useMemo(() => {
    const items = [...(problemsQuery.data?.items ?? [])]
    return items.sort((a, b) => {
      const na = questionNumber(a.stem_latex)
      const nb = questionNumber(b.stem_latex)
      if (na !== null && nb !== null) return na - nb
      if (na !== null) return -1
      if (nb !== null) return 1
      return a.created_at.localeCompare(b.created_at)
    })
  }, [problemsQuery.data])

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1 className="page-title">题库</h1>
          <p className="page-desc">按 科目 → 学段 → 试卷 浏览已收录的题目</p>
        </div>
        <div className="page-actions muted" style={{ fontSize: 12 }}>
          共 {documents.length} 份试卷
        </div>
      </div>

      <div
        style={{
          display: 'grid',
          gridTemplateColumns: '260px minmax(0, 1fr)',
          gap: 'var(--space-4)',
          alignItems: 'start',
        }}
      >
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

        <section style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)', minWidth: 0 }}>
          {!selected && !documentsQuery.isLoading && (
            <div className="empty">
              <div className="empty-title">选择左侧试卷</div>
              <div className="empty-hint">选中试卷后，这里按题号逐题展示 LaTeX 题干与关联图形</div>
            </div>
          )}
          {selected && (
            <>
              <div className="card" style={{ padding: 'var(--space-4)' }}>
                <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
                  <span style={{ fontSize: 15, fontWeight: 600 }}>{prettyName(selected.source_name)}</span>
                  <span className="chip chip-static">{SUBJECT_LABEL[selected.subject] ?? selected.subject}</span>
                  <span className="chip chip-static">{STAGE_LABEL[selected.stage] ?? '未标注'}</span>
                  <span className="grow" />
                  <span className="muted" style={{ fontSize: 12 }}>
                    {selected.page_count} 页 · {selected.problem_count} 题
                  </span>
                </div>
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
              {problems.map((problem) => (
                <ProblemCard key={problem.id} problem={problem} />
              ))}
            </>
          )}
        </section>
      </div>
    </div>
  )
}
