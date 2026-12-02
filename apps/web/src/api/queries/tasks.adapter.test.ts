import { afterEach, describe, expect, it, vi } from 'vitest'
import { clearCredentials, setCredentials } from './auth'
import { createTaskGateway, readOperation, taskCardView, taskDetailView, taskListQuery, taskPageView } from './tasks'
import { DEFAULT_TASK_FILTERS } from '../../components/tasks/taskView'
import { elapsedTaskSeconds, taskProgressView } from '../../components/tasks/taskProgress'
import { defaultTaskFormatters } from '../../components/tasks/taskFormatters'
import { API_FIXTURE_NOW, apiOperationFixture, apiRunFixture, apiTaskFixture, apiTaskListFixture } from '../../components/tasks/apiFixtures.test-support'
import type { components } from '../types'

afterEach(() => { clearCredentials(); vi.unstubAllGlobals() })
const serverNow = Date.parse(API_FIXTURE_NOW)
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

describe('M0 typed task adapter (mock HTTP, no API/AI)', () => {
  it('reads real DTO counters/estimates and only the agreed B3 readiness/publication keys', () => {
    const task = apiTaskFixture({ status: 'succeeded', current_run: null, finished_at: API_FIXTURE_NOW,
      detail: { queue_position: 3, extracted_problem_count: 27, publication_status: 'draft', review_ready: true, root_operation_id: 'root-api-fixture' } })
    const view = taskCardView(task, serverNow)
    expect(view).toMatchObject({ problemCount: 27, queuePosition: 3, documentPublication: 'draft', reviewReady: true,
      rootOperationId: 'root-api-fixture', work: { unitLabel: '页', total: 10, succeeded: 4, failed: 1, skipped: 1 } })
    expect(view.estimate).toMatchObject({ quality: 'history', displayProgress: 0.64, realProgress: 0.6, sampleCount: 23 })
    expect(elapsedTaskSeconds(view, serverNow + 900_000)).toBe(60)
  })

  it('does not infer missing counters/readiness from file size, old metadata, stage or legacy progress', () => {
    const view = taskCardView(apiTaskFixture({ status: 'succeeded', stage: 'review', progress: 1, estimate: undefined,
      work_units: undefined, current_run: null, detail: { problem_count: 99, file_size: 999_999, status: 'review', analysis_source: 'ai' } }), serverNow)
    expect(view).toMatchObject({ problemCount: null, queuePosition: null, documentPublication: null, reviewReady: null,
      work: { unitLabel: null, total: null, succeeded: null, failed: null, skipped: null } })
    expect(view.estimate).toMatchObject({ quality: 'unknown', displayProgress: null, remainingLowSeconds: null, sampleCount: null })
  })

  it('respects explicitly unknown legacy timing/work facts rather than presenting default zeros as measurements', () => {
    const view = taskCardView(apiTaskFixture({ detail: { timing_known: false, work_units_known: false } }), serverNow)
    expect(view.timing.startedAtMs).toBeNull(); expect(view.timing.elapsedSeconds).toBeNull()
    expect(view.work.succeeded).toBeNull(); expect(view.work.total).toBeNull()
    expect(elapsedTaskSeconds(view, serverNow)).toBeNull()
  })

  it('preserves unknown values instead of coercing malformed detail strings/zero-based positions', () => {
    const view = taskCardView(apiTaskFixture({ detail: { queue_position: 0, extracted_problem_count: '27', publication_status: 'confirmed', review_ready: 'true' } }), serverNow)
    expect(view.queuePosition).toBeNull(); expect(view.problemCount).toBeNull()
    expect(view.documentPublication).toBeNull(); expect(view.reviewReady).toBeNull()
  })

  it('does not borrow an older execution start when the current queued run has not started', () => {
    const run = apiRunFixture({ id: 'new-run', status: 'queued', started_at: null, finished_at: null })
    const view = taskCardView(apiTaskFixture({ status: 'queued', current_run: run, current_run_id: run.id,
      elapsed_seconds: null, started_at: '2026-12-01T00:00:00Z' }), serverNow)
    expect(view.timing.startedAtMs).toBeNull()
    expect(elapsedTaskSeconds(view, serverNow)).toBeNull()
    expect(taskProgressView(view).value).toBe(0)
  })

  it('groups retries using the explicit root operation and keeps server pagination/counts intact', () => {
    const first = apiTaskFixture()
    const retry = apiTaskFixture({ id: 'retry-task', operation_id: 'retry-operation', detail: { root_operation_id: first.operation_id } })
    const view = taskPageView(apiTaskListFixture([first, retry], { total: 83, page: 2, size: 20 }), 100, DEFAULT_TASK_FILTERS)
    expect(view.groups).toHaveLength(1)
    expect(view.groups[0].operationIds).toEqual(['api-operation-fixture', 'retry-operation'])
    expect(view.totalTasks).toBe(83); expect(view.page).toBe(2)
    expect(view.queueCounts).toEqual({ queued: 2, running: 3 })
  })

  it('keeps polling a completed parent while explicitly reported descendants remain active', () => {
    const page = taskPageView(apiTaskListFixture([apiTaskFixture({ status: 'succeeded', finished_at: API_FIXTURE_NOW,
      children_summary: { total: 2, queued: 0, running: 1, cancel_requested: 0, succeeded: 1,
        failed: 0, partial_failed: 0, cancelled: 0, interrupted: 0 } })]), 100, DEFAULT_TASK_FILTERS)
    expect(page.hasActiveTasks).toBe(true)
    expect(page.groups[0].tasks[0].status).toBe('succeeded')
    expect(page.groups[0].tasks[0].hasActiveDescendants).toBe(true)
  })

  it('clearly marks page-local filters, retains the unfiltered total and does not stop hidden active data polling', () => {
    const view = taskPageView(apiTaskListFixture([apiTaskFixture()], { total: 80 }), 100,
      { ...DEFAULT_TASK_FILTERS, kind: 'verify', search: 'not-in-this-page' })
    expect(view.groups).toHaveLength(0)
    expect(view.pageLocalFilters).toBe(true); expect(view.totalTasks).toBe(80); expect(view.hasActiveTasks).toBe(true)
    const params = taskListQuery({ ...DEFAULT_TASK_FILTERS, status: 'active', kind: 'verify', search: 'not-in-this-page' })
    expect(params.has('job_status')).toBe(false); expect(params.has('kind')).toBe(false); expect(params.has('search')).toBe(false)
  })

  it('does not turn missing/invalid pool snapshots into zero queued/running counts', () => {
    expect(taskPageView(apiTaskListFixture([], { pools: [] }), 100, DEFAULT_TASK_FILTERS).queueCounts).toBeNull()
    expect(taskPageView(apiTaskListFixture([], { pools: undefined }), 100, DEFAULT_TASK_FILTERS).queueCounts).toBeNull()
  })

  it('uses shared GMT+8 half-open date boundaries and exact single job_status filters', () => {
    const params = taskListQuery({ ...DEFAULT_TASK_FILTERS, status: 'partial_failed', operationId: 'op/a b',
      startDate: '2026-11-30', endDate: '2026-12-02' })
    expect(params.get('start')).toBe('2026-11-29T16:00:00.000Z')
    expect(params.get('end')).toBe('2026-12-02T16:00:00.000Z')
    expect(params.get('job_status')).toBe('partial_failed'); expect(params.get('operation_id')).toBe('op/a b')
    expect(() => taskListQuery({ ...DEFAULT_TASK_FILTERS, startDate: '2026-12-02' })).toThrow('同时选择')
    expect(() => taskListQuery({ ...DEFAULT_TASK_FILTERS, startDate: '2026-12-02', endDate: '2026-12-01' })).toThrow('结束日期')
  })

  it('formats all server instants through the shared GMT+8 helper, including explicit offsets', () => {
    const first = taskCardView(apiTaskFixture({ current_run: null, started_at: '2026-12-02T02:29:00Z' }), serverNow)
    const offset = taskCardView(apiTaskFixture({ current_run: null, started_at: '2026-12-02T10:29:00+08:00' }), serverNow)
    expect(first.timing.startedAtMs).toBe(offset.timing.startedAtMs)
    expect(defaultTaskFormatters.dateTime(serverNow)).toBe('2026-12-02 10:30')
    expect(defaultTaskFormatters.duration(62)).toBe('1 分 2 秒')
  })

  it('authenticates /tasks and /operations through the shared client and forwards AbortSignal', async () => {
    setCredentials('FIXTURE_USER', 'FIXTURE_PASSWORD')
    const fetch = vi.fn(async (path: RequestInfo | URL, _init?: RequestInit) =>
      json(String(path).startsWith('/api/operations/') ? apiOperationFixture() : apiTaskListFixture()))
    vi.stubGlobal('fetch', fetch)
    const gateway = createTaskGateway({ now: () => 123 })
    const signal = new AbortController().signal
    const view = await gateway.list(DEFAULT_TASK_FILTERS, signal)
    expect(view.clock).toEqual({ serverNowMs: serverNow, receivedAtMs: 123 })
    expect(fetch.mock.calls[0][0]).toMatch(/^\/api\/tasks\?/)
    expect(fetch.mock.calls[0][1]?.signal).toBe(signal)
    expect(new Headers(fetch.mock.calls[0][1]?.headers).get('Authorization')).toBe(`Basic ${btoa('FIXTURE_USER:FIXTURE_PASSWORD')}`)
    await readOperation('api-operation-fixture', signal)
    expect(fetch.mock.calls[1][0]).toBe('/api/operations/api-operation-fixture')
  })

  it('does not substitute the local clock when a detail has no server clock or previous anchor', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(apiTaskFixture({ detail: {} }))))
    const detail = await createTaskGateway({ now: () => 100 }).detail('api-task-fixture', new AbortController().signal)
    expect(detail.clock).toBeNull(); expect(detail.task.timing.sampledAtMs).toBeNull()
    expect(elapsedTaskSeconds(detail.task, null)).toBe(60)
  })

  it('uses detail.server_now or a real previous server anchor to cancel local clock skew', async () => {
    let localNow = 100
    const fetch = vi.fn(async (path: RequestInfo | URL) => json(String(path).includes('?') ? apiTaskListFixture() : apiTaskFixture({ detail: {} })))
    vi.stubGlobal('fetch', fetch)
    const gateway = createTaskGateway({ now: () => localNow })
    await gateway.list(DEFAULT_TASK_FILTERS, new AbortController().signal)
    localNow = 2100
    const detail = await gateway.detail('api-task-fixture', new AbortController().signal)
    expect(detail.clock?.serverNowMs).toBe(serverNow + 2000)
    expect(elapsedTaskSeconds(detail.task, detail.clock!.serverNowMs)).toBe(62)
  })

  it('sends typed retry acknowledgement/failed-only/idempotency and uses returned new operation/job IDs', async () => {
    const fetch = vi.fn(async (_path: RequestInfo | URL, _init?: RequestInit) =>
      json(apiTaskFixture({ id: 'new-job', operation_id: 'new-operation', status: 'queued' }), 202))
    vi.stubGlobal('fetch', fetch)
    const result = await createTaskGateway().action({ taskId: 'api-task-fixture', action: 'retry', failedUnitsOnly: true,
      acknowledgePossibleCharge: true, clientIdempotencyKey: 'FIXTURE-STABLE-KEY' })
    expect(fetch.mock.calls[0][0]).toBe('/api/tasks/api-task-fixture/retry')
    expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({ acknowledge_possible_charge: true,
      failed_units_only: true, client_idempotency_key: 'FIXTURE-STABLE-KEY' })
    expect(result).toEqual({ operationId: 'new-operation', taskId: 'new-job' })
  })

  it('cancels through the unified task route without an optimistic cancelled state or legacy type routing', async () => {
    const fetch = vi.fn(async (_path: RequestInfo | URL, _init?: RequestInit) => json(apiTaskFixture({ status: 'cancel_requested' }), 202))
    vi.stubGlobal('fetch', fetch)
    await createTaskGateway().action({ taskId: 'api-task-fixture', action: 'cancel', failedUnitsOnly: true,
      acknowledgePossibleCharge: false, clientIdempotencyKey: 'FIXTURE-STABLE-KEY' })
    expect(fetch.mock.calls[0][0]).toBe('/api/tasks/api-task-fixture/cancel')
    expect(fetch.mock.calls[0][1]?.body).toBeUndefined()
  })

  it('rejects invalid server clocks and strips raw stack/credential text from the main task card', () => {
    expect(() => taskPageView(apiTaskListFixture([], { server_now: 'invalid' }), 100, DEFAULT_TASK_FILTERS)).toThrow('响应无效')
    const trace = taskCardView(apiTaskFixture({ error: 'Traceback (most recent call last):\nFile /private/fixture.py' }), serverNow)
    expect(trace.error).toBe('处理失败，请在详情日志中查看原因。')
    const privateError = taskCardView(apiTaskFixture({ error: 'fixture api_key=sk-FixtureSecretKey123 failed' }), serverNow)
    expect(privateError.error).not.toContain('sk-FixtureSecretKey123')
    expect(taskDetailView(apiTaskFixture({ runs: undefined }), null).runCount).toBeNull()
  })

  it('rejects an old grouped Operation payload rather than masquerading it as a real Job card', () => {
    const invalid = apiOperationFixture() as unknown as components['schemas']['TaskOut']
    expect(() => taskCardView(invalid, serverNow)).toThrow('当前契约不一致')
  })
})
