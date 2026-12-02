import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiFetch, ApiError, redactSensitiveText } from '../client'
import type { components } from '../types'
import { businessRangeToUtc, parseApiTime } from '../../utils/time'
import { anchoredServerNow, taskPageHasActive, taskPollInterval } from '../../components/tasks/taskProgress'
import { groupTaskCards, isTaskActive, taskHasActivity } from '../../components/tasks/taskView'
import { useTaskPageVisible } from '../../components/tasks/useTaskClock'
import type { TaskActionView, TaskCardView, TaskClockAnchor, TaskDetailView, TaskFiltersView, TaskPageView } from '../../components/tasks/taskView'

/** Boundary for the generated-DTO adapter. These are UI views, not a second TaskOut schema. */
export type TaskGateway = {
  list(filters: TaskFiltersView, signal: AbortSignal): Promise<TaskPageView>
  detail(taskId: string, signal: AbortSignal): Promise<TaskDetailView>
  action(request: TaskActionView): Promise<{ operationId: string | null; taskId: string }>
}

export const taskQueryKeys = {
  all: ['tasks'] as const,
  list: (filters: TaskFiltersView) => ['tasks', 'list', filters] as const,
  detail: (taskId?: string) => ['tasks', 'detail', taskId] as const,
  operation: (operationId?: string) => ['tasks', 'operation', operationId] as const,
}

const pollAllowed = (error: Error | null) => !(error instanceof ApiError && [401, 403, 404].includes(error.status))

export function useTasks(gateway: TaskGateway | undefined, filters: TaskFiltersView) {
  const visible = useTaskPageVisible()
  return useQuery<TaskPageView, Error>({
    queryKey: taskQueryKeys.list(filters),
    queryFn: ({ signal }) => gateway!.list(filters, signal),
    enabled: Boolean(gateway),
    retry: false,
    placeholderData: keepPreviousData,
    refetchInterval: (query) => taskPollInterval(pollAllowed(query.state.error) && Boolean(query.state.data &&
      (query.state.data.hasActiveTasks ?? taskPageHasActive(query.state.data.groups))), visible),
    refetchIntervalInBackground: true,
  })
}

export function useTaskDetail(gateway: TaskGateway | undefined, taskId?: string) {
  const visible = useTaskPageVisible()
  return useQuery<TaskDetailView, Error>({
    queryKey: taskQueryKeys.detail(taskId),
    queryFn: ({ signal }) => gateway!.detail(taskId!, signal),
    enabled: Boolean(gateway && taskId),
    retry: false,
    refetchInterval: (query) => taskPollInterval(pollAllowed(query.state.error) && Boolean(query.state.data &&
      (taskHasActivity(query.state.data.task) || (query.state.data.children?.active ?? 0) > 0)), visible),
    refetchIntervalInBackground: true,
  })
}

export function useTaskAction(gateway: TaskGateway | undefined) {
  const queryClient = useQueryClient()
  return useMutation<{ operationId: string | null; taskId: string }, Error, TaskActionView>({
    mutationFn: (request) => {
      if (!gateway) throw new Error('任务 API 尚未接通。')
      return gateway.action(request)
    },
    retry: false,
    // A successful cancel request is not a cancelled task. Never optimistically write a terminal state.
    onSuccess: () => { void queryClient.invalidateQueries({ queryKey: taskQueryKeys.all }) },
  })
}

export const taskPaths = {
  list: '/tasks',
  detail: (taskId: string) => `/tasks/${encodeURIComponent(taskId)}`,
  operation: (operationId: string) => `/operations/${encodeURIComponent(operationId)}`,
  cancel: (taskId: string) => `/tasks/${encodeURIComponent(taskId)}/cancel`,
  retry: (taskId: string) => `/tasks/${encodeURIComponent(taskId)}/retry`,
} as const

type ApiTask = components['schemas']['TaskOut']
type ApiTaskPage = components['schemas']['TaskListOut']

