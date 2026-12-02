import { useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'
import { Sheet } from '../../ui/Sheet'
import { TaskCard } from './TaskCard'
import { taskHasActivity } from './taskView'
import type { TaskDetailView, TaskFormatters } from './taskView'

/** Stable slots: F3 remains the sole RequestTable/EventLogViewer owner. */
export type TaskObservationScope = {
  jobId: string
  operationId?: string
  documentId?: string
  includeDescendants: true
  poll: boolean
}
export type TaskDetailSlots = {
  events?: (scope: TaskObservationScope) => ReactNode
  requests?: (scope: TaskObservationScope) => ReactNode
}
export type TaskDetailPanelProps = {
  open: boolean
  taskId: string
  detail?: TaskDetailView
  loading?: boolean
  error?: string | null
  onClose: () => void
  formatters: TaskFormatters
  serverNowMs: number | null
  slots?: TaskDetailSlots
}

export function TaskDetailPanel({ open, taskId, detail, loading, error, onClose, formatters, serverNowMs, slots }: TaskDetailPanelProps) {
  const [tab, setTab] = useState<'overview' | 'events' | 'requests'>('overview')
  if (!open) return null
  const task = detail?.task
  const scope: TaskObservationScope = {
    jobId: taskId, operationId: task?.operationId ?? undefined, documentId: task?.documentId ?? undefined,
    includeDescendants: true, poll: task ? taskHasActivity(task) || (detail?.children?.active ?? 0) > 0 : false,
  }
  const moveTab = (event: KeyboardEvent<HTMLButtonElement>, current: typeof tab) => {
    const tabs = ['overview', 'events', 'requests'] as const
    const index = tabs.indexOf(current)
    const next = event.key === 'ArrowRight' ? (index + 1) % tabs.length
      : event.key === 'ArrowLeft' ? (index + tabs.length - 1) % tabs.length
        : event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : null
    if (next === null) return
    event.preventDefault()
    setTab(tabs[next])
    event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus()
  }
  return <div role="dialog" aria-modal="true" aria-label="任务处理详情">
    <Sheet open title="任务处理详情" onClose={onClose}>
      <div className="stack">
        <div role="tablist" aria-label="任务详情视图" className="task-tabs">
          {([['overview', '处理概览'], ['events', '日志'], ['requests', '模型请求']] as const).map(([value, label]) =>
            <button key={value} type="button" role="tab" className={`chip${tab === value ? ' active' : ''}`}
              tabIndex={tab === value ? 0 : -1} aria-selected={tab === value} aria-controls={`task-detail-${value}`}
              onKeyDown={(event) => moveTab(event, value)} onClick={() => setTab(value)}>{label}</button>)}
        </div>
        {error && <div role="alert" style={{ color: 'var(--danger)' }}>{error}</div>}
        {loading && !task && <div role="status">正在读取任务详情…</div>}
        <div role="tabpanel" id={`task-detail-${tab}`} aria-label={tab === 'overview' ? '处理概览' : tab === 'events' ? '日志' : '模型请求'}>
          {tab === 'overview' && task && <div className="stack">
            <TaskCard task={task} serverNowMs={serverNowMs} formatters={formatters} />
            <div style={{ fontSize: 12 }}>已记录执行轮次：{detail?.runCount ?? '—'}；重试保留旧轮次，不覆盖耗时。</div>
            <div style={{ fontSize: 12 }}>预估质量：{task.estimate.quality === 'history' ? '历史样本' : task.estimate.quality === 'fallback' ? '降级预估' : '未知'} · 样本数 {task.estimate.sampleCount ?? '—'}</div>
            {!!detail?.stageTimings.length && <div className="stack" style={{ fontSize: 12 }}>
              <strong>已记录阶段耗时</strong>
              {detail.stageTimings.map((stage, index) => <div key={index}>{stage.label}：{stage.durationSeconds === null ? '尚未结束 / 未知' : formatters.duration(stage.durationSeconds)}</div>)}
            </div>}
            {detail?.children && <div style={{ fontSize: 12 }}>子任务 {detail.children.total} 个 · 成功 {detail.children.succeeded} · 失败 {detail.children.failed} · 进行中 {detail.children.active}</div>}
            <details style={{ fontSize: 12 }}><summary>执行标识</summary><div style={{ overflowWrap: 'anywhere' }}>任务 {task.id}<br />本轮 {task.runId ?? '未知'}</div></details>
          </div>}
          {tab === 'events' && (slots?.events?.(scope) ?? <div className="muted">日志视图暂未接通。</div>)}
          {tab === 'requests' && (slots?.requests?.(scope) ?? <div className="muted">模型请求视图暂未接通。</div>)}
        </div>
      </div>
    </Sheet>
  </div>
}
