import { useRef } from 'react'
import { Link } from 'react-router-dom'
import { Button } from '../../ui/Button'
import { elapsedTaskSeconds, taskProgressView, waitingTaskSeconds } from './taskProgress'
import type { TaskProgressMemory } from './taskProgress'
import { TASK_KIND_LABELS, isTaskActive, taskStatusLabel } from './taskView'
import type { TaskCardView, TaskFormatters } from './taskView'
import './tasks.css'

export type TaskCardProps = {
  task: TaskCardView
  serverNowMs: number | null
  formatters: TaskFormatters
  onViewDetail?: (taskId: string) => void
  onAction?: (task: TaskCardView, action: 'cancel' | 'retry') => void
  onDelete?: (task: TaskCardView) => void
  actionPending?: boolean
  highlighted?: boolean
}

function statusTone(task: TaskCardView) {
  if (task.status === 'succeeded') return 'var(--ok)'
  if (task.status === 'failed' || task.status === 'partial_failed' || task.status === 'interrupted') return 'var(--danger)'
  if (task.status === 'cancel_requested' || task.status === 'cancelled') return 'var(--warn)'
  return task.status === 'running' ? 'var(--accent)' : 'var(--ink-2)'
}

function Eta({ task, serverNowMs, formatters }: Pick<TaskCardProps, 'task' | 'serverNowMs' | 'formatters'>) {
  const estimate = task.estimate
  if (!isTaskActive(task.status)) return null
  if (estimate.quality === 'unknown') return <span>预计时间：预估中（暂无可靠历史样本）</span>
  if (serverNowMs !== null && estimate.estimatedFinishAtMs !== null && estimate.estimatedFinishAtMs < serverNowMs) {
    return <span style={{ color: 'var(--warn)' }}>比预期稍慢，正在更新预估；不会停在“剩余 1 秒”。</span>
  }
  const low = estimate.remainingLowSeconds
  const high = estimate.remainingHighSeconds
  const validRange = low !== null && high !== null && Number.isFinite(low) && Number.isFinite(high) && low >= 0 && high >= low
  const rangeLabel = !validRange ? '预估中' : high! <= 60 ? '不足 1 分钟'
    : `${low! < 60 ? '1 分钟以内' : formatters.duration(Math.floor(low! / 60) * 60)} – ${formatters.duration(Math.ceil(high! / 60) * 60)}`
  return <div className="stack" style={{ gap: 'var(--space-1)' }}>
    <span>
      {task.status === 'queued' ? '预计剩余时间（含排队与处理）' : '预计还需'}：{rangeLabel}
      {' · '}{estimate.quality === 'history' ? '基于历史样本' : '粗略预估，历史样本不足'}
    </span>
    {task.status === 'queued' && estimate.estimatedStartAtMs !== null && <span>预计开始：{formatters.dateTime(estimate.estimatedStartAtMs)}（GMT+8）</span>}
    {estimate.estimatedFinishAtMs !== null && <span>预计完成：{formatters.dateTime(estimate.estimatedFinishAtMs)}（GMT+8）</span>}
  </div>
}

