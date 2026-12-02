import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import Review from './Review'
import { clearPageClients, jsonResponse, renderPage } from '../components/review/pageTesting.test-support'
import { fixtureDocument } from '../components/review/fixtures.test-support'

afterEach(() => { cleanup(); clearPageClients(); vi.unstubAllGlobals() })

describe('persistent draft review list', () => {
  it('paginates all drafts without querying or limiting recent ingest jobs', async () => {
    const paths: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (path: string) => {
      paths.push(path)
      const page = Number(new URL(path, 'https://test.local').searchParams.get('page'))
      return jsonResponse({ items: [fixtureDocument({ id: page === 1 ? 'new-doc' : 'old-doc', source_name: page === 1 ? '新草稿.pdf' : '旧草稿.pdf', created_at: '2020-01-01T00:00:00Z' })], total: 61, page, size: 20 })
    }))
    renderPage(<Review />, '/review', '/review')
    await screen.findByText('新草稿.pdf')
    expect(screen.getByText('共 61 项 · 第 1 / 4 页')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '草稿试卷下一页' }))
    await screen.findByText('旧草稿.pdf')
    expect(screen.getByRole('link', { name: '进入校验台' })).toHaveAttribute('href', '/review/old-doc')
    expect(paths.every((path) => path.startsWith('/api/workflow/documents?'))).toBe(true)
    expect(paths.every((path) => new URL(path, 'https://test.local').searchParams.get('ready_only') === 'true')).toBe(true)
    expect(screen.queryByRole('link', { name: /上传/ })).not.toBeInTheDocument()
  })
  it('shows permission errors rather than pretending an empty draft list is success', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse({ code: 'forbidden', detail: '仅老师可以进入校验台' }, 403)))
    renderPage(<Review />, '/review', '/review')
    expect(await screen.findByRole('alert')).toHaveTextContent('仅老师可以进入校验台')
    expect(screen.queryByText('暂无提取就绪的草稿')).not.toBeInTheDocument()
  })
})
