/**
 * 上传资料页面（简化版）
 * 
 * 管理员整卷入库流程：
 * 1. 上传试卷 PDF
 * 2. AI 自动识别科目和提取题目
 * 3. 预览确认（可补充配图）
 * 4. 整卷入库并深度分析（非错题）
 */

import { useEffect, useMemo, useRef, useState } from 'react'
import type { ChangeEvent, DragEvent } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { Meter } from '../ui/Meter'
import {
  useIngest,
  useIngestJob,
  useIngestPreview,
  useIngestConfirm,
  useIngestCancel,
  useIngestJobs,
  useIngestLogs,
} from '../api/queries/ingest'
import type { IngestPreviewProblem } from '../api/queries/ingest'
import { ApiError } from '../api/client'
import { ProblemExtractor } from '../components/upload/ProblemExtractor'

type Pending = { file: File; key: string }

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
      <div className="muted" style={{ fontSize: 12 }}>
        {label}
      </div>
      <div style={{ fontSize: 20, fontWeight: 700 }}>{value}</div>
    </div>
  )
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

function formatTime(isoString: string) {
  return new Date(isoString).toLocaleString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export default function Upload() {
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const fileInputRef = useRef<HTMLInputElement>(null)
  
  // 状态
  const [pending, setPending] = useState<Pending[]>([])
  const [dragging, setDragging] = useState(false)
  // 支持旧的 URL 参数 `?selective=xxx` 和新的 `?ingest=xxx`
  const [ingestJobId, setIngestJobId] = useState<string | null>(
    params.get('ingest') || params.get('selective') || null
  )
  const [importJobId, setImportJobId] = useState<string | null>(null)
  const [ingestResult, setIngestResult] = useState<{
    importedCount: number
    analysisCount: number
  } | null>(null)

  // API hooks（新 Ingest API）
  const ingest = useIngest()
  const ingestConfirm = useIngestConfirm()
  const ingestCancel = useIngestCancel()
  const ingestJobs = useIngestJobs()
  
  // 轮询任务状态
  const ingestJob = useIngestJob(ingestJobId || undefined)
  const importJob = useIngestJob(importJobId || undefined)
  
  // 获取预览数据（只要有 jobId 就查，后端会根据 status 判断是否可预览）
  const ingestPreview = useIngestPreview(ingestJobId || undefined)
  
  // 计算状态
  const ingestJobRunning = ingestJob.data?.status === 'running' || ingestJob.data?.status === 'queued'
  const importJobRunning = importJob.data?.status === 'running' || importJob.data?.status === 'queued'
  const extractedResult = ingestPreview.data ? {
    page_images: ingestPreview.data.page_images,
    problems: ingestPreview.data.problems,
    source_name: ingestPreview.data.source_name,
  } : null
  const isBusy = ingest.isPending || ingestConfirm.isPending || ingestJobRunning || importJobRunning

  // 日志（任务运行时获取）
  const extractLogs = useIngestLogs(ingestJobId || undefined, ingestJobRunning)
  const importLogs = useIngestLogs(importJobId || undefined, importJobRunning)
  const logsEndRef = useRef<HTMLDivElement>(null)

  // 自动滚动日志到底部
  useEffect(() => {
    logsEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [extractLogs.data?.logs, importLogs.data?.logs])

  // 监听导入任务完成
  useEffect(() => {
    if (importJobId && importJob.data?.status === 'done') {
      setIngestResult({
        importedCount: importJob.data.problem_count || 0,
        analysisCount: importJob.data.problem_count || 0,
      })
      setImportJobId(null)
    }
  }, [importJobId, importJob.data])

  // 任务已不存在（如清库后遗留的 URL 参数）时清除，避免一直轮询 404
  useEffect(() => {
    if (ingestJobId && ingestJob.error instanceof ApiError && ingestJob.error.status === 404) {
      setIngestJobId(null)
      setParams({})
    }
  }, [ingestJobId, ingestJob.error, setParams])

  // 文件处理
  const onFileChange = (event: ChangeEvent<HTMLInputElement>) => {
    const files = event.target.files
    if (!files?.length || isBusy) return
    addFiles(Array.from(files))
    event.target.value = ''
  }

  const onDrop = (event: DragEvent<HTMLLabelElement>) => {
    event.preventDefault()
    setDragging(false)
    if (isBusy) return
    const files = Array.from(event.dataTransfer.files)
    addFiles(files)
  }

  const addFiles = (files: File[]) => {
    const accepted = files.filter(
      (f) => f.type === 'application/pdf' || f.type.startsWith('image/')
    )
    setPending((prev) => [
      ...prev,
      ...accepted.map((file) => ({ file, key: `${Date.now()}-${Math.random()}` })),
    ])
  }

  const removeFile = (key: string) => {
    setPending((prev) => prev.filter((item) => item.key !== key))
  }

  const totalSize = useMemo(
    () => pending.reduce((sum, item) => sum + item.file.size, 0),
    [pending]
  )

  // 开始上传
  const startUpload = () => {
    if (!pending.length || isBusy) return
    
    // 只支持单文件上传
    const file = pending[0].file
    ingest.mutate(
      { file, mode: 'full' },  // mode=full 表示整卷入库，后端自动识别科目
      {
        onSuccess: (result) => {
          setIngestJobId(result.job_id)
          setPending([])
          setParams({ ingest: result.job_id })
        },
      }
    )
  }

  // 确认选择
  const handleSelectiveConfirm = (
    figures: Record<string, string[]>,
    problems: IngestPreviewProblem[],
    absorbedKeys: string[],
  ) => {
    if (!ingestJobId || !extractedResult) return
    ingestConfirm.mutate(
      {
        jobId: ingestJobId,
        request: {
          problems,
          figures,
          absorbed_numbers: absorbedKeys,
          selected_as_wrong: [],  // mode=full 时为空
        },
      },
      {
        onSuccess: (result) => {
          // 如果有 analysis_job_id，跟踪它的进度
          if (result.analysis_job_id) {
            setImportJobId(result.analysis_job_id)
          } else {
            // 没有分析任务时直接显示结果
            setIngestResult({
              importedCount: result.imported_count,
              analysisCount: result.imported_count,
            })
          }
          setIngestJobId(null)
        },
      }
    )
  }

  // 取消
  const handleSelectiveCancel = () => {
    if (ingestJobId && ingestJobRunning) {
      ingestCancel.mutate(ingestJobId)
    }
    setIngestJobId(null)
    setParams({})
    ingest.reset()
  }

  // 重置
  const reset = () => {
    setPending([])
    setIngestJobId(null)
    setImportJobId(null)
    setIngestResult(null)
    setParams({})
    ingest.reset()
    ingestConfirm.reset()
  }

  // 获取最近任务
  const recentJobs = useMemo(() => {
    return (ingestJobs.data || [])
      .filter(job => job.kind === 'ingest' && (job.status === 'review' || job.status === 'done'))
      .slice(0, 5)
  }, [ingestJobs.data])

  // ========== 渲染 ==========

  // 从 Jobs 页面带 ?ingest=xxx 跳转过来：预览还在加载中
  if (ingestJobId && !ingestPreview.data && ingestPreview.isLoading) {
    return (
      <div className="page">
        <Card title="📋 加载校对预览...">
          <div className="stack" style={{ gap: 'var(--space-3)' }}>
            <div className="muted">正在从后端加载 AI 提取的题目，请稍候...</div>
            <Meter value={ingestJob.data?.progress || 0} />
          </div>
        </Card>
      </div>
    )
  }

  // 预览加载失败（任务不存在 / 状态不对 / 后端报错）
  if (ingestJobId && !ingestPreview.data && ingestPreview.error) {
    const errMsg = ingestPreview.error instanceof Error
      ? ingestPreview.error.message
      : '未知错误'
    return (
      <div className="page">
        <Card title="⚠️ 无法打开校对台">
          <div className="stack" style={{ gap: 'var(--space-3)' }}>
            <div
              style={{
                padding: '12px 16px',
                background: 'var(--danger-soft)',
                border: '1px solid var(--danger)',
                borderRadius: 'var(--radius-sm)',
                color: 'var(--danger)',
                fontSize: 13,
              }}
            >
              {errMsg}
            </div>
            <div className="muted" style={{ fontSize: 12 }}>
              可能原因：任务已被取消 / 已完成入库 / 尚未完成题目提取。请到
              「任务队列」确认状态。
            </div>
            <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
              <Button variant="ghost" onClick={() => navigate('/jobs')}>
                前往任务队列
              </Button>
              <Button variant="ghost" onClick={reset}>
                返回上传
              </Button>
            </div>
          </div>
        </Card>
      </div>
    )
  }

  // 题目选择界面（全屏）
  if (ingestJobId && extractedResult) {
    return (
      <div style={{ height: '100vh', display: 'flex', flexDirection: 'column' }}>
        <ProblemExtractor
          pageImages={extractedResult.page_images}
          problems={extractedResult.problems}
          sourceName={extractedResult.source_name}
          jobId={ingestJobId}
          onConfirm={handleSelectiveConfirm}
          onCancel={handleSelectiveCancel}
          isImporting={ingestConfirm.isPending}
        />
      </div>
    )
  }

  return (
    <div className="page">
      {/* 正在提取题目 */}
      {ingestJobId && ingestJobRunning && (
        <Card title="📄 正在提取题目...">
          <div className="stack" style={{ gap: 'var(--space-3)' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
              <div style={{ flex: 1 }}>
                <div style={{ fontSize: 16, fontWeight: 500, marginBottom: 4 }}>
                  {ingestJob.data?.source_name || '处理中'}
                </div>
                <div className="muted" style={{ fontSize: 13 }}>
                  {ingestJob.data?.stage === 'extract' && '正在识别科目和提取题目...'}
                  {ingestJob.data?.stage === 'ocr' && '正在识别文档内容...'}
                  {ingestJob.data?.stage === 'parse' && '正在解析题目结构...'}
                </div>
              </div>
              <div style={{ textAlign: 'right' }}>
                <div style={{ fontSize: 24, fontWeight: 700 }}>
                  {Math.round((ingestJob.data?.progress || 0) * 100)}%
                </div>
              </div>
            </div>
            <Meter value={ingestJob.data?.progress || 0} />
            
            {/* 日志显示 */}
            {extractLogs.data?.logs && extractLogs.data.logs.length > 0 && (
              <div
                style={{
                  maxHeight: 160,
                  overflow: 'auto',
                  background: 'var(--surface-2)',
                  borderRadius: 'var(--radius-sm)',
                  padding: 'var(--space-2)',
                  fontSize: 12,
                  fontFamily: 'var(--font-mono)',
                }}
              >
                {extractLogs.data.logs.map((log, i) => (
                  <div
                    key={i}
                    style={{
                      color: log.level === 'error' ? 'var(--red)' : log.level === 'warn' ? 'var(--orange)' : 'var(--fg-2)',
                      marginBottom: 2,
                    }}
                  >
                    {log.message}
                  </div>
                ))}
                <div ref={logsEndRef} />
              </div>
            )}
            
            <Button variant="ghost" onClick={handleSelectiveCancel}>
              取消
            </Button>
          </div>
        </Card>
      )}

      {/* 正在导入 */}
      {importJobId && importJobRunning && (
        <Card title="📥 正在整卷入库...">
          <div className="stack" style={{ gap: 'var(--space-3)' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
              <div style={{ flex: 1 }}>
                <div style={{ fontSize: 16, fontWeight: 500, marginBottom: 4 }}>
                  {importJob.data?.source_name || '导入中'}
                </div>
                <div className="muted" style={{ fontSize: 13 }}>
                  正在整卷入库并进行深度分析...
                </div>
              </div>
              <div style={{ textAlign: 'right' }}>
                <div style={{ fontSize: 24, fontWeight: 700 }}>
                  {Math.round((importJob.data?.progress || 0) * 100)}%
                </div>
              </div>
            </div>
            <Meter value={importJob.data?.progress || 0} />
            
            {/* 日志显示 */}
            {importLogs.data?.logs && importLogs.data.logs.length > 0 && (
              <div
                style={{
                  maxHeight: 160,
                  overflow: 'auto',
                  background: 'var(--surface-2)',
                  borderRadius: 'var(--radius-sm)',
                  padding: 'var(--space-2)',
                  fontSize: 12,
                  fontFamily: 'var(--font-mono)',
                }}
              >
                {importLogs.data.logs.map((log, i) => (
                  <div
                    key={i}
                    style={{
                      color: log.level === 'error' ? 'var(--red)' : log.level === 'warn' ? 'var(--orange)' : 'var(--fg-2)',
                      marginBottom: 2,
                    }}
                  >
                    {log.message}
                  </div>
                ))}
                <div ref={logsEndRef} />
              </div>
            )}
          </div>
        </Card>
      )}

      {/* 导入完成 */}
      {ingestResult && (
        <Card title="✅ 入库完成">
          <div className="stack" style={{ gap: 'var(--space-3)' }}>
            <div className="row-wrap" style={{ gap: 'var(--space-3)' }}>
              <Stat label="入库题目" value={ingestResult.importedCount} />
              <Stat label="深度分析" value={ingestResult.analysisCount} />
            </div>
            <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
              <Button onClick={() => navigate('/library')}>
                查看题库
              </Button>
              <Button variant="ghost" onClick={reset}>
                继续上传
              </Button>
            </div>
          </div>
        </Card>
      )}

      {/* 常规上传界面 */}
      {!ingestJobId && !importJobId && !ingestResult && (
        <>
          <div className="page-head">
            <div>
              <h1 className="page-title">📤 上传资料</h1>
              <p className="page-desc">上传试卷 PDF，整卷入库并逐题生成 AI 详细解答。</p>
            </div>
          </div>

          <Card title="上传试卷">
            <div className="stack">
              <div
                style={{
                  padding: '10px 14px',
                  background: 'var(--accent-soft)',
                  borderRadius: 'var(--radius-sm)',
                  fontSize: 13,
                }}
              >
                🎯 上传试卷 PDF 后，AI 会自动识别科目并提取全部题目。确认后整卷入库（不标记为错题），并为每道题生成深度分析（解题步骤、思路、知识点、易错点等）。
              </div>

              <label
                className="empty"
                onDragOver={(event) => {
                  event.preventDefault()
                  setDragging(true)
                }}
                onDragLeave={() => setDragging(false)}
                onDrop={onDrop}
                style={{
                  display: 'block',
                  cursor: isBusy ? 'not-allowed' : 'pointer',
                  borderColor: dragging ? 'var(--accent)' : undefined,
                  background: dragging ? 'var(--accent-soft)' : undefined,
                  opacity: isBusy ? 0.55 : 1,
                }}
              >
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".pdf,.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff"
                  style={{ display: 'none' }}
                  onChange={onFileChange}
                  disabled={isBusy}
                />
                <div className="empty-title">
                  {dragging ? '松手上传' : '点击或拖拽上传试卷'}
                </div>
                <div className="empty-hint">支持 PDF、PNG、JPG 格式</div>
              </label>

              {pending.length > 0 && (
                <div
                  style={{
                    display: 'flex',
                    flexWrap: 'wrap',
                    gap: 'var(--space-2)',
                  }}
                >
                  {pending.map((item) => (
                    <div
                      key={item.key}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: 'var(--space-2)',
                        padding: 'var(--space-2) var(--space-3)',
                        background: 'var(--surface-2)',
                        borderRadius: 'var(--radius-sm)',
                        fontSize: 13,
                      }}
                    >
                      <span style={{ maxWidth: 200, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {item.file.name}
                      </span>
                      <span className="muted">({formatFileSize(item.file.size)})</span>
                      <button
                        onClick={() => removeFile(item.key)}
                        disabled={isBusy}
                        style={{
                          background: 'none',
                          border: 'none',
                          cursor: 'pointer',
                          color: 'var(--ink-3)',
                          fontSize: 16,
                          lineHeight: 1,
                        }}
                      >
                        ×
                      </button>
                    </div>
                  ))}
                </div>
              )}

              <div className="row-wrap" style={{ gap: 8 }}>
                <Button variant="primary" onClick={startUpload} disabled={!pending.length || isBusy}>
                  {isBusy ? '处理中…' : '开始提取'}
                </Button>
                <Button variant="ghost" onClick={reset} disabled={isBusy || !pending.length}>
                  清空
                </Button>
                {pending.length > 0 && (
                  <span className="muted" style={{ fontSize: 12 }}>
                    共 {pending.length} 个文件 · {formatFileSize(totalSize)}
                  </span>
                )}
              </div>

              {ingest.isError && (
                <div style={{ color: 'var(--danger)', fontSize: 13 }}>
                  上传失败：{ingest.error.message}
                </div>
              )}
            </div>
          </Card>

          {/* 最近上传 */}
          {recentJobs.length > 0 && (
            <Card title="最近上传" subtitle="点击继续处理未完成的任务">
              <div className="stack" style={{ gap: 'var(--space-2)' }}>
                {recentJobs.map((job) => (
                  <div
                    key={job.id}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 'var(--space-3)',
                      padding: 'var(--space-2) var(--space-3)',
                      background: 'var(--surface-2)',
                      borderRadius: 'var(--radius-sm)',
                      cursor: job.status === 'review' ? 'pointer' : 'default',
                    }}
                    onClick={() => {
                      if (job.status === 'review') {
                        setIngestJobId(job.id)
                        setParams({ ingest: job.id })
                      }
                    }}
                  >
                    <div style={{ flex: 1 }}>
                      <div style={{ fontSize: 13, fontWeight: 500 }}>{job.source_name}</div>
                      <div className="muted" style={{ fontSize: 11 }}>
                        {formatTime(job.created_at)}
                      </div>
                    </div>
                    <div>
                      {job.status === 'review' && (
                        <span style={{ color: 'var(--green)', fontSize: 12 }}>点击整卷入库 →</span>
                      )}
                      {job.status === 'running' && (
                        <span style={{ color: 'var(--accent)', fontSize: 12 }}>处理中...</span>
                      )}
                      {job.status === 'failed' && (
                        <span style={{ color: 'var(--danger)', fontSize: 12 }}>失败</span>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            </Card>
          )}
        </>
      )}
    </div>
  )
}
