import { useEffect, useRef } from 'react'
import { Link } from 'react-router-dom'
import type { GenerateOut } from '../../api/queries/workflow'
import { useGenerationTask } from '../../api/queries/workflow'
import { formatDuration } from '../../utils/time'

const STATUS: Record<string, string> = {
  queued: '等待生成', running: '生成中', succeeded: '生成完成 · 仍待发布', partial_failed: '部分生成失败',
  failed: '生成失败', cancel_requested: '等待取消完成', cancelled: '已取消', interrupted: '生成中断 · 需复核',
}

export function GenerationStatus({ result, onSettled, kind = 'generate' }: { result: GenerateOut; onSettled: () => void; kind?: 'generate' | 'verify' | 'recognize' }) {
  const query = useGenerationTask(result.job_id)
  const lastSettled = useRef('')
  const task = query.data
  const counts = task?.work_units
  const knownWork = task?.detail?.work_units_known !== false && counts?.total != null &&
    [counts.succeeded, counts.failed, counts.skipped].every((value) => typeof value === 'number')
  const action = kind === 'verify' ? '校验' : kind === 'recognize' ? '识别' : '生成'
  useEffect(() => {
    if (!task || ['queued', 'running', 'cancel_requested'].includes(task.status)) return
    const token = `${task.id}:${task.status}`
    if (lastSettled.current === token) return
    lastSettled.current = token
    onSettled()
  }, [task, onSettled])
  return <div className="wb-generation-status" role="status">
    <strong>{task ? kind === 'recognize' && task.status === 'succeeded' ? '识别完成 · 候选待人工绑定，未覆盖答案'
      : `${STATUS[task.status]?.replaceAll('生成', action) ?? task.status}${kind === 'verify' ? '（意见独立保存）' : ''}`
      : `${action}任务已提交，正在读取状态…`}</strong>
    {knownWork && counts && <span>已处理 {counts.succeeded! + counts.failed! + counts.skipped!} / {counts.total} · 失败 {counts.failed} · 跳过 {counts.skipped}</span>}
    {task?.elapsed_seconds != null && <span>实际耗时 {formatDuration(task.elapsed_seconds)}</span>}
    {task?.error && <div className="exam-error">{task.error}</div>}
    {query.error && <div className="exam-error">任务状态读取失败：{query.error.message}；可在任务中心继续查看。</div>}
    {!!result.skipped_problem_ids?.length && <span>未生成 {result.skipped_problem_ids.length} 题；已保存内容保持不变。</span>}
    <Link to={`/jobs?operation=${encodeURIComponent(result.operation_id)}&task=${encodeURIComponent(result.job_id)}`}>查看任务中心 →</Link>
  </div>
}
