import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import Library from './Library'
import { fixtureDocument, fixtureProblem } from '../components/review/fixtures.test-support'
import { clearPageClients, jsonResponse, renderPage } from '../components/review/pageTesting.test-support'

afterEach(() => { cleanup(); clearPageClients(); vi.unstubAllGlobals() })

describe('published library read-only boundary', () => {
  it('has no direct content, label, generation, reorder or merge controls; withdrawal is document-scoped', async () => {
    const document = fixtureDocument({ publication_status: 'published', published_at: '2026-12-02T01:00:00Z', capabilities: { ...fixtureDocument().capabilities!, can_edit: false, can_generate: false, can_publish: false, can_confirm_content: false, can_withdraw: true } })
    const problem = fixtureProblem({ publication_status: 'published', capabilities: { ...fixtureProblem().capabilities!, can_edit: false, can_generate: false } })
    const writes: { path: string; body: unknown }[] = []
    vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
      if (path.endsWith('/withdraw')) { writes.push({ path, body: JSON.parse(init!.body as string) }); return jsonResponse({ ...document, revision: 10, publication_status: 'draft' }) }
      if (path.startsWith('/api/workflow/documents?')) return jsonResponse({ items: [document], total: 1, page: 1, size: 20 })
      if (path.startsWith('/api/workflow/documents/document-one/problems?')) return jsonResponse({ items: [problem], total: 1, page: 1, size: 20 })
      if (path.startsWith('/api/workflow/documents/document-one?')) return jsonResponse(document)
      if (path === '/api/workflow/problems/problem-one') return jsonResponse(problem)
      if (path === '/api/export/latex/status') return jsonResponse({ available: false, xelatex_path: null, version: null, error: null })
      throw new Error(`Unexpected test request: ${path}`)
    }))
    const { router, container } = renderPage(<Library />, '/library', '/library')
    await screen.findByText('原答案')
    expect(screen.queryByRole('button', { name: /编辑|调整.*顺序|重命名|AI.*生成|删除|合并/ })).not.toBeInTheDocument()
    expect(container.textContent).not.toContain('"answer"')
    expect(screen.queryByRole('textbox', { name: '答案' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '整卷退回校验台' }))
    fireEvent.change(screen.getByLabelText('退回原因（可选）'), { target: { value: '复核小问答案' } })
    fireEvent.click(screen.getByRole('button', { name: '确认整卷退回' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/review/document-one'))
    expect(writes).toEqual([{ path: '/api/workflow/documents/document-one/withdraw', body: { expected_revision: 9, reason: '复核小问答案' } }])
  })
})
