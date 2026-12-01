/**
 * 任务队列管理页面
 * 显示所有任务的状态，支持取消/停止任务
 */

import { useState, useRef, useEffect } from 'react'
import { Link } from 'react-router-dom'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { Chip } from '../ui/Chip'
import { Sheet } from '../ui/Sheet'
import { Meter } from '../ui/Meter'
import { DeleteJobDialog } from '../components/DeleteJobDialog'
import { useJobAiUsageRequests } from '../api/queries/aiUsage'
import {
  useExamJobs,
  useExamJobLogs,
  useCancelExamJob,
  useQueueStatus,
} from '../api/queries/exam'
import {
  useSelectiveJobs,
  useCancelSelectiveJob,
  useJobChildren,
} from '../api/queries/selective'
import {
  useIngestJobs,
  useIngestCancel,
  useIngestChildren,
} from '../api/queries/ingest'
import type { JobStatus } from '../types/job'

// 统一的任务类型（用于 UI 展示）
type UnifiedJob = {
  id: string
  type: 'exam' | 'selective' | 'ingest'
  source_name: string
  status: JobStatus
  stage: string
  progress: number
  error: string | null
  created_at: string
  updated_at: string
  // exam 特有
  document_id?: string
  paper_pages?: number
  answer_pages?: number
  // selective 特有
  selective_type?: 'locate' | 'extract' | 'import' | 'analyze'
  problem_count?: number
  imported_count?: number
  // token 统计
  token_input?: number
  token_output?: number
  job_kind?: string
}

const STATUS_LABEL: Record<UnifiedJob['status'], string> = {
  queued: '排队中',
  running: '处理中',
  review: '待校对',
  done: '已完成',
  failed: '失败',
  cancelled: '已取消',
}

const STATUS_COLOR: Record<UnifiedJob['status'], string> = {
  queued: 'var(--fg-3)',
  running: 'var(--accent)',
  review: 'var(--orange)',
  done: 'var(--green)',
  failed: 'var(--red)',
  cancelled: 'var(--orange)',
}

const TYPE_LABEL: Record<string, string> = {
  exam: '试卷导入',
  locate: '题目定位',
  extract: '题目提取',  // V2
  import: '错题导入',
  analyze: 'AI 解题',
  ingest: '📥 导入',
}

