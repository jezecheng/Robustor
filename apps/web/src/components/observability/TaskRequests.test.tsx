import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { TaskRequests } from './TaskRequests'
import { requestFixture, REQUEST_ID } from './__tests__/fixtures'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })
function mount(props: { jobId?: string; operationId?: string; active?: boolean }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(<QueryClientProvider client={client}><TaskRequests {...props} /></QueryClientProvider>)
}

describe('F1 TaskRequests slot', () => {
  it('uses one scoped V3 request query with descendants and only fetches details on expansion', async () => {
    const mock = vi.fn().mockImplementation((path: string) => Promise.resolve(new Response(JSON.stringify(path.includes('/requests?') ? { items: [requestFixture()], total: 1, page: 1, size: 20 } : requestFixture()))))
    vi.stubGlobal('fetch', mock)
    mount({ jobId: 'job-1', operationId: 'operation-1', active: false })
    await screen.findByText('生成答案与解析')
    expect(mock).toHaveBeenCalledTimes(1)
    const url = new URL(mock.mock.calls[0][0], 'https://offline-fixture.invalid')
    expect(url.pathname).toBe('/api/ai-usage/requests')
    expect(url.searchParams.get('job_id')).toBe('job-1')
    expect(url.searchParams.get('operation_id')).toBe('operation-1')
    expect(url.searchParams.get('include_descendants')).toBe('true')
    fireEvent.click(screen.getByRole('button', { name: `展开请求 ${REQUEST_ID} 详情` }))
    await screen.findByText('请求详情')
    await waitFor(() => expect(mock).toHaveBeenCalledTimes(2))
    expect(mock.mock.calls[1][0]).toBe(`/api/ai-usage/requests/${REQUEST_ID}`)
  })

  it('does not call any API without a job or operation scope', () => {
    const mock = vi.fn()
    vi.stubGlobal('fetch', mock)
    mount({})
    expect(screen.getByText('尚未关联任务或操作')).toBeInTheDocument()
    expect(mock).not.toHaveBeenCalled()
  })
})