const TASK_STATES = new Set<ApiTask['status']>([
  'queued', 'running', 'succeeded', 'partial_failed', 'failed', 'cancel_requested', 'cancelled', 'interrupted',
])
const STAGE_LABELS: Partial<Record<ApiTask['stage'], string>> = {
  queued: '排队等待', upload: '保存原卷', preprocess: '准备原卷', layout: '分析版面', ink: '整理手写痕迹',
  render: '渲染原卷页面', detect: '识别科目', clean: '整理页面', extract: '提取题目', recognize: '识别内容',
  assemble: '整理题目结构', draft: '保存内容草稿', import: '保存试卷', read: '读取内容', compare: '核对内容',
  tag: '整理知识点', analyze: '生成答案与解析', generate: '生成答案与解析', ocr: '识别图片答案',
  verify: '校验答案', apply: '保存处理结果', review: '准备校验内容', complete: '处理结束', done: '处理结束',
}
const UNIT_LABELS: Record<string, string> = {
  page: '页', pages: '页', problem: '题', problems: '题', question: '题', questions: '题',
  image: '张图片', images: '张图片', file: '个文件', files: '个文件', task: '个子任务', tasks: '个子任务',
}

function objectOf(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null
}
const stringOrNull = (value: unknown): string | null => typeof value === 'string' && value.trim() ? value : null
const countOrNull = (value: unknown): number | null => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0 ? value : null
const secondsOrNull = (value: unknown): number | null => typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null
const progressOrNull = (value: unknown): number | null => typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 1 ? value : null
const timeMs = (value: unknown) => typeof value === 'string' ? parseApiTime(value)?.getTime() ?? null : null

function taskKind(kind: string): TaskCardView['kind'] {
  switch (kind) {
    case 'ingest': case 'extract': case 'exam': case 'selective_extract': return 'ingest'
    case 'generate': case 'analyze': case 'analysis': case 'analyze_problem': case 'analyze_document': return 'generate'
    case 'recognize': case 'answer_recognize': case 'answer_ocr': case 'ocr': return 'answer_ocr'
    case 'verify': case 'answer_verify': return 'verify'
    case 'map_standard': return 'map_standard'
    default: return 'other'
  }
}

