import { useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { Chip } from '../ui/Chip'
import { Meter } from '../ui/Meter'
import { useImportExam } from '../api/queries/exam'
import { useJob } from '../api/queries/documents'
import type { JobOut } from '../api/queries/documents'
import { STAGE_LABELS } from '../api/queries/console'

const SUBJECTS = [
  { value: 'math', label: '数学' },
  { value: 'physics', label: '物理' },
  { value: 'chemistry', label: '化学' },
]

const ACCEPT = '.pdf,.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff'

const STATUS_LABEL: Record<JobOut['status'], string> = {
  queued: '排队中',
  running: '处理中',
  done: '已完成',
  failed: '失败',
}

type Pending = { key: string; file: File }

type GradingSummary = {
  page_count: number
  matched: number
  right: number
  wrong: number
  partial: number
  unknown: number
  unmatched_numbers?: string[]
  saved_pages?: string[]
}

function FileField({
  title,
  desc,
  files,
  onAdd,
  onRemove,
  disabled,
}: {
  title: string
  desc: string
  files: Pending[]
  onAdd: (files: File[]) => void
  onRemove: (key: string) => void
  disabled?: boolean
}) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)

  const push = (list: FileList | File[] | null) => {
    if (!list || disabled) return
    const picked = Array.from(list)
    if (picked.length) onAdd(picked)
  }

  return (
    <div>
      <div className="row" style={{ gap: 8, marginBottom: 8 }}>
        <strong style={{ fontSize: 14 }}>{title}</strong>
        <span className="muted" style={{ fontSize: 12 }}>{desc}</span>
      </div>
      <label
        onDragOver={(event) => {
          if (disabled) return
          event.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault()
          setDragging(false)
          push(event.dataTransfer.files)
        }}
        style={{
          display: 'block',
          padding: 'var(--space-5)',
          border: `1px dashed ${dragging ? 'var(--accent)' : 'var(--line-strong)'}`,
          borderRadius: 'var(--radius-sm)',
          background: dragging ? 'var(--accent-soft)' : 'var(--surface)',
          textAlign: 'center',
          cursor: disabled ? 'not-allowed' : 'pointer',
          opacity: disabled ? 0.55 : 1,
        }}
      >
        <input
          ref={inputRef}
          type="file"
          accept={ACCEPT}
          multiple
          hidden
          disabled={disabled}
          onChange={(event) => {
            push(event.target.files)
            event.target.value = ''
          }}
        />
        <div style={{ fontWeight: 600 }}>点击选择或拖入文件</div>
        <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
          支持 PDF 与图片，可多选
        </div>
      </label>

      {files.length > 0 && (
        <div className="stack" style={{ marginTop: 8, gap: 6 }}>
          {files.map((item) => (
            <div
              key={item.key}
              className="row"
              style={{
                gap: 8,
                padding: '6px 10px',
                background: 'var(--surface-3)',
                borderRadius: 'var(--radius-sm)',
              }}
            >
              <span style={{ fontSize: 13, wordBreak: 'break-all' }}>{item.file.name}</span>
              <span className="grow" />
              <span className="muted mono" style={{ fontSize: 11 }}>
                {(item.file.size / 1024).toFixed(0)} KB
              </span>
              <Button
                size="sm"
                variant="ghost"
                disabled={disabled}
                onClick={() => onRemove(item.key)}
              >
                移除
              </Button>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function Stat({ label, value }: { label: string; value: number | string }) {
  return (
    <div
      style={{
        padding: 'var(--space-3)',
        background: 'var(--surface-3)',
        borderRadius: 'var(--radius-sm)',
        minWidth: 92,
      }}
    >
      <div className="muted" style={{ fontSize: 12 }}>{label}</div>
      <div style={{ fontSize: 20, fontWeight: 700 }}>{value}</div>
    </div>
  )
}

export default function ExamUpload() {
  const [paper, setPaper] = useState<Pending[]>([])
  const [answers, setAnswers] = useState<Pending[]>([])
  const [subject, setSubject] = useState('math')
  const [skipSolutions, setSkipSolutions] = useState(false)
  const [created, setCreated] = useState<{ documentId: string; jobId: string } | null>(null)

  const importExam = useImportExam()
  const job = useJob(created?.jobId)
  const jobData = job.data
  const busy =
    importExam.isPending ||
    jobData?.status === 'queued' ||
    jobData?.status === 'running'

  const detail = jobData?.detail ?? {}
  const grading = (detail.grading ?? null) as GradingSummary | null
  const problemCount = Number(detail.problem_count ?? 0)
  const figureCount = Number(detail.figure_count ?? 0)
  const answerCount = Number(detail.answers ?? 0)

  const totalSize = useMemo(
    () =>
      [...paper, ...answers].reduce((sum, item) => sum + item.file.size, 0) /
      1024 /
      1024,
    [paper, answers],
  )

  const addFiles = (setter: typeof setPaper) => (files: File[]) =>
    setter((prev) => [
      ...prev,
      ...files.map((file) => ({
        key: `${file.name}-${file.size}-${file.lastModified}-${Math.random().toString(36).slice(2, 8)}`,
        file,
      })),
    ])

  const start = () => {
    if (!paper.length || busy) return
    importExam.mutate(
      {
        paperFiles: paper.map((item) => item.file),
        answerFiles: skipSolutions ? [] : answers.map((item) => item.file),
        subject,
        skipSolutions,
      },
      {
        onSuccess: (result) => {
          setCreated({ documentId: result.document_id, jobId: result.job_id })
          setPaper([])
          setAnswers([])
        },
      },
    )
  }

  const reset = () => {
    if (busy) return
    setPaper([])
    setAnswers([])
    setCreated(null)
    importExam.reset()
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1 className="page-title">试卷 + 答题卡</h1>
          <p className="page-desc">
            独立通道：分别上传试卷与答题卡。试卷结构化入库并生成标准答案，答题卡按题号判分并写入错题本。
          </p>
        </div>
        <div className="page-actions">
          <Link to="/library" className="btn btn-secondary">
            题库
          </Link>
          <Link to="/upload" className="btn btn-secondary">
            作业上传
          </Link>
        </div>
      </div>

      <Card title="上传" subtitle="同一次提交视为同一套试卷">
        <div className="stack">
          <div className="row-wrap" style={{ gap: 8 }}>
            <span className="muted" style={{ fontSize: 12 }}>科目</span>
            {SUBJECTS.map((item) => (
              <Chip
                key={item.value}
                active={subject === item.value}
                onClick={() => !busy && setSubject(item.value)}
              >
                {item.label}
              </Chip>
            ))}
            <span className="grow" />
            <Chip
              active={skipSolutions}
              onClick={() => {
                if (busy) return
                const next = !skipSolutions
                setSkipSolutions(next)
                if (next) setAnswers([])
              }}
            >
              仅提取试卷（不判分）
            </Chip>
          </div>

          <div style={{ display: 'flex', gap: 'var(--space-4)', flexWrap: 'wrap' }}>
            <div className="grow" style={{ minWidth: 260 }}>
              <FileField
                title="试卷（必填）"
                desc="去掉手写，逐题提取 LaTeX 与图形"
                files={paper}
                onAdd={addFiles(setPaper)}
                onRemove={(key) => setPaper((prev) => prev.filter((item) => item.key !== key))}
                disabled={busy}
              />
            </div>
            <div className="grow" style={{ minWidth: 260 }}>
              <FileField
                title="答题卡（选填）"
                desc={skipSolutions ? '已关闭判分' : '识别手写并逐题判分'}
                files={answers}
                onAdd={addFiles(setAnswers)}
                onRemove={(key) =>
                  setAnswers((prev) => prev.filter((item) => item.key !== key))
                }
                disabled={busy || skipSolutions}
              />
            </div>
          </div>

          <div className="row-wrap" style={{ gap: 8 }}>
            <Button onClick={start} disabled={!paper.length || busy}>
              {busy ? '处理中…' : '开始处理'}
            </Button>
            <Button variant="ghost" onClick={reset} disabled={busy}>
              清空
            </Button>
            <span className="grow" />
            <span className="muted" style={{ fontSize: 12 }}>
              试卷 {paper.length} 个 · 答题卡 {skipSolutions ? 0 : answers.length} 个 ·{' '}
              {totalSize.toFixed(1)} MB
            </span>
          </div>

          {importExam.isError && (
            <div style={{ color: 'var(--danger)', fontSize: 13 }}>
              提交失败：{importExam.error.message}
            </div>
          )}
        </div>
      </Card>

      {created && (
        <Card title="处理进度" subtitle={`文档 ${created.documentId.slice(0, 8)}…`}>
          {job.isError ? (
            <div className="empty">
              <div className="empty-title">进度读取失败</div>
              <div>{job.error.message}</div>
            </div>
          ) : !jobData ? (
            <div className="muted">正在排队…</div>
          ) : (
            <div className="stack">
              <div className="row" style={{ gap: 8 }}>
                <span className="tag" style={{ background: 'var(--surface-3)', color: 'var(--ink-2)' }}>
                  {STATUS_LABEL[jobData.status]}
                </span>
                <span className="muted" style={{ fontSize: 12 }}>
                  阶段：{STAGE_LABELS[jobData.stage]}
                </span>
                <span className="grow" />
                <span className="muted mono" style={{ fontSize: 12 }}>
                  {Math.round((jobData.progress ?? 0) * 100)}%
                </span>
              </div>
              <div>
                <Meter value={jobData.progress ?? 0} showValue={false} />
              </div>

              {jobData.status === 'failed' && (
                <div className="empty">
                  <div className="empty-title">处理失败</div>
                  <div>{jobData.error || '未知错误'}</div>
                  <div className="empty-hint">
                    常见原因：未配置可用的 AI Key（设置页），或文件无法解析。
                  </div>
                </div>
              )}

              {jobData.status === 'done' && (
                <>
                  <div className="row-wrap" style={{ gap: 8 }}>
                    <Stat label="页数" value={Number(detail.page_count ?? 0)} />
                    <Stat label="题目" value={problemCount} />
                    <Stat label="图形" value={figureCount} />
                    <Stat label="标准答案" value={answerCount} />
                  </div>

                  {grading && (
                    <>
                      <div className="row-wrap" style={{ gap: 8 }}>
                        <Stat label="匹配作答" value={grading.matched} />
                        <Stat label="对" value={grading.right} />
                        <Stat label="错" value={grading.wrong} />
                        <Stat label="部分对" value={grading.partial} />
                        <Stat label="无法判断" value={grading.unknown} />
                      </div>
                      {grading.unmatched_numbers?.length ? (
                        <div className="muted" style={{ fontSize: 12 }}>
                          未匹配到试卷题号：{grading.unmatched_numbers.join('、')}
                        </div>
                      ) : null}
                    </>
                  )}

                  <div className="row-wrap" style={{ gap: 8 }}>
                    <Link to="/library" className="btn btn-primary btn-sm">
                      去题库查看
                    </Link>
                    <Link
                      to={`/console/${created.documentId}`}
                      className="btn btn-secondary btn-sm"
                    >
                      打开校对台
                    </Link>
                    <Link to="/problems" className="btn btn-secondary btn-sm">
                      错题本
                    </Link>
                  </div>
                </>
              )}
            </div>
          )}
        </Card>
      )}
    </div>
  )
}
