import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { filterSpecFixture, requestFixture, summaryFixture } from '../components/observability/__tests__/fixtures'
import AiUsage from './AiUsage'

let fetchMock: ReturnType<typeof vi.fn>
beforeEach(() => {
  fetchMock = vi.fn().mockImplementation((path: string) => {
    const url = new URL(path, 'https://offline-fixture.invalid')
    const filters = filterSpecFixture(Object.fromEntries([...url.searchParams].filter(([key]) => !['page', 'size', 'bucket'].includes(key))))
    const body = url.pathname.endsWith('/summary') ? summaryFixture({ filters })
      : { items: [requestFixture()], total: 51, page: Number(url.searchParams.get('page') || 1), size: Number(url.searchParams.get('size') || 20), filters }
    return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }))
  })
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks() })
function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  return render(<QueryClientProvider client={client}><AiUsage /></QueryClientProvider>)
}

function urls() { return fetchMock.mock.calls.map(([path]) => new URL(path, 'https://offline-fixture.invalid')) }

describe('AI usage page, fixture acceptance only', () => {
  it('keeps edited filters unapplied until Apply, then applies one shared filter to all views', async () => {
    mount()
    await screen.findByText('生成答案与解析')
    expect(fetchMock).toHaveBeenCalledTimes(2)
    fireEvent.change(screen.getByLabelText('使用场景'), { target: { value: 'exam_extract' } })
    fireEvent.change(screen.getByLabelText('试卷 ID'), { target: { value: 'document-other' } })
    fireEvent.click(screen.getByText('更多筛选：模型、Provider、请求与操作状态'))
    fireEvent.change(screen.getByLabelText('请求状态'), { target: { value: 'failed' } })
    fireEvent.change(screen.getByLabelText('操作状态'), { target: { value: 'succeeded' } })
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(screen.getByText(/应用后才更新统计与明细/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '应用筛选' }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4))
    const last = urls().slice(-2)
    for (const url of last) {
      expect(url.searchParams.get('scene')).toBe('exam_extract')
      expect(url.searchParams.get('document_id')).toBe('document-other')
      expect(url.searchParams.get('request_status')).toBe('failed')
      expect(url.searchParams.get('operation_status')).toBe('succeeded')
      expect(url.searchParams.get('time_basis')).toBe('operation_started_at')
    }
  })

  it('changes only request pagination and resets to page 1 on Apply', async () => {
    mount()
    await screen.findByText('生成答案与解析')
    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    await waitFor(() => expect(urls().filter((url) => url.pathname.endsWith('/requests')).at(-1)?.searchParams.get('page')).toBe('2'))
    expect(urls().filter((url) => url.pathname.endsWith('/summary'))).toHaveLength(1)
    await waitFor(() => expect(screen.getByRole('button', { name: '下一页' })).toBeEnabled())
    fireEvent.change(screen.getByLabelText('科目'), { target: { value: 'math' } })
    fireEvent.click(screen.getByRole('button', { name: '应用筛选' }))
    await waitFor(() => expect(urls().filter((url) => url.pathname.endsWith('/requests')).at(-1)?.searchParams.get('page')).toBe('1'))
  })

  it('rejects invalid date order without changing the applied query', async () => {
    mount()
    await screen.findByText('生成答案与解析')
    fireEvent.change(screen.getByLabelText('开始日期（GMT+8）'), { target: { value: '2026-12-03' } })
    fireEvent.change(screen.getByLabelText('结束日期（GMT+8，包含当天）'), { target: { value: '2026-12-02' } })
    fireEvent.click(screen.getByRole('button', { name: '应用筛选' }))
    expect(screen.getByRole('alert')).toHaveTextContent('结束日期不能早于开始日期')
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('makes all time explicit and restores the seven-day default on Reset', async () => {
    mount()
    await screen.findByText('生成答案与解析')
    fireEvent.click(screen.getByRole('button', { name: '全部' }))
    expect(screen.getByLabelText('开始日期（GMT+8）')).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: '应用筛选' }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4))
    for (const url of urls().slice(-2)) expect(url.searchParams.get('start')).toBeNull()
    expect(screen.getByText(/已应用：全部时间/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '重置' }))
    expect(screen.getByRole('button', { name: '近 7 天' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByLabelText('开始日期（GMT+8）')).toBeEnabled()
  })
})
