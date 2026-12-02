import { act, cleanup, renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider, type QueryObserverOptions } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'
import { appendTaskEventPage, fetchTaskEvents, mergeTaskEvents, useTaskEvents } from './logs'
import { eventFixture } from '../../components/observability/__tests__/fixtures'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })
describe('stable incremental task event query', () => {
  it('deduplicates by global ID and sorts deterministically', () => {
    const events = mergeTaskEvents([eventFixture(2), eventFixture(1)], [eventFixture(2, { message: 'updated' }), eventFixture(3)])
    expect(events.map((event) => event.seq)).toEqual([1, 2, 3])
    expect(events[1].message).toBe('updated')
  })

  it('retains history, makes truncation explicit and never guesses the next_seq cursor semantics', () => {
    const first = appendTaskEventPage(undefined, { items: [eventFixture(1), eventFixture(2)], total: 3, page: 1, size: 2, next_seq: 999 }, 2)
    expect(first.hasMore).toBe(true)
    expect(first.afterId).toBe(2)
    const second = appendTaskEventPage(first, { items: [eventFixture(3)], total: 1, page: 1, size: 2, next_seq: 999 }, 2)
    expect(second.events).toHaveLength(3)
    expect(second.hasMore).toBe(false)
    expect(second.total).toBe(3)
    expect(second.afterId).toBe(3)
  })

  it('does not confuse aggregate IDs with colliding or lower child-job seq values', () => {
    const parent = eventFixture(7, { id: 20, job_id: 'parent' })
    const child = eventFixture(1, { id: 21, job_id: 'child' })
    const result = appendTaskEventPage(undefined, { items: [child, parent], total: 2, page: 1, size: 200, next_seq: 999 }, 200)
    expect(result.events.map((event) => event.id)).toEqual([20, 21])
    expect(result.afterId).toBe(21)
    expect(result.events.map((event) => event.seq)).toEqual([7, 1])
  })

  it('uses only the unified /tasks/{id}/events endpoint with after_seq', async () => {
    const mock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ items: [], total: 0, page: 1, size: 200, next_seq: null })))
    vi.stubGlobal('fetch', mock)
    await fetchTaskEvents('job/1', 42, 200)
    expect(mock.mock.calls[0][0]).toBe('/api/tasks/job%2F1/events?after_seq=42&limit=200')
  })

  it('accumulates once in query cache and asks only for events after the last received seq', async () => {
    const page = (seq: number) => new Response(JSON.stringify({ items: [eventFixture(seq)], total: 2, page: 1, size: 200, next_seq: seq }))
    const mock = vi.fn().mockResolvedValueOnce(page(1)).mockResolvedValueOnce(page(2))
    vi.stubGlobal('fetch', mock)
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
    const hook = renderHook(() => useTaskEvents('job-1', false), { wrapper })
    // Track data before refetch, like EventLogViewer's render. React Query's
    // property tracking need not rerender an observer reading only isSuccess.
    await waitFor(() => expect(hook.result.current.data?.events.map((event) => event.seq)).toEqual([1]))
    await act(async () => {
      const refreshed = await hook.result.current.refetch()
      expect(refreshed.data?.events.map((event) => event.seq)).toEqual([1, 2])
    })
    await waitFor(() => expect(hook.result.current.data?.events.map((event) => event.seq)).toEqual([1, 2]))
    expect(mock.mock.calls[0][0]).toContain('after_seq=0')
    expect(mock.mock.calls[1][0]).toContain('after_seq=1')
    const query = client.getQueryCache().getAll()[0]
    const interval = (query.options as QueryObserverOptions).refetchInterval
    expect(typeof interval === 'function' ? interval(query) : interval).toBe(false)
    expect((query.options as QueryObserverOptions).refetchIntervalInBackground).toBe(false)
  })
})
