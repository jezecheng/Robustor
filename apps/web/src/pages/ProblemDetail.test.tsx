import '@testing-library/jest-dom/vitest'
import { cleanup, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ProblemDetail from './ProblemDetail'
import { fixtureLegacyProblem } from '../components/review/fixtures.test-support'
import { clearPageClients, jsonResponse, renderPage } from '../components/review/pageTesting.test-support'

afterEach(() => { cleanup(); clearPageClients(); vi.unstubAllGlobals() })

describe('student-safe problem details', () => {
  it('renders structured analysis and static global labels without forbidden knowledge links', async () => {
    const calls: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
      calls.push(path)
      if (path === '/api/problems/problem-one') return jsonResponse(fixtureLegacyProblem())
      if (path === '/api/taxonomy/problems/problem-one/path') return jsonResponse({ problem_id: 'problem-one', knowledge: [{ id: 'tag-one', name: '方程' }], prerequisites: [{ id: 'pre-one', name: '有理数' }] })
      throw new Error(`Unexpected test request: ${path}`)
    }))
    const { container } = renderPage(<ProblemDetail />, '/problems/:problemId', '/problems/problem-one')
    await screen.findByText('原步骤')
    expect(screen.queryByPlaceholderText('搜索标签名称')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /移除|添加标签|编辑|保存标签/ })).not.toBeInTheDocument()
    expect(container.querySelector('a[href^="/knowledge"]')).toBeNull()
    expect(container.textContent).not.toContain('compat_root')
    expect(container.textContent).not.toContain('"answer"')
    expect(screen.getByRole('link', { name: '管理我的错题与复习' })).toHaveAttribute('href', '/my-problems')
    expect(screen.queryByRole('button', { name: '记得' })).not.toBeInTheDocument()
    expect(screen.getByText(/只读详情.*2026-12-02 01:00:00/)).toBeInTheDocument()
    expect(calls.some((path) => /\/tags|\/workflow|\/review/.test(path))).toBe(false)
  })
  it('does not retrieve draft content as a fallback for a withdrawn problem', async () => {
    const calls: string[] = []
    vi.stubGlobal('fetch', vi.fn(async (path: string) => { calls.push(path); return jsonResponse({ code: 'problem_unavailable', detail: '不可查看' }, 404) }))
    renderPage(<ProblemDetail />, '/problems/:problemId', '/problems/problem-one')
    expect(await screen.findByRole('alert')).toHaveTextContent('原题暂时不可查看')
    expect(calls.every((path) => !path.includes('/workflow') && !path.includes('/media') && !path.includes('/assets'))).toBe(true)
    expect(screen.queryByText('原答案')).not.toBeInTheDocument()
  })
})
