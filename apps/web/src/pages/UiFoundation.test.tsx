import '@testing-library/jest-dom/vitest'
import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import type { ReactNode } from 'react'
import { clearCredentials, getCredentials, setCredentials, useCurrentUser, useLogout } from '../api/queries/auth'
import PickProblems from './PickProblems'
import WrongBook from './WrongBook'
import Layout from '../ui/Layout'
import { JobCard, type UnifiedJob } from '../components/jobs/JobCard'

// 保留真实 query/keepPreviousData 行为，通过模块 spy 与合成 fetch 隔离后端。
vi.hoisted(() => { vi.stubEnv('VITE_API_BASE', '') })
vi.mock('../api/queries/auth', async (importOriginal) => {
  const auth = await importOriginal<typeof import('../api/queries/auth')>()
  return {
    ...auth,
    getCredentials: vi.fn(auth.getCredentials),
    useCurrentUser: vi.fn(auth.useCurrentUser),
    useLogout: vi.fn(auth.useLogout),
  }
})

const fetchMock = vi.fn<typeof fetch>()
const clients: QueryClient[] = []
const originalTitle = document.title
const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), {
  status, headers: { 'Content-Type': 'application/json' },
})

function renderApp(element: ReactNode, route = '/pick-problems') {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
  })
  clients.push(client)
  return {
    client,
    ...render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={[route]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
          {element}
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  }
}