function teacherError(error: unknown) {
  if (typeof error !== 'string' || !error.trim()) return null
  const line = redactSensitiveText(error).split(/\r?\n/).find((value) => value.trim()) ?? ''
  return /^\s*(?:Traceback|File ")/.test(line) ? '处理失败，请在详情日志中查看原因。' : line.slice(0, 1000)
}

function assertTask(task: ApiTask) {
  if (!task || !stringOrNull(task.id) || typeof task.kind !== 'string' || !TASK_STATES.has(task.status) ||
      typeof task.stage !== 'string' || typeof task.source_name !== 'string' || timeMs(task.created_at) === null) {
    throw new ApiError('服务器任务响应与当前契约不一致，请刷新或稍后重试。', 200, { code: 'INVALID_RESPONSE' })
  }
}

/** B3's explicitly agreed detail keys only. Neither legacy progress nor filename determines readiness. */
export function taskCardView(task: ApiTask, sampledAtMs: number | null): TaskCardView {
  assertTask(task)
  const detail = objectOf(task.detail) ?? {}
  const run = task.current_run && task.current_run.job_id === task.id &&
    (!task.current_run_id || task.current_run.id === task.current_run_id) ? task.current_run : null
  const units = task.work_units ?? run?.work_units
  const unitsKnown = detail.work_units_known !== false
  const timingKnown = detail.timing_known !== false
  const unitType = unitsKnown ? stringOrNull(units?.unit_type) : null
  const estimate = task.estimate
  const publication = detail.publication_status === 'draft' || detail.publication_status === 'published' ? detail.publication_status : null
  const position = countOrNull(detail.queue_position)
  const activeChildren = [task.children_summary?.queued, task.children_summary?.running,
    task.children_summary?.cancel_requested].map(countOrNull)
  const hasActiveDescendants = activeChildren.some((count) => count !== null && count > 0) ? true
    : activeChildren.every((count) => count !== null) ? false : null
  return {
    id: task.id, operationId: stringOrNull(task.operation_id), rootOperationId: stringOrNull(detail.root_operation_id),
    runId: stringOrNull(task.current_run_id) ?? stringOrNull(run?.id), kind: taskKind(task.kind),
    sourceName: typeof task.source_name === 'string' ? task.source_name : '', subjectLabel: stringOrNull(task.subject),
    status: task.status, stageLabel: STAGE_LABELS[task.stage] ?? null,
    documentId: stringOrNull(task.document_id), documentPublication: publication,
    reviewReady: typeof detail.review_ready === 'boolean' ? detail.review_ready : null,
    work: {
      unitLabel: unitType ? UNIT_LABELS[unitType] ?? '单元' : null,
      total: unitsKnown ? countOrNull(units?.total) : null,
      succeeded: unitsKnown ? countOrNull(units?.succeeded) : null,
      failed: unitsKnown ? countOrNull(units?.failed) : null,
      skipped: unitsKnown ? countOrNull(units?.skipped) : null,
    },
    problemCount: countOrNull(detail.extracted_problem_count), queuePosition: position !== null && position > 0 ? position : null,
    timing: {
      // A known current run with null timestamps must not borrow an older Job's timestamps.
      queuedAtMs: timingKnown ? timeMs(run ? run.queued_at : task.queued_at) : null,
      startedAtMs: timingKnown ? timeMs(run ? run.started_at : task.started_at) : null,
      finishedAtMs: timingKnown ? timeMs(run ? run.finished_at : task.finished_at) : null, sampledAtMs,
      elapsedSeconds: timingKnown ? secondsOrNull(task.elapsed_seconds) : null,
      queueWaitSeconds: timingKnown ? secondsOrNull(task.queue_wait_seconds) : null,
    },
    estimate: {
      quality: estimate?.quality === 'history' || estimate?.quality === 'fallback' ? estimate.quality : 'unknown',
      displayProgress: progressOrNull(estimate?.display_progress), realProgress: progressOrNull(estimate?.real_progress),
      remainingLowSeconds: secondsOrNull(estimate?.remaining_low_seconds), remainingHighSeconds: secondsOrNull(estimate?.remaining_high_seconds),
      estimatedStartAtMs: timeMs(estimate?.estimated_start_at), estimatedFinishAtMs: timeMs(estimate?.estimated_finish_at),
      sampleCount: countOrNull(estimate?.sample_count),
    },
    error: teacherError(task.error), hasActiveDescendants, canCancel: isTaskActive(task.status) && task.status !== 'cancel_requested',
    canRetry: publication !== 'published' && ['failed', 'partial_failed', 'cancelled', 'interrupted'].includes(task.status),
  }
}

/** FilterSpec currently supports single job_status, operation_id and UTC boundaries. */
export function taskListQuery(filters: TaskFiltersView): URLSearchParams {
  const params = new URLSearchParams({ page: String(filters.page), size: String(filters.size), include_descendants: 'true' })
  if (filters.operationId) params.set('operation_id', filters.operationId)
  if (filters.status !== 'all' && filters.status !== 'active' && filters.status !== 'attention') params.set('job_status', filters.status)
  if (filters.startDate || filters.endDate) {
    if (!filters.startDate || !filters.endDate) throw new ApiError('请同时选择开始和结束日期。', 422, { code: 'INVALID_DATE_RANGE' })
    try {
      const range = businessRangeToUtc(filters.startDate, filters.endDate)
      params.set('start', range.start); params.set('end', range.end)
    } catch (error) {
      throw new ApiError(error instanceof Error ? error.message : '日期范围无效。', 422, { code: 'INVALID_DATE_RANGE' })
    }
  }
  return params
}

function matchesPageFilters(task: TaskCardView, filters: TaskFiltersView) {
  if (filters.status === 'active' && !taskHasActivity(task)) return false
  if (filters.status === 'attention' && !['failed', 'partial_failed', 'interrupted'].includes(task.status)) return false
  if (filters.kind !== 'all' && task.kind !== filters.kind) return false
  return !filters.search.trim() || task.sourceName.toLowerCase().includes(filters.search.trim().toLowerCase())
}

export function taskPageView(page: ApiTaskPage, receivedAtMs: number, filters: TaskFiltersView): TaskPageView {
  const serverNowMs = timeMs(page?.server_now)
  if (!page || !Array.isArray(page.items) || serverNowMs === null || countOrNull(page.total) === null ||
      countOrNull(page.page) === null || page.page < 1 || countOrNull(page.size) === null || page.size < 1) {
    throw new ApiError('服务器任务列表或时间响应无效，请稍后重试。', 200, { code: 'INVALID_RESPONSE' })
  }
  const tasks = page.items.map((task) => taskCardView(task, serverNowMs))
  const validPools = Array.isArray(page.pools) && page.pools.length > 0 &&
    page.pools.every((pool) => countOrNull(pool.queued) !== null && countOrNull(pool.running) !== null)
  return {
    groups: groupTaskCards(tasks.filter((task) => matchesPageFilters(task, filters))),
    totalTasks: page.total, page: page.page, size: page.size, clock: { serverNowMs, receivedAtMs },
    queueCounts: validPools ? {
      queued: page.pools!.reduce((total, pool) => total + pool.queued, 0),
      running: page.pools!.reduce((total, pool) => total + pool.running, 0),
    } : null,
    hasActiveTasks: tasks.some(taskHasActivity),
    pageLocalFilters: filters.status === 'active' || filters.status === 'attention' || filters.kind !== 'all' || Boolean(filters.search.trim()),
  }
}

export function taskDetailView(task: ApiTask, clock: TaskClockAnchor | null): TaskDetailView {
  const card = taskCardView(task, clock?.serverNowMs ?? null)
  const run = task.current_run?.id === card.runId ? task.current_run : null
  const summary = task.children_summary
  const counts = summary && [summary.total, summary.succeeded, summary.failed, summary.partial_failed,
    summary.queued, summary.running, summary.cancel_requested]
  const childrenKnown = counts && counts.every((value) => countOrNull(value) !== null)
  return {
    task: card, clock, runCount: Array.isArray(task.runs) ? task.runs.length : null,
    stageTimings: (run?.stage_timings ?? []).map((stage) => ({
      label: STAGE_LABELS[stage.stage as ApiTask['stage']] ?? '处理阶段', durationSeconds: secondsOrNull(stage.duration_seconds),
    })),
    children: childrenKnown ? { total: summary!.total!, succeeded: summary!.succeeded!,
      failed: summary!.failed! + summary!.partial_failed!,
      active: summary!.queued! + summary!.running! + summary!.cancel_requested! } : null,
  }
}

export function createTaskGateway(options: { now?: () => number } = {}): TaskGateway {
  const now = options.now ?? (() => Date.now())
  let latestClock: TaskClockAnchor | null = null
  return {
    async list(filters, signal) {
      const page = await apiFetch<ApiTaskPage>(`${taskPaths.list}?${taskListQuery(filters)}`, { signal, notifyOnError: false })
      const view = taskPageView(page, now(), filters)
      latestClock = view.clock
      return view
    },
    async detail(taskId, signal) {
      const task = await apiFetch<ApiTask>(taskPaths.detail(taskId), { signal, notifyOnError: false })
      assertTask(task)
      if (task.id !== taskId) throw new ApiError('服务器任务详情身份不一致。', 200, { code: 'INVALID_RESPONSE' })
      const receivedAtMs = now()
      const serverNowMs = timeMs(objectOf(task.detail)?.server_now)
      const clock = serverNowMs !== null ? { serverNowMs, receivedAtMs } : latestClock
        ? { serverNowMs: anchoredServerNow(latestClock, receivedAtMs), receivedAtMs } : null
      return taskDetailView(task, clock)
    },
    async action(request) {
      const body: components['schemas']['TaskRetryIn'] = {
        acknowledge_possible_charge: request.acknowledgePossibleCharge,
        failed_units_only: request.failedUnitsOnly, client_idempotency_key: request.clientIdempotencyKey,
      }
      const task = await apiFetch<ApiTask>(request.action === 'cancel' ? taskPaths.cancel(request.taskId) : taskPaths.retry(request.taskId), {
        method: 'POST', ...(request.action === 'retry' ? { body: JSON.stringify(body) } : {}), notifyOnError: false,
      })
      assertTask(task)
      if (request.action === 'cancel' && task.id !== request.taskId) throw new ApiError('取消任务回执身份不一致。', 200, { code: 'INVALID_RESPONSE' })
      return { operationId: stringOrNull(task.operation_id), taskId: task.id }
    },
  }
}

export async function readOperation(operationId: string, signal?: AbortSignal): Promise<components['schemas']['OperationOut']> {
  const operation = await apiFetch<components['schemas']['OperationOut']>(taskPaths.operation(operationId), { signal, notifyOnError: false })
  if (operation?.id !== operationId) throw new ApiError('服务器操作回执身份不一致。', 200, { code: 'INVALID_RESPONSE' })
  return operation
}

export const defaultTaskGateway = createTaskGateway()
