import { act, cleanup, renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider, type QueryObserverOptions } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ReactNode } from 'react'
import { aiUsageFilterParams, aiUsageKeys, fetchAiUsageRequests, fetchAiUsageSummary, normalizeAiUsageFilters, useAiRequest, useAiUsageRequests, useDownloadRequestDebug, useSaveAiPricing } from './aiUsage'
import { filterSpecFixture, pricingFixture, requestFixture, summaryFixture, REQUEST_ID } from '../../components/observability/__tests__/fixtures'

function harness() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  return { client, wrapper }
}

const response = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
let fetchMock: ReturnType<typeof vi.fn>
beforeEach(() => {
  localStorage.clear()
  fetchMock = vi.fn().mockResolvedValue(response({ items: [requestFixture()], total: 1, page: 1, size: 20, filters: filterSpecFixture() }))
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); vi.useRealTimers(); localStorage.clear() })

describe('unified usage query contracts with offline HTTP fixtures', () => {
  it('uses the identical normalized FilterSpec for summary and requests', async () => {
    const filters = { start: '2026-12-01T16:00:00Z', end: '2026-12-02T16:00:00Z', model: ' model ', provider_name: ' provider ', request_status: 'failed' as const, operation_status: 'succeeded' as const, document_id: 'doc-1', job_id: 'job-1', include_descendants: true }
    fetchMock.mockResolvedValueOnce(response(summaryFixture())).mockResolvedValueOnce(response({ items: [], total: 0, page: 2, size: 50 }))
    await fetchAiUsageSummary(filters, 'day')
    await fetchAiUsageRequests(filters, 2, 50)
    const summary = new URL(fetchMock.mock.calls[0][0], 'https://fixture.invalid').searchParams
    const requests = new URL(fetchMock.mock.calls[1][0], 'https://fixture.invalid').searchParams
    summary.delete('bucket'); requests.delete('page'); requests.delete('size')
    expect([...summary.entries()]).toEqual([...requests.entries()])
    expect(summary.get('request_status')).toBe('failed')
    expect(summary.get('operation_status')).toBe('succeeded')
    expect(summary.get('model')).toBe('model')
    expect(summary.get('time_basis')).toBe('operation_started_at')
  })

  it('does not send empty values, nonexistent filter fields or duplicate API prefixes', async () => {
    expect(normalizeAiUsageFilters({ model: ' ', scene: null })).not.toHaveProperty('model')
    expect(aiUsageFilterParams({}).get('start')).toBeNull()
    await fetchAiUsageRequests({})
    expect(fetchMock.mock.calls[0][0]).toMatch(/^\/api\/ai-usage\/requests\?/)
    expect(fetchMock.mock.calls[0][0]).not.toContain('/api/api/')
    expect(aiUsageKeys.requests({ model: 'model' }, 1, 20)).toEqual(aiUsageKeys.requests({ model: ' model ' }, 1, 20))
    expect(aiUsageKeys.requests({ request_status: 'failed' }, 1, 20)).not.toEqual(aiUsageKeys.requests({ operation_status: 'failed' }, 1, 20))
  })

  it('carries cancellation through the shared client and keeps detail queries lazy', async () => {
    const signal = new AbortController().signal
    await fetchAiUsageRequests({}, 1, 20, signal)
    expect(fetchMock.mock.calls[0][1].signal).toBe(signal)
    fetchMock.mockClear().mockResolvedValue(response(requestFixture()))
    const { wrapper } = harness()
    const detail = renderHook(({ enabled }) => useAiRequest(REQUEST_ID, enabled), { wrapper, initialProps: { enabled: false } })
    expect(fetchMock).not.toHaveBeenCalled()
    detail.rerender({ enabled: true })
    await waitFor(() => expect(detail.result.current.isSuccess).toBe(true))
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls[0][0]).toBe(`/api/ai-usage/requests/${REQUEST_ID}`)
  })

  it('polls only active slots, stops in the background and reads once at the terminal transition', async () => {
    fetchMock.mockImplementation(() => Promise.resolve(response({ items: [requestFixture()], total: 1, page: 1, size: 20 })))
    const { client, wrapper } = harness()
    const hook = renderHook(({ active }) => useAiUsageRequests({ job_id: 'job-1', include_descendants: true }, 1, 20, { active }), { wrapper, initialProps: { active: true } })
    await waitFor(() => expect(hook.result.current.isSuccess).toBe(true))
    const query = client.getQueryCache().getAll()[0]
    expect((query.options as QueryObserverOptions).refetchIntervalInBackground).toBe(false)
    const interval = (query.options as QueryObserverOptions).refetchInterval
    expect(typeof interval === 'function' ? interval(query) : interval).toBe(2500)
    hook.rerender({ active: false })
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
    const stopped = (query.options as QueryObserverOptions).refetchInterval
    expect(typeof stopped === 'function' ? stopped(query) : stopped).toBe(false)
  })

  it('downloads ZIP through authentication and releases the blob URL', async () => {
    localStorage.setItem('auth', JSON.stringify({ username: 'fixture-teacher', password: 'fixture-password' }))
    fetchMock.mockResolvedValue(new Response(new Blob(['offline zip'], { type: 'application/zip' }), { status: 200 }))
    const create = vi.fn(() => 'blob:fixture-debug'), revoke = vi.fn()
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: create, revokeObjectURL: revoke }))
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    vi.useFakeTimers()
    const { wrapper } = harness()
    const hook = renderHook(() => useDownloadRequestDebug(), { wrapper })
    await act(async () => { await hook.result.current.mutateAsync(REQUEST_ID) })
    expect(fetchMock.mock.calls[0][0]).toBe(`/api/ai-usage/requests/${REQUEST_ID}/debug.zip`)
    expect(new Headers(fetchMock.mock.calls[0][1].headers).get('Authorization')).toBe(`Basic ${btoa('fixture-teacher:fixture-password')}`)
    expect(fetchMock.mock.calls[0][0]).not.toContain('fixture-password')
    expect(create).toHaveBeenCalledTimes(1)
    expect(document.querySelector('a[download]')).toBeNull()
    await act(async () => { await vi.advanceTimersByTimeAsync(1100) })
    expect(revoke).toHaveBeenCalledWith('blob:fixture-debug')
  })

  it('saves a single price with revision and leaves old usage cache untouched', async () => {
    fetchMock.mockResolvedValue(response(pricingFixture({ revision: 4 })))
    const { client, wrapper } = harness()
    const usageKey = aiUsageKeys.summary({}, 'day')
    client.setQueryData(usageKey, summaryFixture())
    const hook = renderHook(() => useSaveAiPricing(), { wrapper })
    const input = { ...pricingFixture(), expected_revision: 3 }
    const { id: _id, revision: _revision, created_at: _created, updated_at: _updated, ...payload } = input
    await act(async () => { await hook.result.current.mutateAsync(payload) })
    expect(fetchMock.mock.calls[0][0]).toBe('/api/ai-pricing')
    expect(fetchMock.mock.calls[0][1].method).toBe('PUT')
    expect(JSON.parse(fetchMock.mock.calls[0][1].body).expected_revision).toBe(3)
    expect(client.getQueryState(usageKey)?.isInvalidated).toBe(false)
  })
})