beforeEach(() => {
  clearCredentials()
  setCredentials('fake-test-user', 'fake-test-password')
  vi.mocked(getCredentials).mockClear()
  vi.mocked(useCurrentUser).mockClear()
  vi.mocked(useLogout).mockClear()
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(async () => {
  cleanup()
  await Promise.all(clients.splice(0).map(async (client) => {
    await client.cancelQueries()
    client.clear()
  }))
  clearCredentials()
  document.title = originalTitle
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

afterAll(() => vi.unstubAllEnvs())

const documentId = (index: number) => `doc-${String(index).padStart(2, '0')}`
function documentItem(index: number) {
  return {
    id: documentId(index), source_name: `试卷 ${String(index).padStart(2, '0')}`,
    subject: 'math', page_count: 3, problem_count: 5, stage: 'senior', created_at: '2026-11-30T16:00:00',
  }
}
function problemItem(doc: string, index: number) {
  return {
    id: `${doc}-problem-${index}`, document_id: doc, stem_text: `题干 ${doc} ${index}`, stem_latex: '',
    subject: 'math', status: 'confirmed', analysis_status: 'done', created_at: '2026-11-30T16:00:00Z',
  }
}
function problemPage(doc: string, page: number) {
  const size = 2
  const total = 5
  return {
    items: Array.from(
      { length: Math.max(0, Math.min(size, total - (page - 1) * size)) },
      (_, index) => problemItem(doc, (page - 1) * size + index + 1),
    ),
    total, page, size,
  }
}
type PickMockOptions = {
  documentCount?: number
  wrongIds?: string[]
  documentError?: string
  problemError?: string
  wrongError?: string
  addError?: string
  delayedDocument?: string
  delayWrongAfterAdd?: boolean
  forcedResponsePage?: number
  currentRole?: 'admin' | 'user'
}
function pickServer(options: PickMockOptions = {}) {
  const state = {
    documents: Array.from({ length: options.documentCount ?? 25 }, (_, index) => documentItem(index + 1)),
    wrongIds: options.wrongIds ?? [] as string[],
    posted: [] as string[],
    releaseDocument: undefined as undefined | (() => void),
    releaseWrong: undefined as undefined | (() => void),
  }
  fetchMock.mockImplementation(async (input, init) => {
    const url = new URL(String(input), window.location.origin)
    if (url.pathname === '/api/auth/me') {
      return json({ id: 'fake-user-id', username: 'fake-test-user', display_name: '测试用户', role: options.currentRole ?? 'user' })
    }
    if (url.pathname === '/api/tags') return json([])
    if (url.pathname === '/api/documents') {
      return options.documentError ? json({ detail: options.documentError }, 403) : json(state.documents)
    }
    if (url.pathname === '/api/user/wrong-problems') {
      if (init?.method === 'POST') {
        const id = JSON.parse(String(init.body)).problem_id
        state.posted.push(id)
        if (options.addError) return json({ detail: options.addError }, 409)
        state.wrongIds.push(id)
        return json({ id: `wrong-${id}`, problem_id: id, note: '' })
      }
      if (options.wrongError) return json({ detail: options.wrongError }, 403)
      const data = state.wrongIds.map((id) => ({ id: `wrong-${id}`, problem_id: id }))
      if (options.delayWrongAfterAdd && state.posted.length) {
        return new Promise<Response>((resolve) => { state.releaseWrong = () => resolve(json(data)) })
      }
      return json(data)
    }
    if (url.pathname === '/api/problems') {
      if (options.problemError) return json({ detail: options.problemError }, 404)
      const doc = url.searchParams.get('document_id') || 'published-doc'
      const page = options.forcedResponsePage ?? Number(url.searchParams.get('page') || 1)
      const data = problemPage(doc, page)
      if (options.delayedDocument === doc) {
        return new Promise<Response>((resolve) => { state.releaseDocument = () => resolve(json(data)) })
      }
      return json(data)
    }
    throw new Error(`Unexpected mocked path: ${url.pathname}`)
  })
  return state
}

async function selectDocument(index = 1) {
  fireEvent.click(await screen.findByRole('button', {
    name: new RegExp(`^试卷 ${String(index).padStart(2, '0')} `),
  }))
}

describe('PickProblems with shared hooks and paginated envelopes', () => {
  it('does not fetch a null document or use a duplicate /api prefix', async () => {
    pickServer()
    renderApp(<PickProblems />)

    expect(await screen.findByText('请先选择试卷')).toBeInTheDocument()
    await screen.findByRole('button', { name: /^试卷 01 / })
    expect(fetchMock.mock.calls.some(([input]) => String(input).startsWith('/api/problems'))).toBe(false)
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes('/api/api/'))).toBe(false)
    expect(fetchMock.mock.calls.map(([input]) => String(input))).toContain('/api/documents')
  })

  it('shows a true total and uses server page/size, not the number of current items', async () => {
    pickServer()
    renderApp(<PickProblems />)
    await selectDocument()
    await screen.findByText('题干 doc-01 1')

    const paging = screen.getByRole('navigation', { name: '题目分页' })
    expect(paging).toHaveTextContent('第 1 / 3 页 · 共 5 道题')
    expect(screen.getAllByRole('link', { name: /^题干 doc-01 / })).toHaveLength(2)

    fireEvent.click(within(paging).getByRole('button', { name: '题目下一页' }))
    await screen.findByText('题干 doc-01 3')
    expect(screen.getByRole('navigation', { name: '题目分页' })).toHaveTextContent('第 2 / 3 页 · 共 5 道题')

    fireEvent.click(screen.getByRole('button', { name: '题目下一页' }))
    await screen.findByText('题干 doc-01 5')
    expect(screen.getAllByRole('link', { name: /^题干 doc-01 / })).toHaveLength(1)
    expect(screen.getByRole('button', { name: '题目下一页' })).toBeDisabled()
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes('page=3&size=20'))).toBe(true)
  })

  it('uses the response page number when it differs from the requested page', async () => {
    pickServer({ forcedResponsePage: 2 })
    renderApp(<PickProblems />)
    await selectDocument()
    await screen.findByText('题干 doc-01 3')

    expect(screen.getByRole('navigation', { name: '题目分页' })).toHaveTextContent('第 2 / 3 页')
  })

  it('resets page on document change and hides keepPreviousData from the old document', async () => {
    const server = pickServer({ delayedDocument: 'doc-02' })
    renderApp(<PickProblems />)
    await selectDocument()
    await screen.findByText('题干 doc-01 1')
    fireEvent.click(screen.getByRole('button', { name: '题目下一页' }))
    await screen.findByText('题干 doc-01 3')

    await selectDocument(2)

    expect(screen.queryByText('题干 doc-01 3')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '试卷 02' })).toBeInTheDocument()
    expect(screen.getByText('正在读取题目…')).toBeInTheDocument()
    await waitFor(() => expect(server.releaseDocument).toBeDefined())
    server.releaseDocument!()
    await screen.findByText('题干 doc-02 1')
    expect(screen.getByRole('navigation', { name: '题目分页' })).toHaveTextContent('第 1 / 3 页')
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes('document_id=doc-02&status=confirmed&page=1'))).toBe(true)
  })

  it('can reach all 61 documents and displays GMT+8 dates', async () => {
    pickServer({ documentCount: 61 })
    renderApp(<PickProblems />)
    await screen.findByRole('button', { name: /^试卷 01 / })

    expect(screen.getByRole('navigation', { name: '试卷分页' })).toHaveTextContent('第 1 / 6 页 · 共 61 份试卷')
    expect(screen.getByRole('button', { name: /^试卷 01 / })).toHaveTextContent('2026-12-01')
    for (let page = 2; page <= 6; page++) {
      fireEvent.click(screen.getByRole('button', { name: '试卷下一页' }))
      expect(screen.getByRole('navigation', { name: '试卷分页' })).toHaveTextContent(`第 ${page} / 6 页`)
    }
    expect(screen.getByRole('button', { name: /^试卷 61 / })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '试卷下一页' })).toBeDisabled()
  })

  it('recognizes existing associations and only marks added after server success', async () => {
    const server = pickServer({ wrongIds: ['doc-01-problem-1'], delayWrongAfterAdd: true })
    renderApp(<PickProblems />)
    await selectDocument()
    await screen.findByText('题干 doc-01 1')
    expect(screen.getByRole('button', { name: '✓ 已添加' })).toBeDisabled()

    fireEvent.click(screen.getByRole('button', { name: '+ 添加' }))

    await waitFor(() => expect(screen.getAllByRole('button', { name: '✓ 已添加' })).toHaveLength(2))
    expect(server.posted).toEqual(['doc-01-problem-2'])
    expect(screen.queryByRole('button', { name: '+ 添加' })).not.toBeInTheDocument()
    await waitFor(() => expect(server.releaseWrong).toBeDefined())
    server.releaseWrong!()
  })

  it('does not mark a failed addition as success', async () => {
    const server = pickServer({ addError: '原题暂时下架' })
    renderApp(<PickProblems />)
    await selectDocument()
    await screen.findByText('题干 doc-01 1')

    fireEvent.click(screen.getAllByRole('button', { name: '+ 添加' })[0])

    expect(await screen.findByRole('alert')).toHaveTextContent('添加失败：原题暂时下架')
    expect(screen.queryByRole('button', { name: '✓ 已添加' })).not.toBeInTheDocument()
    expect(server.posted).toHaveLength(1)
  })

  it('disables additions when wrong-book authorization/state cannot be read', async () => {
    pickServer({ wrongError: '读取错题失败' })
    renderApp(<PickProblems />)
    await selectDocument()
    await screen.findByText('题干 doc-01 1')

    expect(await screen.findByRole('alert')).toHaveTextContent('已添加题目读取失败')
    screen.getAllByRole('button', { name: '+ 添加' }).forEach((button) => expect(button).toBeDisabled())
    expect(screen.getByRole('button', { name: '重试' })).toBeInTheDocument()
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(0)
  })

  it('distinguishes a problem fetch error from an empty page', async () => {
    pickServer({ problemError: '试卷不可见' })
    renderApp(<PickProblems />)
    await selectDocument()

    expect(await screen.findByRole('alert')).toHaveTextContent('试卷不可见')
    expect(screen.queryByText('该试卷暂无题目')).not.toBeInTheDocument()
    expect(screen.getByText('题目读取失败')).toBeInTheDocument()
  })

  it('shows an empty published-document state without firing a problem request', async () => {
    pickServer({ documentCount: 0 })
    renderApp(<PickProblems />)

    expect(await screen.findByText('暂无已发布试卷')).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([input]) => String(input).startsWith('/api/problems'))).toBe(false)
  })

  it('clears a withdrawn/deleted document when the shared document list refreshes', async () => {
    const server = pickServer()
    const { client } = renderApp(<PickProblems />)
    await selectDocument()
    await screen.findByText('题干 doc-01 1')

    server.documents = server.documents.filter((document) => document.id !== 'doc-01')
    await client.invalidateQueries({ queryKey: ['documents'] })

    await waitFor(() => expect(screen.queryByText('题干 doc-01 1')).not.toBeInTheDocument())
    expect(screen.getByText('请先选择试卷')).toBeInTheDocument()
  })
})