export function TaskCard({ task, serverNowMs, formatters, onViewDetail, onAction, onDelete, actionPending, highlighted }: TaskCardProps) {
  const previous = useRef<TaskProgressMemory | null>(null)
  const progress = taskProgressView(task, previous.current)
  previous.current = progress.memory
  const elapsed = elapsedTaskSeconds(task, serverNowMs)
  const waiting = waitingTaskSeconds(task, serverNowMs)
  const countKnown = [task.work.succeeded, task.work.failed, task.work.skipped].every((count) => count !== null)
  const processed = countKnown ? task.work.succeeded! + task.work.failed! + task.work.skipped! : null
  const percentage = progress.value === null ? null : Math.floor(progress.value * 100)
  const reviewLink = !isTaskActive(task.status) && task.kind === 'ingest' && task.reviewReady === true && task.documentId
  // 非活跃状态的任务允许删除（成功/失败/取消/中断）
  const canDelete = !isTaskActive(task.status) && (task.status === 'succeeded' || task.status === 'failed' || task.status === 'partial_failed' || task.status === 'cancelled' || task.status === 'interrupted')

  return <article className="task-file-card stack" aria-label={`任务 ${task.sourceName}`} data-highlighted={highlighted || undefined}>
    <div className="row-wrap">
      <div className="grow">
        <h3 style={{ fontSize: 15, overflowWrap: 'anywhere' }}>{task.sourceName || '未命名任务'}</h3>
        <div className="row-wrap" style={{ marginTop: 'var(--space-1)', fontSize: 12 }}>
          <span style={{ color: statusTone(task), fontWeight: 600 }}>{taskStatusLabel(task)}</span>
          <span className="tag">{TASK_KIND_LABELS[task.kind]}</span>
          <span className="muted">{task.subjectLabel ?? '科目待识别'}</span>
        </div>
      </div>
      <div className="row-wrap">
        {reviewLink && <Link className="btn btn-primary btn-sm" to={`/review/${encodeURIComponent(task.documentId!)}`}>进入校验台</Link>}
        {onViewDetail && <Button size="sm" variant="ghost" onClick={() => onViewDetail(task.id)}>处理详情</Button>}
        {onAction && task.canCancel && isTaskActive(task.status) && task.status !== 'cancel_requested' &&
          <Button size="sm" variant="ghost" disabled={actionPending} onClick={() => onAction(task, 'cancel')}>取消任务</Button>}
        {onAction && task.canRetry && !isTaskActive(task.status) && task.status !== 'succeeded' &&
          <Button size="sm" disabled={actionPending} onClick={() => onAction(task, 'retry')}>重试失败部分</Button>}
        {onDelete && canDelete &&
          <Button size="sm" variant="ghost" onClick={() => onDelete(task)} title="删除此任务记录">删除</Button>}
      </div>
    </div>

    <div className="row-wrap" style={{ fontSize: 12, color: 'var(--ink-2)' }}>
      <span>当前阶段：{task.stageLabel ?? (task.status === 'queued' ? '等待开始' : task.status === 'succeeded' ? '处理结束' : '状态更新中')}</span>
      {task.status === 'queued' && <span>{task.queuePosition !== null ? `排队第 ${task.queuePosition} 位` : '队列位置待确认'}</span>}
      <span>{task.status === 'queued' ? `已等待：${waiting === null ? '—' : formatters.duration(waiting)}` : `已处理耗时：${elapsed === null ? '—' : formatters.duration(elapsed)}`}</span>
      {task.timing.finishedAtMs !== null && <span>{task.status === 'succeeded' ? '完成于' : '结束于'}：{formatters.dateTime(task.timing.finishedAtMs)}（GMT+8）</span>}
    </div>

    <div className="stack" style={{ gap: 'var(--space-1)', fontSize: 12 }}>
      {task.work.unitLabel && <>
        <span>已处理 {processed ?? '—'} / {task.work.total ?? '未知'} {task.work.unitLabel}（实际工作量）</span>
        <span className="muted">成功 {task.work.succeeded ?? '—'} · 失败 {task.work.failed ?? '—'} · 跳过 {task.work.skipped ?? '—'}</span>
      </>}
      <span>已提取题目：{task.problemCount === null ? '尚未知' : `${task.problemCount} 道`}</span>
    </div>

    {progress.mode !== 'terminal' && <div className="stack" style={{ gap: 'var(--space-1)' }}>
      <div className="task-progress" role="progressbar" aria-label={`${task.sourceName} 处理进度`}
        aria-valuemin={0} aria-valuemax={100} {...(percentage !== null ? { 'aria-valuenow': percentage } : {})}
        aria-valuetext={percentage === null ? '处理时间未知，不提供估算百分比' : progress.mode === 'estimated' ? `估算进度 ${percentage}%` : `${percentage}%`}
        data-unknown={progress.mode === 'unknown' || undefined}>
        <span className="task-progress-fill" style={{ width: percentage === null ? '35%' : `${percentage}%` }} />
      </div>
      <span className="muted" style={{ fontSize: 12 }}>
        {progress.mode === 'estimated' ? `估算进度 ${percentage}% · 非实际完成比例；处理中最多显示 98%`
          : progress.mode === 'unknown' ? '处理中 · 进度预估中，不显示未知百分比'
            : progress.mode === 'queued' ? '排队中 · 执行进度 0%' : '后台已确认处理完成 · 100%'}
      </span>
    </div>}
    {isTaskActive(task.status) && <div style={{ fontSize: 12, color: 'var(--ink-2)' }}><Eta task={task} serverNowMs={serverNowMs} formatters={formatters} /></div>}
    {task.status === 'cancel_requested' && <div style={{ fontSize: 12, color: 'var(--warn)' }}>取消请求已提交，等待后台安全停止；当前还不是已取消。</div>}
    {task.hasActiveDescendants === true && !isTaskActive(task.status) && <div style={{ fontSize: 12, color: 'var(--accent)' }}>
      此任务已结束，仍有子任务在处理；模型请求与日志会继续更新。
    </div>}
    {task.status === 'partial_failed' && <div style={{ fontSize: 12, color: 'var(--warn)' }}>处理已结束，部分单元失败。已成功结果保留，仅重试失败部分。</div>}
    {task.status === 'interrupted' && <div style={{ fontSize: 12, color: 'var(--warn)' }}>处理结果存在不确定性；重试前需确认模型请求可能已产生费用。</div>}
    {task.error && <div role="alert" style={{ color: 'var(--danger)', fontSize: 12, overflowWrap: 'anywhere' }}>{task.error}</div>}
  </article>
}
