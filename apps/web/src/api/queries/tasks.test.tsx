import { act, cleanup, renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_TASK_FILTERS } from '../../components/tasks/taskView'
import { fixtureDetail, fixturePage, fixtureTask } from '../../components/tasks/taskFixtures.test-support'
import { taskPaths, taskQueryKeys, useTaskAction, useTaskDetail, useTasks } from './tasks'
import type { TaskGateway } from './tasks'

afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks() })

function fixture() {
  vi.spyOn(document, 'hasFocus').mockReturnValue(true)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })
  const gateway: TaskGateway = {
    list: vi.fn(async () => fixturePage()),
    detail: vi.fn(async () => fixtureDetail()),
    action: vi.fn(async (request) => ({ operationId: 'operation-fixture', taskId: request.taskId })),
  }
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  return { gateway, wrapper, client }
}

describe('task query ports (explicit fixture gateway, no HTTP)', () => {
  it('does not request or return fixture data when no real gateway has been supplied', () => {
    const { wrapper } = fixture()
    const query = renderHook(() => useTasks(undefined, DEFAULT_TASK_FILTERS), { wrapper })
    expect(query.result.current.fetchStatus).toBe('idle')
    expect(query.result.current.data).toBeUndefined()
  })

  it('shares one list query across consumers and forwards the controlled filter and AbortSignal', async () => {
    const { gateway, wrapper } = fixture()
    renderHook(() => useTasks(gateway, DEFAULT_TASK_FILTERS), { wrapper })
    const second = renderHook(() => useTasks(gateway, DEFAULT_TASK_FILTERS), { wrapper })
    await waitFor(() => expect(second.result.current.data).toBeDefined())
    expect(gateway.list).toHaveBeenCalledTimes(1)
    expect(vi.mocked(gateway.list).mock.calls[0][0]).toEqual(DEFAULT_TASK_FILTERS)
    expect(vi.mocked(gateway.list).mock.calls[0][1]).toBeInstanceOf(AbortSignal)
  })

  it('loads details only after a task is selected', async () => {
    const { gateway, wrapper } = fixture()
    const query = renderHook(({ taskId }: { taskId?: string }) => useTaskDetail(gateway, taskId), { wrapper, initialProps: {} })
    expect(gateway.detail).not.toHaveBeenCalled()
    query.rerender({ taskId: 'task-fixture' })
    await waitFor(() => expect(query.result.current.data).toBeDefined())
    expect(gateway.detail).toHaveBeenCalledWith('task-fixture', expect.any(AbortSignal))
  })

  it('stops polling a terminal list and detail instead of polling every historical row', async () => {
    vi.useFakeTimers()
    const { gateway, wrapper } = fixture()
    vi.mocked(gateway.list).mockResolvedValue(fixturePage([fixtureTask({ status: 'succeeded' })]))
    vi.mocked(gateway.detail).mockResolvedValue(fixtureDetail(fixtureTask({ status: 'cancelled' })))
    renderHook(() => useTasks(gateway, DEFAULT_TASK_FILTERS), { wrapper })
    renderHook(() => useTaskDetail(gateway, 'task-fixture'), { wrapper })
    await act(async () => { await vi.advanceTimersByTimeAsync(20_000) })
    expect(gateway.list).toHaveBeenCalledTimes(1)
    expect(gateway.detail).toHaveBeenCalledTimes(1)
  })

  it('polls active lists every 2.5 seconds and slows to 15 seconds after visibility changes', async () => {
    vi.useFakeTimers()
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
    const { gateway, wrapper } = fixture()
    renderHook(() => useTasks(gateway, DEFAULT_TASK_FILTERS), { wrapper })
    await act(async () => { await vi.advanceTimersByTimeAsync(2501) })
    expect(gateway.list).toHaveBeenCalledTimes(2)
    visibility.mockReturnValue('hidden')
    act(() => document.dispatchEvent(new Event('visibilitychange')))
    await act(async () => { await vi.advanceTimersByTimeAsync(14_000) })
    expect(gateway.list).toHaveBeenCalledTimes(2)
    await act(async () => { await vi.advanceTimersByTimeAsync(1001) })
    expect(gateway.list).toHaveBeenCalledTimes(3)
  })

  it('also reduces polling on window blur while the document remains visible', async () => {
    vi.useFakeTimers()
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible')
    const { gateway, wrapper } = fixture()
    renderHook(() => useTasks(gateway, DEFAULT_TASK_FILTERS), { wrapper })
    await act(async () => { await vi.advanceTimersByTimeAsync(1) })
    expect(gateway.list).toHaveBeenCalledTimes(1)
    act(() => window.dispatchEvent(new Event('blur')))
    await act(async () => { await vi.advanceTimersByTimeAsync(14_000) })
    expect(gateway.list).toHaveBeenCalledTimes(1)
    await act(async () => { await vi.advanceTimersByTimeAsync(1001) })
    expect(gateway.list).toHaveBeenCalledTimes(2)
  })

  it('invalidates unified queries after cancellation acceptance without optimistically claiming cancelled', async () => {
    const { gateway, wrapper, client } = fixture()
    const data = fixturePage()
    client.setQueryData(taskQueryKeys.list(DEFAULT_TASK_FILTERS), data)
    const query = renderHook(() => useTaskAction(gateway), { wrapper })
    const request = { taskId: 'task-fixture', action: 'cancel' as const, failedUnitsOnly: true as const,
      acknowledgePossibleCharge: false, clientIdempotencyKey: 'FIXTURE-IDEMPOTENCY' }
    await act(async () => { await query.result.current.mutateAsync(request) })
    expect(gateway.action).toHaveBeenCalledWith(request)
    expect(client.getQueryData(taskQueryKeys.list(DEFAULT_TASK_FILTERS))).toEqual(data)
    expect(client.getQueryState(taskQueryKeys.list(DEFAULT_TASK_FILTERS))?.isInvalidated).toBe(true)
  })

  it('uses the new task/operation routes and encodes IDs without a second /api prefix', () => {
    expect(taskPaths.detail('task/a')).toBe('/tasks/task%2Fa')
    expect(taskPaths.operation('op a')).toBe('/operations/op%20a')
    expect(taskPaths.cancel('task')).toBe('/tasks/task/cancel')
    expect(taskPaths.retry('task')).toBe('/tasks/task/retry')
  })
})