function layoutRoutes() {
  return <Routes>
    <Route path="/" element={<Layout />}>
      <Route path="jobs" element={<h1>页面正文</h1>} />
      <Route path="my-problems" element={<h1>页面正文</h1>} />
    </Route>
    <Route path="/login" element={<h1>测试登录页</h1>} />
  </Routes>
}
function authServer(role: 'admin' | 'user') {
  fetchMock.mockResolvedValue(json({
    id: 'fake-user-id', username: 'fake-test-user', display_name: '测试用户', role,
  }))
}

describe('Layout navigation and shared upload event', () => {
  it('prepares teacher routes and emits one upload event without navigating or submitting', async () => {
    authServer('admin')
    renderApp(layoutRoutes(), '/jobs')
    const upload = await screen.findByRole('button', { name: '上传试卷' })

    const nav = screen.getByRole('navigation', { name: '老师导航' })
    expect(within(nav).getByRole('link', { name: '任务中心' })).toHaveAttribute('href', '/jobs')
    expect(within(nav).getByRole('link', { name: '校验台' })).toHaveAttribute('href', '/review')
    expect(within(nav).getByRole('link', { name: '已发布题库' })).toHaveAttribute('href', '/library')
    expect(within(nav).getByRole('link', { name: 'AI 用量' })).toHaveAttribute('href', '/ai-usage')
    expect(within(nav).queryByRole('link', { name: /上传/ })).not.toBeInTheDocument()

    const listener = vi.fn()
    window.addEventListener('robustor:open-upload', listener)
    try {
      fireEvent.click(upload)
      expect(listener).toHaveBeenCalledTimes(1)
      expect(listener.mock.calls[0][0]).toBeInstanceOf(CustomEvent)
      expect(listener.mock.calls[0][0].detail).toBeNull()
      expect(screen.getByRole('heading', { name: '页面正文' })).toBeInTheDocument()
    } finally {
      window.removeEventListener('robustor:open-upload', listener)
    }
    expect(document.title).toContain('任务中心')
    expect(useCurrentUser).toHaveBeenCalled()
    expect(fetchMock.mock.calls.map(([input]) => String(input))).toEqual(['/api/auth/me'])
  })

  it('preserves the student menu without teacher write entries or task polling', async () => {
    authServer('user')
    renderApp(layoutRoutes(), '/my-problems')
    const nav = await screen.findByRole('navigation', { name: '学生导航' })

    expect(within(nav).getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual([
      '/my-problems', '/pick-problems', '/analysis', '/export',
    ])
    expect(screen.queryByRole('button', { name: '上传试卷' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: '校验台' })).not.toBeInTheDocument()
    expect(fetchMock.mock.calls.map(([input]) => String(input))).toEqual(['/api/auth/me'])
  })

  it('redirects a missing login to /login without exposing teacher entries or querying them', async () => {
    clearCredentials()
    renderApp(layoutRoutes(), '/jobs')

    expect(await screen.findByRole('heading', { name: '测试登录页' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '上传试卷' })).not.toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('does not expose teacher upload/generation/publication actions on the student WrongBook page', async () => {
    pickServer({ currentRole: 'user' })
    const { client } = renderApp(<WrongBook />, '/wrong-book')
    await screen.findByRole('link', { name: /题干 published-doc 1/ })
    await waitFor(() => expect(client.getQueryData(['auth-me'])).toMatchObject({ role: 'user' }))

    expect(screen.getByRole('link', { name: '从题库选题' })).toHaveAttribute('href', '/pick-problems')
    expect(screen.queryByRole('button', { name: /上传|生成|发布|确认入库/ })).not.toBeInTheDocument()
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method && init.method !== 'GET')).toHaveLength(0)
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes('/exam/'))).toBe(false)
  })
})