const STAGE_LABEL: Record<string, string> = {
  preprocess: '预处理',
  render: '页面渲染',
  detect: '科目识别',
  clean: '手写清理',
  extract: '题目提取',
  draft: '创建题目',
  classify: '文件识别',
  recognize: '题目识别',
  answer: '答案生成',
  analyze: '题目分析',
  tag: '知识点整理',
  import: '导入',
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

function formatTokens(n: number): string {
  if (n >= 1000) return (n / 1000).toFixed(1) + 'k'
  return n.toString()
}

function formatRequestId(id: string): string {
  return id.length > 16 ? `${id.slice(0, 16)}…` : id
}

function StatusIcon({ status }: { status: string }) {
  switch (status) {
    case 'done':
      return <span style={{ color: 'var(--green)' }}>✓</span>
    case 'running':
      return <span style={{ color: 'var(--accent)' }}>⏳</span>
    case 'review':
      return <span style={{ color: 'var(--orange)' }}>✎</span>
    case 'failed':
      return <span style={{ color: 'var(--red)' }}>✗</span>
    default:
      return <span style={{ color: 'var(--fg-3)' }}>○</span>
  }
}

function JobRow({
  job,
  onCancel,
  onViewLogs,
  onDelete,
}: {
  job: UnifiedJob
  onCancel: () => void
  onViewLogs: () => void
  onDelete: () => void
}) {
  const [expanded, setExpanded] = useState(false)
  const [showRequests, setShowRequests] = useState(false)
  const cancelExam = useCancelExamJob()
  const cancelSelective = useCancelSelectiveJob()
  const cancelIngest = useIngestCancel()
  const canCancel = job.status === 'queued' || job.status === 'running'

  // 判断是否是分析母任务（有子任务）- selective analyze 或 ingest 任务
  const isAnalyzeJob = job.type === 'selective' && (job.job_kind === 'analyze' || job.selective_type === 'analyze')
  const isIngestJob = job.type === 'ingest' && job.job_kind === 'ingest'
  const hasChildren = isAnalyzeJob || isIngestJob
  const selectiveChildren = useJobChildren(expanded && isAnalyzeJob ? job.id : undefined)
  const ingestChildren = useIngestChildren(expanded && isIngestJob ? job.id : undefined)
  const children = isIngestJob ? ingestChildren : selectiveChildren
  const requests = useJobAiUsageRequests(showRequests ? job.id : undefined, showRequests && canCancel)

  const handleCancel = () => {
    if (!canCancel) return
    if (confirm(`确定要取消任务「${job.source_name}」吗？`)) {
      if (job.type === 'exam') {
        cancelExam.mutate(job.id)
      } else if (job.type === 'ingest') {
        cancelIngest.mutate(job.id)
      } else {
        cancelSelective.mutate(job.id)
      }
      onCancel()
    }
  }

  const isPending = cancelExam.isPending || cancelSelective.isPending || cancelIngest.isPending
  // 获取类型标签
  const typeLabel = job.type === 'exam' 
    ? TYPE_LABEL.exam 
    : job.type === 'ingest' 
      ? TYPE_LABEL.ingest 
      : TYPE_LABEL[job.selective_type || 'locate']
  const totalTokens = (job.token_input || 0) + (job.token_output || 0)

  return (
    <div
      style={{
        padding: 'var(--space-3)',
        background: 'var(--surface-2)',
        borderRadius: 'var(--radius-md)',
        border: '1px solid var(--line)',
      }}
    >
      <div className="row" style={{ gap: 'var(--space-3)', marginBottom: 'var(--space-2)' }}>
        {/* 展开按钮 */}
        {hasChildren && (
          <button
            onClick={() => setExpanded(!expanded)}
            style={{
              background: 'none',
              border: 'none',
              cursor: 'pointer',
              padding: 0,
              fontSize: 14,
              color: 'var(--fg-2)',
            }}
          >
            {expanded ? '▼' : '▶'}
          </button>
        )}
        <div style={{ flex: 1 }}>
          <div className="row" style={{ gap: 'var(--space-2)', marginBottom: 4 }}>
            <span style={{ fontWeight: 500 }}>{job.source_name}</span>
            <span
              style={{
                fontSize: 11,
                padding: '2px 6px',
                background: 'var(--surface-3)',
                borderRadius: 'var(--radius-xs)',
              }}
            >
              {typeLabel}
            </span>
            {/* Token 统计 */}
            {totalTokens > 0 && (
              <span
                style={{
                  fontSize: 11,
                  padding: '2px 6px',
                  background: 'var(--accent-soft)',
                  borderRadius: 'var(--radius-xs)',
                  color: 'var(--accent)',
                }}
              >
                {formatTokens(totalTokens)} tokens
              </span>
            )}
          </div>
          <div className="row" style={{ gap: 'var(--space-2)', fontSize: 12, flexWrap: 'wrap' }}>
            <span
              style={{
                color: STATUS_COLOR[job.status],
                fontWeight: 600,
              }}
            >
              {STATUS_LABEL[job.status]}
            </span>
            {job.type === 'exam' && (
              <>
                <span className="muted">·</span>
                <span className="muted">
                  试卷 {job.paper_pages || 0} 页，答题卡 {job.answer_pages || 0} 页
                </span>
              </>
            )}
            {job.type === 'selective' && job.problem_count !== undefined && (
              <>
                <span className="muted">·</span>
                <span className="muted">{job.problem_count} 道题</span>
              </>
            )}
            {job.type === 'selective' && job.imported_count !== undefined && (
              <>
                <span className="muted">·</span>
                <span className="muted">已导入 {job.imported_count} 道</span>
              </>
            )}
            {job.type === 'ingest' && job.problem_count !== undefined && (
              <>
                <span className="muted">·</span>
                <span className="muted">{job.problem_count} 道题</span>
              </>
            )}
            <span className="muted">·</span>
            <span className="muted">
              {STAGE_LABEL[job.stage] || job.stage || '处理中'} · 更新于{' '}
              {formatTime(job.updated_at || job.created_at)}
            </span>
          </div>
        </div>

        <div className="row" style={{ gap: 'var(--space-2)' }}>
          {canCancel && (
            <Button
              size="sm"
              variant="danger"
              onClick={handleCancel}
              disabled={isPending}
            >
              {isPending ? '取消中...' : '取消'}
            </Button>
          )}
          {/* 所有任务都可以查看日志 */}
          <Button size="sm" variant="ghost" onClick={onViewLogs}>
            日志
          </Button>
          <Button
            size="sm"
            variant="ghost"
            onClick={() => setShowRequests((value) => !value)}
          >
            {showRequests ? '收起请求' : '模型请求'}
            {showRequests && requests.data ? ` (${requests.data.total})` : ''}
          </Button>
          {/* V2: extract 类型 - 选择错题 */}
          {job.status === 'done' && job.type === 'selective' && job.selective_type === 'extract' && (
            <Link to={`/upload?selective=${job.id}`} className="btn btn-sm btn-primary">
              选择错题
            </Link>
          )}
          {/* ingest 任务 - 待校对状态时跳转到上传页面进行校对 */}
          {job.status === 'review' && job.type === 'ingest' && (
            <Link
              to={`/upload?ingest=${job.id}`}
              className="btn btn-sm btn-primary tip tip-top"
              data-tip="AI 已自动抽取题目，请进入校对台人工确认，修正遗漏/错误后正式入库"
            >
              校对入库
            </Link>
          )}
          {/* 删除按钮 - 仅对已完成/失败/取消的任务显示 */}
          {(job.status === 'done' || job.status === 'failed' || job.status === 'cancelled') && (
            <Button
              size="sm"
              variant="ghost"
              onClick={onDelete}
            >
              删除
            </Button>
          )}
        </div>
      </div>

      {(job.status === 'running' || job.status === 'queued') && (
        <div style={{ marginTop: 'var(--space-2)' }}>
          <Meter value={job.progress} />
        </div>
      )}

      {job.error && (
        <div
          style={{
            marginTop: 'var(--space-2)',
            padding: 'var(--space-2)',
            background: 'var(--red-soft)',
            borderRadius: 'var(--radius-sm)',
            fontSize: 12,
            color: 'var(--red)',
          }}
        >
          {job.error}
        </div>
      )}

      {showRequests && (
        <div style={{ marginTop: 'var(--space-3)', overflowX: 'auto' }}>
          <div style={{ fontWeight: 600, fontSize: 12, marginBottom: 'var(--space-2)' }}>
            模型请求明细
          </div>
          {requests.isLoading ? (
            <div className="muted" style={{ fontSize: 12 }}>正在读取模型请求…</div>
          ) : (requests.data?.items.length ?? 0) === 0 ? (
            <div className="muted" style={{ fontSize: 12 }}>
              暂无请求记录；模型调用完成后会自动出现在这里。
            </div>
          ) : (
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11 }}>
              <thead>
                <tr>
                  {['请求时间', '请求 ID', '操作', '模型', '状态', '总 Tokens', '输入', '输出', '耗时', '费用', '详情', '调试日志'].map((label) => (
                    <th
                      key={label}
                      style={{
                        textAlign: 'left',
                        padding: '7px 8px',
                        color: 'var(--fg-2)',
                        background: 'var(--surface-3)',
                        whiteSpace: 'nowrap',
                        borderBottom: '1px solid var(--line)',
                      }}
                    >
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {requests.data?.items.map((item) => (
                  <tr key={item.id}>
                    <td className="mono" style={{ padding: '7px 8px', whiteSpace: 'nowrap' }}>
                      {formatTime(item.created_at)}
                    </td>
                    <td className="mono" title={item.id} style={{ padding: '7px 8px' }}>
                      {formatRequestId(item.id)}
                    </td>
                    <td style={{ padding: '7px 8px' }}>{item.scene || '未标注'}</td>
                    <td className="mono" style={{ padding: '7px 8px' }}>{item.model}</td>
                    <td style={{ padding: '7px 8px', color: item.success ? 'var(--green)' : 'var(--red)' }}>
                      {item.success ? '成功' : '失败'}
                    </td>
                    <td className="mono" style={{ padding: '7px 8px' }}>{formatTokens(item.total_tokens)}</td>
                    <td className="mono" style={{ padding: '7px 8px' }}>{formatTokens(item.prompt_tokens)}</td>
                    <td className="mono" style={{ padding: '7px 8px' }}>{formatTokens(item.completion_tokens)}</td>
                    <td className="mono" style={{ padding: '7px 8px', whiteSpace: 'nowrap' }}>
                      {item.latency_ms >= 1000 ? `${(item.latency_ms / 1000).toFixed(1)}s` : `${item.latency_ms}ms`}
                    </td>
                    <td style={{ padding: '7px 8px' }} title="当前未配置模型单价">—</td>
                    <td style={{ padding: '7px 8px' }}>
                      <details>
                        <summary style={{ cursor: 'pointer', color: 'var(--accent)' }}>查看</summary>
                        <div style={{ minWidth: 240, maxWidth: 360, whiteSpace: 'normal', paddingTop: 6 }}>
                          <div>请求 ID：<span className="mono">{item.id}</span></div>
                          <div>任务 ID：<span className="mono">{item.job_id || job.id}</span></div>
                          {item.document_id && <div>文档 ID：<span className="mono">{item.document_id}</span></div>}
                          <div>Key：{item.provider_name}</div>
                          {item.error && <div style={{ color: 'var(--red)' }}>错误：{item.error}</div>}
                        </div>
                      </details>
                    </td>
                    <td style={{ padding: '7px 8px', whiteSpace: 'nowrap' }}>
                      <button
                        className="link-button"
                        onClick={onViewLogs}
                        style={{ border: 0, padding: 0, background: 'none', color: 'var(--accent)', cursor: 'pointer' }}
                      >
                        打开任务日志
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}

      {/* 子任务列表 */}
      {expanded && hasChildren && (
        <div
          style={{
            marginTop: 'var(--space-2)',
            paddingLeft: 'var(--space-3)',
            borderLeft: '2px solid var(--line)',
          }}
        >
          {children.isLoading && (
            <div className="muted" style={{ fontSize: 12, padding: 'var(--space-2)' }}>
              加载子任务...
            </div>
          )}
          {children.data?.map((child, index) => {
            const isLast = index === (children.data?.length || 0) - 1
            // 兼容两种子任务类型的 token 字段
            const childTokens = ('token_input' in child ? (child.token_input || 0) : 0) + 
                               ('token_output' in child ? (child.token_output || 0) : 0)
            // 获取子任务名称（兼容 ingest 和 selective）
            const childName = ('problem_stem' in child ? child.problem_stem : null) || 
                             ('source_name' in child ? child.source_name : null) || 
                             `子任务 ${index + 1}`
            return (
              <div
                key={child.id}
                style={{
                  padding: 'var(--space-2) 0',
                  borderBottom: isLast ? 'none' : '1px solid var(--line-soft)',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 'var(--space-2)',
                  fontSize: 12,
                }}
              >
                <span style={{ color: 'var(--fg-3)' }}>{isLast ? '└─' : '├─'}</span>
                <StatusIcon status={child.status} />
                <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {childName}
                </span>
                {childTokens > 0 && (
                  <span style={{ color: 'var(--fg-3)', fontSize: 11 }}>
                    {formatTokens(childTokens)}
                  </span>
                )}
                {child.error && (
                  <span style={{ color: 'var(--red)', fontSize: 11 }} title={child.error}>
                    ✗
                  </span>
                )}
              </div>
            )
          })}
          {children.data?.length === 0 && (
            <div className="muted" style={{ fontSize: 12, padding: 'var(--space-2)' }}>
              无子任务
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function LogViewer({ jobId, onClose }: { jobId: string; onClose: () => void }) {
  const { data, isLoading } = useExamJobLogs(jobId, true)
  const logs = data?.logs ?? []
  const logContainerRef = useRef<HTMLDivElement>(null)

  // 自动滚动到底部
  useEffect(() => {
    if (logContainerRef.current) {
      logContainerRef.current.scrollTop = logContainerRef.current.scrollHeight
    }
  }, [logs.length])

  return (
    <Sheet open title="任务日志" onClose={onClose}>
      <div
        ref={logContainerRef}
        style={{
          maxHeight: 450,
          overflow: 'auto',
          background: 'var(--surface-3)',
          borderRadius: 'var(--radius-sm)',
          padding: 'var(--space-2)',
          fontFamily: 'var(--font-mono)',
          fontSize: 12,
        }}
      >
        {isLoading && logs.length === 0 ? (
          <div className="muted">加载中...</div>
        ) : logs.length === 0 ? (
          <div className="muted">暂无日志</div>
        ) : (
          logs.map((log) => (
            <div
              key={log.seq}
              style={{
                padding: '2px 0',
                color:
                  log.level === 'error'
                    ? 'var(--red)'
                    : log.level === 'warn'
                      ? 'var(--orange)'
                      : 'var(--fg)',
              }}
            >
              <span className="muted" style={{ marginRight: 8 }}>
                {new Date(log.created_at).toLocaleTimeString('zh-CN', { timeZone: 'Asia/Shanghai' })}
              </span>
              {log.message}
            </div>
          ))
        )}
      </div>
      <div style={{ marginTop: 'var(--space-2)', fontSize: 11, color: 'var(--fg-3)' }}>
        {logs.length > 0 && `共 ${logs.length} 条日志`}
        {isLoading && ' · 实时刷新中...'}
      </div>
    </Sheet>
  )
}

export default function Jobs() {
  const { data: examJobs, isLoading: examLoading } = useExamJobs()
  const { data: selectiveJobs, isLoading: selectiveLoading } = useSelectiveJobs()
  const { data: ingestJobs, isLoading: ingestLoading } = useIngestJobs()
  const { data: queueStatus } = useQueueStatus()
  const [viewingJobId, setViewingJobId] = useState<string | null>(null)
  const [filter, setFilter] = useState<'all' | 'active' | 'completed'>('all')
  const [deleteJob, setDeleteJob] = useState<{
    id: string
    name: string
    type: UnifiedJob['type']
  } | null>(null)

  // 合并并转换任务列表
  const jobsFromSources: UnifiedJob[] = [
    // exam jobs
    ...(examJobs ?? []).map((job): UnifiedJob => ({
      id: job.id,
      type: 'exam',
      source_name: job.source_name,
      status: job.status,
      stage: job.stage,
      progress: job.progress,
      error: job.error,
      created_at: job.created_at,
      updated_at: job.updated_at,
      document_id: job.document_id,
      paper_pages: job.paper_pages,
      answer_pages: job.answer_pages,
    })),
    // selective jobs
    ...(selectiveJobs ?? []).map((job): UnifiedJob => ({
      id: job.id,
      type: 'selective',
      source_name: job.source_name,
      status: job.status,
      stage: job.stage,
      progress: job.progress,
      error: job.error,
      created_at: job.created_at,
      updated_at: job.updated_at,
      selective_type: job.detail?.type as 'locate' | 'extract' | 'import' | 'analyze',
      problem_count: job.detail?.problem_count ?? job.detail?.total_problems,
      imported_count: job.detail?.imported_count,
      document_id: job.detail?.document_id,
      token_input: job.token_input ?? job.detail?.token_input,
      token_output: job.token_output ?? job.detail?.token_output,
      job_kind: job.job_kind ?? job.detail?.type,
    })),
    // ingest jobs (新导入流程)
    ...(ingestJobs ?? []).map((job): UnifiedJob => ({
      id: job.id,
      type: 'ingest',
      source_name: job.source_name,
      status: job.status as JobStatus,
      stage: job.stage,
      progress: job.progress,
      error: job.error,
      created_at: job.created_at,
      updated_at: job.updated_at,
      job_kind: job.kind,
    })),
  ]
  // Same legacy job may be returned by more than one compatibility endpoint.
  // Later sources (especially ingest) carry the authoritative filename/type.
  const allJobs = [...new Map(jobsFromSources.map((job) => [job.id, job])).values()].sort(
    (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
  )

  const isLoading = examLoading || selectiveLoading || ingestLoading

  const filteredJobs = allJobs.filter((job) => {
    if (filter === 'active') return job.status === 'queued' || job.status === 'running' || job.status === 'review'
    if (filter === 'completed')
      return job.status === 'done' || job.status === 'failed' || job.status === 'cancelled'
    return true
  })

  const activeCount = allJobs.filter(
    (j) => j.status === 'queued' || j.status === 'running' || j.status === 'review'
  ).length

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1 className="page-title">📋 任务队列</h1>
          <p className="page-desc">查看和管理所有导入任务</p>
        </div>
      </div>

      {/* 队列状态 */}
      <Card title="队列状态">
        <div className="row-wrap" style={{ gap: 'var(--space-4)' }}>
          <div>
            <div className="muted" style={{ fontSize: 12 }}>
              等待中
            </div>
            <div style={{ fontSize: 20, fontWeight: 700 }}>{queueStatus?.queue_size ?? 0}</div>
          </div>
          <div>
            <div className="muted" style={{ fontSize: 12 }}>
              活跃任务
            </div>
            <div style={{ fontSize: 20, fontWeight: 700 }}>{activeCount}</div>
          </div>
          <div>
            <div className="muted" style={{ fontSize: 12 }}>
              Worker 状态
            </div>
            <div
              style={{
                fontSize: 14,
                fontWeight: 600,
                color: queueStatus?.worker_alive ? 'var(--green)' : 'var(--red)',
              }}
            >
              {queueStatus?.worker_alive ? '运行中' : '已停止'}
            </div>
            {queueStatus && (
              <div className="muted" style={{ fontSize: 11, marginTop: 2 }}>
                试卷队列 {queueStatus.exam_worker_alive ? '运行中' : '已停止'} · 新导入{' '}
                {queueStatus.ingest_worker_alive ? '运行中' : '已停止'} · 旧提取{' '}
                {queueStatus.selective_worker_alive ? '运行中' : '已停止'}
              </div>
            )}
          </div>
        </div>
      </Card>

      {/* 筛选器 */}
      <Card title="任务列表">
        <div className="stack" style={{ gap: 'var(--space-3)' }}>
          <div className="row-wrap" style={{ gap: 'var(--space-2)' }}>
            <Chip active={filter === 'all'} onClick={() => setFilter('all')}>
              全部 ({allJobs.length})
            </Chip>
            <Chip active={filter === 'active'} onClick={() => setFilter('active')}>
              进行中 ({activeCount})
            </Chip>
            <Chip active={filter === 'completed'} onClick={() => setFilter('completed')}>
              已完成 ({allJobs.length - activeCount})
            </Chip>
          </div>

          {isLoading ? (
            <div className="muted">加载中...</div>
          ) : filteredJobs.length === 0 ? (
            <div className="empty">
              <div className="empty-title">暂无任务</div>
              <div>上传试卷后会在这里显示处理进度</div>
            </div>
          ) : (
            <div className="stack" style={{ gap: 'var(--space-2)' }}>
              {filteredJobs.map((job) => (
                <JobRow
                  key={job.id}
                  job={job}
                  onCancel={() => {}}
                  onViewLogs={() => setViewingJobId(job.id)}
                  onDelete={() => setDeleteJob({ id: job.id, name: job.source_name, type: job.type })}
                />
              ))}
            </div>
          )}
        </div>
      </Card>

      {/* 日志查看器 */}
      {viewingJobId && <LogViewer jobId={viewingJobId} onClose={() => setViewingJobId(null)} />}

      {/* 删除确认对话框 */}
      {deleteJob && (
        <DeleteJobDialog
          jobId={deleteJob.id}
          jobName={deleteJob.name}
          jobType={deleteJob.type}
          open={!!deleteJob}
          onClose={() => setDeleteJob(null)}
        />
      )}
    </div>
  )
}
