import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ReviewDetail from './ReviewDetail'
import { fixtureDocument, fixtureProblem } from '../components/review/fixtures.test-support'
import { clearPageClients, jsonResponse, renderPage } from '../components/review/pageTesting.test-support'
import type { WorkflowDocumentOut, WorkflowProblemOut } from '../api/queries/workflow'

afterEach(() => { cleanup(); clearPageClients(); vi.unstubAllGlobals(); vi.restoreAllMocks() })

function reads(document: () => WorkflowDocumentOut, problems: () => WorkflowProblemOut[], writes?: (path: string, init?: RequestInit) => Response | Promise<Response> | undefined) {
  vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
    if (init?.method && init.method !== 'GET') {
      const response = await writes?.(path, init)
      if (response) return response
      throw new Error(`Unexpected test write: ${path}`)
    }
    if (path.startsWith('/api/workflow/documents/document-one/problems?')) {
      const params = new URL(path, 'https://test.local').searchParams
      return jsonResponse({ items: problems(), total: problems().length, page: Number(params.get('page')), size: Number(params.get('size')) })
    }
    if (path.startsWith('/api/workflow/documents/document-one?')) return jsonResponse(document())
    if (path.startsWith('/api/workflow/problems/')) return jsonResponse(problems().find((problem) => path.endsWith(problem.id)))
    if (path === '/api/tasks/job-selected') return jsonResponse({ id: 'job-selected', status: 'succeeded', work_units: { total: 1, succeeded: 1, failed: 0, skipped: 0 } })
    throw new Error(`Unexpected test read: ${path}`)
  }))
}

describe('independent three-panel workspace', () => {
  it('loads an exam and selects answer images without crypto.randomUUID on HTTP', async () => {
    const crypto = globalThis.crypto
    vi.stubGlobal('crypto', { getRandomValues: crypto.getRandomValues.bind(crypto) })
    const document = fixtureDocument(), problem = fixtureProblem()
    reads(() => document, () => [problem])
    renderPage(<ReviewDetail />, '/review/:documentId', '/review/document-one')
    expect(await screen.findByLabelText('答案')).toHaveValue('原答案')
    expect(screen.getByRole('heading', { name: '测试试卷.pdf' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('选择答案原图'), {
      target: { files: [new File(['image-fixture'], 'answer.png', { type: 'image/png' })] },
    })
    expect(screen.getByText('已选择 1 张答案原图')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '提交原图识别（不覆盖答案）' })).toBeEnabled()
  })

  it('protects unpersisted input on route leave and native page unload', async () => {
    const document = fixtureDocument(), problem = fixtureProblem()
    reads(() => document, () => [problem])
    const { router } = renderPage(<ReviewDetail />, '/review/:documentId', '/review/document-one')
    fireEvent.change(await screen.findByLabelText('答案'), { target: { value: '未保存输入' } })
    const unload = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(unload)
    expect(unload.defaultPrevented).toBe(true)
    fireEvent.click(screen.getByRole('link', { name: '返回草稿列表' }))
    await screen.findByRole('dialog', { name: '未保存输入：确认离开？' })
    expect(router.state.location.pathname).toBe('/review/document-one')
    fireEvent.click(screen.getByRole('button', { name: '留在工作台' }))
    expect(screen.getByLabelText('答案')).toHaveValue('未保存输入')
    fireEvent.click(screen.getByRole('link', { name: '返回草稿列表' }))
    fireEvent.click(await screen.findByRole('button', { name: '放弃未保存输入并离开' }))
    await waitFor(() => expect(router.state.location.pathname).toBe('/review'))
  })

  it('confirms content separately and requires explicit final-answer acknowledgement to publish', async () => {
    let document = fixtureDocument({ capabilities: { ...fixtureDocument().capabilities!, can_publish: false, can_generate: false },
      publish_blockers: [{ code: 'content_not_confirmed', detail: '当前内容尚未确认', problem_id: 'problem-one', part_id: null, job_id: null, path: 'content.stem' }] })
    const problem = fixtureProblem()
    const writes: { path: string; body: unknown }[] = []
    reads(() => document, () => [problem], (path, init) => {
      writes.push({ path, body: JSON.parse(init!.body as string) })
      if (path.endsWith('/confirm-content')) { document = { ...document, revision: 10, capabilities: { ...document.capabilities!, can_publish: true }, publish_blockers: [] }; return jsonResponse(document) }
      if (path.endsWith('/publish')) return jsonResponse({ ...document, revision: 11, publication_status: 'published' })
    })
    const { router } = renderPage(<ReviewDetail />, '/review/:documentId', '/review/document-one')
    await screen.findByLabelText('答案')
    expect(screen.getByRole('button', { name: '发布整卷' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: '确认整卷内容' }))
    fireEvent.click(screen.getByRole('button', { name: '确认内容（不发布）' }))
    await screen.findByText('整卷内容已确认；没有生成答案或发布。')
    expect(writes).toEqual([{ path: '/api/workflow/documents/document-one/confirm-content', body: { expected_revision: 9 } }])
    await waitFor(() => expect(screen.getByRole('button', { name: '发布整卷' })).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: '发布整卷' }))
    const buttons = screen.getAllByRole('button', { name: '发布整卷' })
    expect(buttons[buttons.length - 1]).toBeDisabled()
    fireEvent.click(screen.getByRole('checkbox', { name: /我已核对整卷及全部保留小问的最终答案/ }))
    fireEvent.click(screen.getAllByRole('button', { name: '发布整卷' }).at(-1)!)
    await waitFor(() => expect(router.state.location.pathname).toBe('/library'))
    expect(writes[1]).toEqual({ path: '/api/workflow/documents/document-one/publish', body: { expected_revision: 10, confirm_final_answers: true } })
    expect(router.state.location.search).toBe('?document=document-one')
  })

  it('permits confirmed selected questions using their capabilities even when whole-document generation is unavailable', async () => {
    const document = fixtureDocument({ counts: { ...fixtureDocument().counts!, problem_count: 2, confirmed_content_count: 1 }, capabilities: { ...fixtureDocument().capabilities!, can_generate: false } })
    const one = fixtureProblem()
    const two = fixtureProblem({ id: 'problem-two', number: '8', content_confirmed: false, capabilities: { ...one.capabilities!, can_generate: false } })
    const writes: unknown[] = []
    reads(() => document, () => [one, two], (path, init) => {
      if (!path.endsWith('/generate')) return undefined
      writes.push(JSON.parse(init!.body as string))
      return jsonResponse({ operation_id: 'operation-selected', job_id: 'job-selected', operation: null, task: null, skipped_problem_ids: [] })
    })
    renderPage(<ReviewDetail />, '/review/:documentId', '/review/document-one')
    await screen.findByLabelText('答案')
    expect(screen.getByRole('button', { name: 'AI 生成整卷' })).toBeDisabled()
    fireEvent.click(screen.getByRole('checkbox', { name: '选择一、解答题 · 第 7 题' }))
    fireEvent.click(screen.getByRole('button', { name: 'AI 生成所选 1 题' }))
    fireEvent.click(screen.getByRole('button', { name: '提交生成任务' }))
    await screen.findByText('生成完成 · 仍待发布')
    expect(writes).toHaveLength(1)
    expect(writes[0]).toMatchObject({ expected_revision: 9, problem_ids: ['problem-one'] })
    expect(writes[0]).not.toHaveProperty('force')
  })
})