const BASE_JOB: UnifiedJob = {
  id: 'fake-job-id', type: 'ingest', source_name: '测试试卷', status: 'running', stage: 'fake-stage', progress: 0.3,
  error: null, created_at: '2026-11-30T16:00:00', updated_at: '2026-11-30T17:00:00',
}
function renderJob(overrides: Partial<UnifiedJob> = {}) {
  return renderApp(
    <JobCard job={{ ...BASE_JOB, ...overrides }} onViewLogs={vi.fn()} onDelete={vi.fn()} />,
    '/jobs',
  )
}

describe('shared legacy JobCard', () => {
  it('uses GMT+8 for naive UTC and never describes extraction as publication', () => {
    renderJob({ status: 'review', document_id: 'fake-doc-id' })

    expect(screen.getByText('2026-12-01 00:00:00（GMT+8）')).toBeInTheDocument()
    expect(screen.getByText('提取完成·待发布')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '进入校验台' })).toHaveAttribute('href', '/review/fake-doc-id')
  })

  it('does not advance execution progress while queued', () => {
    renderJob({ status: 'queued', progress: 1 })

    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
    expect(screen.getByText('等待处理，尚未开始执行')).toBeInTheDocument()
    expect(screen.queryByText('100%')).not.toBeInTheDocument()
  })

  it('labels legacy progress as estimated and caps active display below 100%', () => {
    renderJob({ progress: 1 })

    expect(screen.getByRole('progressbar')).toHaveAttribute('value', '0.98')
    expect(screen.getByText('后台处理进度（估算）')).toBeInTheDocument()
    expect(screen.getByText('98%')).toBeInTheDocument()
  })

  it('shows indeterminate progress and unknown usage/workload instead of fake zeros', () => {
    renderJob({ type: 'exam', progress: Number.NaN })

    expect(screen.getByRole('progressbar')).not.toHaveAttribute('value')
    expect(screen.getByText('进度未知')).toBeInTheDocument()
    expect(screen.getByText('用量未知')).toBeInTheDocument()
    expect(screen.getByText('试卷 — 页，答题卡 — 页')).toBeInTheDocument()
  })

  it('distinguishes known zero token counts from absent usage', () => {
    renderJob({ token_input: 0, token_output: 0 })

    expect(screen.getByText('0 tokens')).toBeInTheDocument()
    expect(screen.queryByText('用量未知')).not.toBeInTheDocument()
  })

  it.each([
    ['ingest', '/api/exam/ingest/jobs/fake-job-id/cancel'],
    ['exam', '/api/exam/jobs/fake-job-id/cancel'],
    ['selective', '/api/exam/selective/jobs/fake-job-id/cancel'],
  ] as const)('cancels %s jobs through the correct authenticated endpoint', async (type, expectedPath) => {
    vi.stubGlobal('confirm', vi.fn(() => true))
    fetchMock.mockResolvedValue(json({ success: true }))
    renderJob({ type })

    fireEvent.click(screen.getByRole('button', { name: '取消' }))

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))
    expect(fetchMock.mock.calls[0][0]).toBe(expectedPath)
    expect(fetchMock.mock.calls[0][1]?.method).toBe('POST')
    expect(new Headers(fetchMock.mock.calls[0][1]?.headers).has('Authorization')).toBe(true)
  })

  it('does not submit a cancellation without explicit confirmation', () => {
    const confirm = vi.fn(() => false)
    vi.stubGlobal('confirm', confirm)
    renderJob()

    fireEvent.click(screen.getByRole('button', { name: '取消' }))

    expect(confirm).toHaveBeenCalledTimes(1)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('loads children only after expanding an analysis parent', async () => {
    fetchMock.mockResolvedValue(json([{
      id: 'fake-child', status: 'done', problem_stem: '子题结果', token_input: 0, token_output: 0,
    }]))
    renderJob({ type: 'selective', selective_type: 'analyze' })
    expect(fetchMock).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: '展开子任务' }))

    expect(await screen.findByText('子题结果')).toBeInTheDocument()
    expect(fetchMock.mock.calls[0][0]).toBe('/api/exam/jobs/fake-job-id/children')
    expect(screen.getByRole('button', { name: '收起子任务' })).toHaveAttribute('aria-expanded', 'true')
  })

  it('redacts key/password fields in teacher-facing failure text', () => {
    renderJob({ status: 'failed', error: 'api_key=sk-fake-provider-key-123 password=fake-new-password' })

    expect(screen.getByRole('alert')).not.toHaveTextContent('sk-fake-provider-key-123')
    expect(screen.getByRole('alert')).not.toHaveTextContent('fake-new-password')
  })
})
