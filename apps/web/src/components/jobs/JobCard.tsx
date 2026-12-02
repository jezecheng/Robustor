/**
 * 任务卡片组件
 *
 * 从 Jobs.tsx 中的 JobRow 提取，统一展示 exam/selective 任务
 *
 * TODO: 完整实现时从 Jobs.tsx 迁移 JobRow 逻辑
 */

import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Button } from '../../ui/Button'
import { useCancelExamJob } from '../../api/queries/exam'
import { useCancelSelectiveJob, useJobChildren } from '../../api/queries/selective'
import { useIngestCancel } from '../../api/queries/ingest'
import { redactSensitiveText } from '../../api/client'
import { ChildJobsList } from './ChildJobsList'
import type { JobStatus } from '../../types/job'
import { formatDateTime } from '../../utils/time'

/** 统一的任务类型（用于 UI 展示） */
export interface UnifiedJob {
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

const STATUS_LABEL: Record<JobStatus, string> = {
  queued: '排队中',
  running: '处理中',
  review: '提取完成·待发布',
  done: '已完成',
  failed: '失败',
  cancelled: '已取消',
}

const TYPE_LABEL: Record<string, string> = {
  exam: '试卷导入',
  locate: '题目定位',
  extract: '题目提取',
  import: '错题导入',
  analyze: 'AI 解题',
  ingest: '试卷提取',
}

function formatTokens(n: number): string {
  if (n >= 1000) return (n / 1000).toFixed(1) + 'k'
  return n.toString()
}

export interface JobCardProps {
  job: UnifiedJob
  onViewLogs: () => void
  onDelete: () => void
}

export function JobCard({ job, onViewLogs, onDelete }: JobCardProps) {
  const [expanded, setExpanded] = useState(false)
  const cancelExam = useCancelExamJob()
  const cancelSelective = useCancelSelectiveJob()
  const cancelIngest = useIngestCancel()
  const canCancel = job.status === 'queued' || job.status === 'running'

  // 判断是否是分析母任务（有子任务）
  const isAnalyzeJob = job.type === 'selective' &&
    (job.job_kind === 'analyze' || job.selective_type === 'analyze')
  const children = useJobChildren(expanded && isAnalyzeJob ? job.id : undefined)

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
    }
  }

  const isPending = cancelExam.isPending || cancelSelective.isPending || cancelIngest.isPending
  const typeLabel = job.type === 'selective'
    ? TYPE_LABEL[job.selective_type || 'locate']
    : TYPE_LABEL[job.type]
  const usageKnown = typeof job.token_input === 'number' && Number.isFinite(job.token_input) && job.token_input >= 0 &&
    typeof job.token_output === 'number' && Number.isFinite(job.token_output) && job.token_output >= 0
  const totalTokens = usageKnown ? job.token_input! + job.token_output! : null
  // 旧任务只提供阶段加权 progress，明确标估算；活跃任务不能提前展示 100%。
  const displayProgress = Number.isFinite(job.progress) ? Math.max(0, Math.min(0.98, job.progress)) : undefined

  return (
    <div className="job-card">
      <div className="job-card-head">
        {/* 展开按钮 */}
        {isAnalyzeJob && (
          <button
            onClick={() => setExpanded(!expanded)}
            className="icon-button"
            type="button"
            aria-label={expanded ? '收起子任务' : '展开子任务'}
            aria-expanded={expanded}
            aria-controls={`job-children-${job.id}`}
          >
            {expanded ? '▼' : '▶'}
          </button>
        )}
        <div className="grow stack-sm">
          <div className="row-wrap">
            <span className="font-semibold wrap-anywhere">{job.source_name}</span>
            <span className="status status-neutral">
              {typeLabel}
            </span>
            {totalTokens !== null ? (
              <span className="status status-info">
                {formatTokens(totalTokens)} tokens
              </span>
            ) : <span className="muted text-xs">用量未知</span>}
          </div>
          <div className="problem-meta">
            <span className="status" data-status={job.status}>
              {STATUS_LABEL[job.status]}
            </span>
            {job.type === 'exam' && (
              <>
                <span className="muted">·</span>
                <span className="muted">
                  试卷 {job.paper_pages ?? '—'} 页，答题卡 {job.answer_pages ?? '—'} 页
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
            <span className="muted">·</span>
            <span className="muted">{formatDateTime(job.created_at)}（GMT+8）</span>
          </div>
        </div>

        <div className="job-card-actions">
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
          <Button size="sm" variant="ghost" onClick={onViewLogs}>
            日志
          </Button>
          {job.status === 'review' && (
            <Link
              to={job.document_id ? `/review/${encodeURIComponent(job.document_id)}` : '/review'}
              className="btn btn-sm btn-primary"
            >
              进入校验台
            </Link>
          )}
          {job.status === 'done' && job.type === 'selective' && job.selective_type === 'extract' && (
            <Link to={`/upload?selective=${job.id}`} className="btn btn-sm btn-primary">
              选择错题
            </Link>
          )}
          {(job.status === 'done' || job.status === 'failed' || job.status === 'cancelled') && (
            <Button size="sm" variant="ghost" onClick={onDelete}>
              删除
            </Button>
          )}
        </div>
      </div>

      {job.status === 'queued' && <div className="job-card-progress muted text-sm">等待处理，尚未开始执行</div>}
      {job.status === 'running' && (
        <div className="job-card-progress">
          <progress className="progress" value={displayProgress} max={1} aria-label="后台处理估算进度" />
          <div className="progress-caption">
            <span>后台处理进度（估算）</span>
            <span>{displayProgress === undefined ? '进度未知' : `${Math.round(displayProgress * 100)}%`}</span>
          </div>
        </div>
      )}

      {job.error && (
        <div className="alert alert-error" role="alert">
          {redactSensitiveText(job.error).slice(0, 500)}
        </div>
      )}

      {/* 子任务列表 */}
      {expanded && isAnalyzeJob && (
        <div className="stack-sm" id={`job-children-${job.id}`}>
          <ChildJobsList
            isLoading={children.isLoading}
            children={children.data || []}
          />
        </div>
      )}
    </div>
  )
}
