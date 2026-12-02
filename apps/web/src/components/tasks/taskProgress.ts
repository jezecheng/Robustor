import { isTaskActive, taskHasActivity } from './taskView'
import type { TaskCardView, TaskClockAnchor } from './taskView'

export type TaskProgressMemory = { taskId: string; runId: string; value: number }
export type TaskProgressView = {
  mode: 'queued' | 'estimated' | 'unknown' | 'succeeded' | 'terminal'
  value: number | null
  memory: TaskProgressMemory | null
}

/** Start from the backend estimate, not a local timer. Only a matching execution run is monotonic. */
export function taskProgressView(task: TaskCardView, previous: TaskProgressMemory | null = null): TaskProgressView {
  if (task.status === 'succeeded') return { mode: 'succeeded', value: 1, memory: null }
  if (!isTaskActive(task.status)) return { mode: 'terminal', value: null, memory: null }
  if (task.status === 'queued' || (task.status === 'cancel_requested' && task.timing.startedAtMs === null)) {
    return { mode: 'queued', value: 0, memory: null }
  }
  const estimate = task.estimate.displayProgress
  if (task.estimate.quality === 'unknown' || estimate === null || !Number.isFinite(estimate)) {
    return { mode: 'unknown', value: null, memory: previous?.runId === task.runId && previous.taskId === task.id ? previous : null }
  }
  const lastValue = task.runId && previous?.runId === task.runId && previous.taskId === task.id ? previous.value : 0
  const value = Math.min(0.98, Math.max(0, estimate, lastValue))
  return { mode: 'estimated', value, memory: task.runId ? { taskId: task.id, runId: task.runId, value } : null }
}

/** Server anchor cancels the user's local clock skew, including after a refresh. */
export function anchoredServerNow(anchor: TaskClockAnchor, localNowMs: number) {
  return anchor.serverNowMs + Math.max(0, localNowMs - anchor.receivedAtMs)
}

export function elapsedTaskSeconds(task: TaskCardView, serverNowMs: number | null): number | null {
  const { timing } = task
  if (timing.startedAtMs !== null) {
    const end = timing.finishedAtMs ?? (isTaskActive(task.status) ? serverNowMs : null)
    if (end !== null) return end >= timing.startedAtMs ? (end - timing.startedAtMs) / 1000 : null
  }
  if (timing.elapsedSeconds === null) return null
  const additional = isTaskActive(task.status) && task.status !== 'queued' && serverNowMs !== null && timing.sampledAtMs !== null
    ? Math.max(0, (serverNowMs - timing.sampledAtMs) / 1000) : 0
  return timing.elapsedSeconds + additional
}

export function waitingTaskSeconds(task: TaskCardView, serverNowMs: number | null): number | null {
  const { timing } = task
  if (timing.queueWaitSeconds !== null && timing.startedAtMs !== null) return timing.queueWaitSeconds
  const end = timing.startedAtMs ?? timing.finishedAtMs ?? serverNowMs
  if (timing.queuedAtMs !== null && end !== null) return end >= timing.queuedAtMs ? (end - timing.queuedAtMs) / 1000 : null
  if (timing.queueWaitSeconds === null) return null
  return timing.queueWaitSeconds + (task.status === 'queued' && serverNowMs !== null && timing.sampledAtMs !== null
    ? Math.max(0, (serverNowMs - timing.sampledAtMs) / 1000) : 0)
}

export function taskPageHasActive(groups: readonly { tasks: readonly TaskCardView[] }[]) {
  return groups.some((group) => group.tasks.some(taskHasActivity))
}

export function taskPollInterval(active: boolean, visible: boolean): number | false {
  return active ? visible ? 2500 : 15000 : false
}
