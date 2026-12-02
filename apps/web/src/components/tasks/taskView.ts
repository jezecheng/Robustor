import type { components } from '../../api/types'

/** Presentation models only. The API mapper must read the single generated TaskOut/OperationOut DTOs. */
export type TaskCardStatus = components['schemas']['TaskOut']['status']
export type TaskCardKind = 'ingest' | 'generate' | 'answer_ocr' | 'verify' | 'map_standard' | 'other'
export type TaskEstimateView = {
  quality: NonNullable<components['schemas']['TaskEstimateOut']['quality']>
  displayProgress: number | null
  realProgress: number | null
  remainingLowSeconds: number | null
  remainingHighSeconds: number | null
  estimatedStartAtMs: number | null
  estimatedFinishAtMs: number | null
  sampleCount: number | null
}

export type TaskWorkView = {
  unitLabel: string | null
  total: number | null
  succeeded: number | null
  failed: number | null
  skipped: number | null
}

export type TaskCardView = {
  id: string
  operationId: string | null
  rootOperationId: string | null
  runId: string | null
  kind: TaskCardKind
  sourceName: string
  subjectLabel: string | null
  status: TaskCardStatus
  stageLabel: string | null
  documentId: string | null
  documentPublication: 'draft' | 'published' | null
  reviewReady: boolean | null
  work: TaskWorkView
  problemCount: number | null
  queuePosition: number | null
  timing: {
    queuedAtMs: number | null
    startedAtMs: number | null
    finishedAtMs: number | null
    sampledAtMs: number | null
    elapsedSeconds: number | null
    queueWaitSeconds: number | null
  }
  estimate: TaskEstimateView
  error: string | null
  canCancel: boolean
  canRetry: boolean
  hasActiveDescendants?: boolean | null
}

export type TaskOperationView = {
  key: string
  operationId: string | null
  operationIds: readonly string[]
  label: string
  tasks: readonly TaskCardView[]
}

export type TaskClockAnchor = { serverNowMs: number; receivedAtMs: number }
export type TaskPageView = {
  groups: readonly TaskOperationView[]
  totalTasks: number
  page: number
  size: number
  clock: TaskClockAnchor
  /** Only counts actually supplied by server queue pools. Historical terminal counts are page-local. */
  queueCounts: { queued: number; running: number } | null
  /** Unsupported server filter groups/type/search are visibly restricted to the current page. */
  pageLocalFilters?: boolean
  hasActiveTasks?: boolean
}

export type TaskDetailView = {
  task: TaskCardView
  stageTimings: readonly { label: string; durationSeconds: number | null }[]
  runCount: number | null
  children: { total: number; succeeded: number; failed: number; active: number } | null
  clock?: TaskClockAnchor | null
}

export type TaskFormatters = {
  dateTime: (timestampMs: number) => string
  duration: (seconds: number) => string
}

export type TaskFiltersView = {
  status: 'all' | 'active' | 'attention' | TaskCardStatus
  kind: 'all' | TaskCardKind
  search: string
  page: number
  size: number
  operationId?: string
  startDate?: string
  endDate?: string
}

export type TaskActionView = {
  taskId: string
  action: 'cancel' | 'retry'
  failedUnitsOnly: true
  acknowledgePossibleCharge: boolean
  clientIdempotencyKey: string
}

export const DEFAULT_TASK_FILTERS: TaskFiltersView = { status: 'all', kind: 'all', search: '', page: 1, size: 20 }
export const ACTIVE_TASK_STATES: readonly TaskCardStatus[] = ['queued', 'running', 'cancel_requested']

export function isTaskActive(status: TaskCardStatus) { return ACTIVE_TASK_STATES.includes(status) }
export function taskHasActivity(task: TaskCardView) { return isTaskActive(task.status) || task.hasActiveDescendants === true }

export function taskStatusLabel(task: TaskCardView) {
  if (task.status === 'succeeded' && task.kind === 'ingest') {
    if (task.documentPublication === 'draft' && task.reviewReady) return '提取完成 · 待发布'
    if (task.documentPublication === 'published') return '提取完成 · 已发布'
    return '提取完成'
  }
  const labels: Record<TaskCardStatus, string> = {
    queued: '排队中', running: '处理中', succeeded: '已完成', partial_failed: '部分失败',
    failed: '处理失败', cancel_requested: '正在取消', cancelled: '已取消', interrupted: '处理已中断',
  }
  return labels[task.status]
}

export const TASK_KIND_LABELS: Record<TaskCardKind, string> = {
  ingest: '试卷提取', generate: '答案生成', answer_ocr: '图片答案识别', verify: '答案校验',
  map_standard: '标准答案匹配', other: '后台处理',
}

/** A missing operation is its own legacy row, never a fabricated shared batch. */
export function groupTaskCards(tasks: readonly TaskCardView[]): TaskOperationView[] {
  const groups = new Map<string, { operationId: string | null; operationIds: Set<string>; tasks: TaskCardView[] }>()
  const seen = new Set<string>()
  for (const task of tasks) {
    if (seen.has(task.id)) continue
    seen.add(task.id)
    const operationId = task.rootOperationId ?? task.operationId
    const key = operationId ? `operation:${operationId}` : `task:${task.id}`
    let group = groups.get(key)
    if (!group) {
      group = { operationId, operationIds: new Set(), tasks: [] }
      groups.set(key, group)
    }
    if (task.operationId) group.operationIds.add(task.operationId)
    if (task.rootOperationId) group.operationIds.add(task.rootOperationId)
    group.tasks.push(task)
  }
  return [...groups.entries()].map(([key, group]) => ({
    key, operationId: group.operationId, operationIds: [...group.operationIds], tasks: group.tasks,
    label: group.operationId ? '操作批次' : '历史独立任务',
  }))
}
