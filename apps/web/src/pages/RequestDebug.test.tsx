import '@testing-library/jest-dom/vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import RequestDebug from './RequestDebug'
import { requestFixture, REQUEST_ID } from '../components/observability/__tests__/fixtures'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })
function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[`/debug/requests/${REQUEST_ID}`]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><Routes><Route path="/debug/requests/:requestId" element={<RequestDebug />} /></Routes></MemoryRouter></QueryClientProvider>)
}

describe('standalone authenticated request debug fixtures', () => {
  it('fetches a detail then sanitized debug content, not a task-log source', async () => {
    const mock = vi.fn().mockImplementation((path: string) => Promise.resolve(new Response(JSON.stringify(path.endsWith('/debug') ? { request_id: REQUEST_ID, request: { api_key: 'sk-fixture-secret-123', user_prompt: '离线调试 Prompt' }, response: { text: '答案' } } : requestFixture()))))
    vi.stubGlobal('fetch', mock)
    mount()
    await screen.findByText('调试快照')
    expect(mock).toHaveBeenCalledTimes(2)
    expect(mock.mock.calls[0][0]).toBe(`/api/ai-usage/requests/${REQUEST_ID}`)
    expect(mock.mock.calls[1][0]).toBe(`/api/ai-usage/requests/${REQUEST_ID}/debug`)
    expect(screen.getByLabelText('脱敏调试内容')).toHaveTextContent('离线调试 Prompt')
    expect(screen.getByLabelText('脱敏调试内容')).not.toHaveTextContent('sk-fixture-secret-123')
    expect(screen.getByRole('button', { name: '下载调试 ZIP' })).toBeEnabled()
  })

  it('does not invent legacy debug data or request an unavailable snapshot', async () => {
    const mock = vi.fn().mockResolvedValue(new Response(JSON.stringify(requestFixture({ record_kind: 'legacy_logical', has_debug: false }))))
    vi.stubGlobal('fetch', mock)
    mount()
    await screen.findByText('此记录暂无可用调试快照')
    expect(mock).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: '下载调试 ZIP' })).toBeDisabled()
  })

  it('shows permission errors without retry-looping or issuing a debug request', async () => {
    const mock = vi.fn().mockImplementation(() => Promise.resolve(new Response(JSON.stringify({ detail: '仅管理员可查看' }), { status: 403 })))
    vi.stubGlobal('fetch', mock)
    mount()
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('仅老师可查看'))
    expect(mock).toHaveBeenCalledTimes(1)
    expect(screen.queryByText('调试快照')).not.toBeInTheDocument()
  })
})
