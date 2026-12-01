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
import { Meter } from '../../ui/Meter'
import { useCancelExamJob } from '../../api/queries/exam'
import { useCancelSelectiveJob, useJobChildren } from '../../api/queries/selective'
import { ChildJobsList } from './ChildJobsList'
import type { JobStatus } from '../../types/job'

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
  review: '待校对',
  done: '已完成',
  failed: '失败',
  cancelled: '已取消',
}

const STATUS_COLOR: Record<JobStatus, string> = {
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
  extract: '题目提取',
  import: '错题导入',
  analyze: 'AI 解题',
  ingest: '📥 导入',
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

export interface JobCardProps {
  job: UnifiedJob
  onViewLogs: () => void
  onDelete: () => void
}

export function JobCard({ job, onViewLogs, onDelete }: JobCardProps) {
  const [expanded, setExpanded] = useState(false)
  const cancelExam = useCancelExamJob()
  const cancelSelective = useCancelSelectiveJob()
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
      } else {
        cancelSelective.mutate(job.id)
      }
    }
  }

  const isPending = cancelExam.isPending || cancelSelective.isPending
  const typeLabel = job.type === 'exam' 
    ? TYPE_LABEL.exam 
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
        {isAnalyzeJob && (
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
            <span style={{ color: STATUS_COLOR[job.status], fontWeight: 600 }}>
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
            <span className="muted">·</span>
            <span className="muted">{formatTime(job.created_at)}</span>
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
          <Button size="sm" variant="ghost" onClick={onViewLogs}>
            日志
          </Button>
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

      {/* 子任务列表 */}
      {expanded && isAnalyzeJob && (
        <ChildJobsList 
          isLoading={children.isLoading}
          children={children.data || []}
        />
      )}
    </div>
  )
}
