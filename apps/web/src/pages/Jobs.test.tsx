import '@testing-library/jest-dom/vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import Jobs from './Jobs'
import type { TaskGateway } from '../api/queries/tasks'
import { fixtureDetail, fixtureFormatters, fixturePage } from '../components/tasks/taskFixtures.test-support'
import { API_FIXTURE_NOW, apiTaskFixture, apiTaskListFixture } from '../components/tasks/apiFixtures.test-support'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

describe('Jobs page integration boundary', () => {
  it('uses the default typed HTTP adapter and shared formatters instead of a permanent unconnected placeholder', async () => {
    const task = apiTaskFixture({ status: 'succeeded', current_run: null, finished_at: API_FIXTURE_NOW,
      detail: { publication_status: 'draft', review_ready: true, extracted_problem_count: 27 } })
    const fetch = vi.fn(async (_path: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify(apiTaskListFixture([task])), { status: 200 }))
    vi.stubGlobal('fetch', fetch)
    render(<QueryClientProvider client={new QueryClient()}><MemoryRouter><Jobs /></MemoryRouter></QueryClientProvider>)
    await waitFor(() => expect(screen.getByText('http-fixture.pdf')).toBeInTheDocument())
    expect(fetch.mock.calls[0][0]).toMatch(/^\/api\/tasks\?/)
    expect(screen.queryByText('任务 API 待接通')).not.toBeInTheDocument()
    expect(screen.getByText(/完成于：2026-12-02 10:30/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '进入校验台' })).toHaveAttribute('href', '/review/api-document-fixture')
    expect(screen.queryByText(/Worker|rawdebug/)).not.toBeInTheDocument()
  })

  it('uses only an explicitly injected view gateway and scopes/highlights the uploaded operation', async () => {
    const gateway: TaskGateway = { list: vi.fn(async () => fixturePage()), detail: vi.fn(async () => fixtureDetail()),
      action: vi.fn(async (request) => ({ operationId: 'operation-fixture', taskId: request.taskId })) }
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/jobs?operation=operation-fixture']}><Jobs gateway={gateway} formatters={fixtureFormatters} /></MemoryRouter>
    </QueryClientProvider>)
    await waitFor(() => expect(screen.getByText('数学-fixture.pdf')).toBeInTheDocument())
    expect(gateway.list).toHaveBeenCalledWith(expect.objectContaining({ operationId: 'operation-fixture' }), expect.any(AbortSignal))
    expect(screen.getByText('本次上传')).toBeInTheDocument()
    expect(gateway.detail).not.toHaveBeenCalled()
  })
})
