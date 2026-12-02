import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { clearCredentials } from '../../api/queries/auth'
import { useWorkflowProblem } from '../../api/queries/workflow'
import type { FieldMetaOut, WorkflowProblemOut } from '../../api/queries/workflow'
import { ProblemEditor } from './ProblemEditor'
import { fixtureProblem } from './fixtures.test-support'

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
const clients: QueryClient[] = []

function Host({ onDirty = () => {} }: { onDirty?: (dirty: boolean) => void }) {
  const query = useWorkflowProblem('problem-one')
  return query.data ? <ProblemEditor problem={query.data} onDirtyChange={onDirty} /> : <div>loading</div>
}
function mount(onDirty?: (dirty: boolean) => void) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  clients.push(client)
  return render(<QueryClientProvider client={client}><MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><Host onDirty={onDirty} /></MemoryRouter></QueryClientProvider>)
}

beforeEach(() => {
  clearCredentials()
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: vi.fn(() => 'blob:test') })
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() })
})
afterEach(() => { cleanup(); clients.forEach((client) => client.clear()); clients.length = 0; vi.unstubAllGlobals(); vi.restoreAllMocks() })

describe('workbench editor actions', () => {
  it('saves a sparse draft without confirming or publishing', async () => {
    let server = fixtureProblem({ content_confirmed: false, confirmed_content_revision: null })
    const calls: { path: string; method?: string; body?: unknown }[] = []
    vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
      const body = typeof init?.body === 'string' ? JSON.parse(init.body) : undefined
      calls.push({ path, method: init?.method, body })
      if (path.endsWith('/analysis')) {
        server = { ...server, revision: 6, analysis: { ...server.analysis!, answer: body.answer } }
        return json(server)
      }
      if (path === '/api/workflow/problems/problem-one') return json(server)
      throw new Error(`Unexpected test request: ${path}`)
    }))
    const dirty = vi.fn()
    mount(dirty)
    const answer = await screen.findByLabelText('答案')
    fireEvent.change(answer, { target: { value: '人工答案' } })
    expect(screen.getByRole('button', { name: '确认本题内容' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: '保存草稿' }))
    await screen.findByText('草稿已保存；内容确认与发布仍需分别操作。')
    expect(calls.filter((call) => call.method === 'PATCH')).toEqual([{ path: '/api/workflow/problems/problem-one/analysis', method: 'PATCH', body: { expected_revision: 5, answer: '人工答案' } }])
    expect(calls.some((call) => /confirm-content|publish|generate/.test(call.path))).toBe(false)
    expect(server.publication_status).toBe('draft')
    expect(dirty).toHaveBeenCalledWith(true)
    expect(screen.getByLabelText('答案')).toHaveValue('人工答案')
  })

  it('asks for locked-path confirmation and keeps the lock; never sends an unlock', async () => {
    let server = fixtureProblem({ field_meta: { answer: { version: 5, source: 'manual', locked: true } as FieldMetaOut } })
    const writes: { method?: string; body: unknown }[] = []
    vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
      if (path.endsWith('/analysis')) {
        const body = JSON.parse(init!.body as string)
        writes.push({ method: init?.method, body })
        server = { ...server, revision: 6, analysis: { ...server.analysis!, answer: body.answer } }
        return json(server)
      }
      if (path === '/api/workflow/problems/problem-one') return json(server)
      throw new Error(`Unexpected test request: ${path}`)
    }))
    mount()
    fireEvent.change(await screen.findByLabelText('答案'), { target: { value: '修改已锁答案' } })
    fireEvent.click(screen.getByRole('button', { name: '保存草稿' }))
    expect(screen.getByRole('dialog', { name: '确认人工修改锁定块' })).toBeInTheDocument()
    expect(writes).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: '确认修改，保留 Lock' }))
    await screen.findByText('草稿已保存；内容确认与发布仍需分别操作。')
    expect(writes).toEqual([{ method: 'PATCH', body: { expected_revision: 5, answer: '修改已锁答案', confirmed_locked_paths: ['answer'] } }])
    expect(server.field_meta?.answer.locked).toBe(true)
  })

  it('keeps local input after 409 and rebases only after an explicit comparison choice', async () => {
    let server = fixtureProblem()
    const bodies: unknown[] = []
    let reads = 0
    vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
      if (path === '/api/workflow/problems/problem-one') { reads++; return json(server) }
      if (path.endsWith('/analysis')) {
        const body = JSON.parse(init!.body as string)
        bodies.push(body)
        if (bodies.length === 1) {
          server = { ...server, revision: 7, analysis: { ...server.analysis!, answer: '服务端更新' } }
          return json({ code: 'revision_conflict', detail: '版本冲突', current_revision: 7 }, 409)
        }
        server = { ...server, revision: 8, analysis: { ...server.analysis!, answer: body.answer } }
        return json(server)
      }
      throw new Error(`Unexpected test request: ${path}`)
    }))
    mount()
    fireEvent.change(await screen.findByLabelText('答案'), { target: { value: '本地保留答案' } })
    fireEvent.click(screen.getByRole('button', { name: '保存草稿' }))
    await screen.findByRole('dialog', { name: '版本冲突：保留本地输入' })
    expect(screen.getByLabelText('答案')).toHaveValue('本地保留答案')
    expect(reads).toBe(1)
    fireEvent.click(screen.getByRole('button', { name: '读取最新版本（不覆盖输入）' }))
    await screen.findByText('服务端版本 v7 · 草稿。')
    expect(screen.getByLabelText('答案')).toHaveValue('本地保留答案')
    expect(screen.getByLabelText('服务端当前内容')).toHaveValue('服务端更新')
    fireEvent.click(screen.getByRole('button', { name: '保留修改，基于最新版本继续' }))
    fireEvent.click(screen.getByRole('button', { name: '保存草稿' }))
    await screen.findByText('草稿已保存；内容确认与发布仍需分别操作。')
    expect(bodies).toEqual([{ expected_revision: 5, answer: '本地保留答案' }, { expected_revision: 7, answer: '本地保留答案' }])
  })

  it('chains returned revisions across content/analysis saves and preserves unsaved analysis on partial failure', async () => {
    let server = fixtureProblem()
    const bodies: unknown[] = []
    vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
      if (path.endsWith('/content')) {
        const body = JSON.parse(init!.body as string); bodies.push(body)
        server = { ...server, revision: 6, content_revision: 4, content_confirmed: false, content: { ...server.content!, stem: body.stem } }
        return json(server)
      }
      if (path.endsWith('/analysis')) {
        bodies.push(JSON.parse(init!.body as string))
        return json({ code: 'revision_conflict', detail: '解析版本冲突', current_revision: 7 }, 409)
      }
      if (path === '/api/workflow/problems/problem-one') return json(server)
      throw new Error(`Unexpected test request: ${path}`)
    }))
    mount()
    await screen.findByLabelText('答案')
    fireEvent.change(screen.getByLabelText('题干'), { target: { value: '新题干' } })
    fireEvent.change(screen.getByLabelText('答案'), { target: { value: '未保存解析' } })
    fireEvent.click(screen.getByRole('button', { name: '保存草稿' }))
    await screen.findByRole('dialog', { name: '版本冲突：保留本地输入' })
    expect(bodies).toEqual([{ expected_revision: 5, stem: '新题干' }, { expected_revision: 6, answer: '未保存解析' }])
    expect(screen.getByLabelText('题干')).toHaveValue('新题干')
    expect(screen.getByLabelText('答案')).toHaveValue('未保存解析')
    expect(screen.getByText(/内容已保存，剩余解析尚未保存/)).toBeInTheDocument()
  })

  it('performs content confirmation independently without generation or publication', async () => {
    let server = fixtureProblem({ content_confirmed: false, confirmed_content_revision: null })
    const writes: { path: string; body: unknown }[] = []
    vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
      if (path.endsWith('/confirm-content')) {
        writes.push({ path, body: JSON.parse(init!.body as string) })
        server = { ...server, revision: 6, content_confirmed: true, confirmed_content_revision: server.content_revision }
        return json(server)
      }
      if (path === '/api/workflow/problems/problem-one') return json(server)
      throw new Error(`Unexpected test request: ${path}`)
    }))
    mount()
    await screen.findByLabelText('答案')
    fireEvent.click(screen.getByRole('button', { name: '确认本题内容' }))
    await screen.findByText('当前内容已确认；没有生成或发布。')
    expect(writes).toEqual([{ path: '/api/workflow/problems/problem-one/confirm-content', body: { expected_revision: 5 } }])
  })

  it('generates through the workflow queue without native randomUUID, force or old analysis endpoint', async () => {
    const crypto = globalThis.crypto
    vi.stubGlobal('crypto', { getRandomValues: crypto.getRandomValues.bind(crypto) })
    const server = fixtureProblem()
    let body: unknown
    vi.stubGlobal('fetch', vi.fn(async (path: string, init?: RequestInit) => {
      if (path.endsWith('/generate')) { body = JSON.parse(init!.body as string); return json({ operation_id: 'op-one', job_id: 'job-one', operation: null, task: null, skipped_problem_ids: [] }) }
      if (path === '/api/tasks/job-one') return json({ id: 'job-one', status: 'succeeded', elapsed_seconds: 1, work_units: { total: 1, succeeded: 1, failed: 0, skipped: 0 } })
      if (path === '/api/workflow/problems/problem-one') return json(server)
      throw new Error(`Unexpected test request: ${path}`)
    }))
    mount()
    await screen.findByLabelText('答案')
    fireEvent.click(screen.getByRole('button', { name: 'AI 生成单题' }))
    fireEvent.click(screen.getByRole('button', { name: '提交生成任务' }))
    await screen.findByText('生成完成 · 仍待发布')
    expect(body).toMatchObject({ expected_revision: 5, update_paths: ['answer', 'steps', 'thinking', 'knowledge.direct', 'knowledge.prerequisites', 'methods', 'mistakes', 'difficulty'] })
    expect(body).toHaveProperty('client_idempotency_key', expect.stringMatching(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/))
    expect(body).not.toHaveProperty('force')
    expect(body).not.toHaveProperty('expectedRevision')
    expect(screen.getByRole('link', { name: '查看任务中心 →' })).toHaveAttribute('href', '/jobs?operation=op-one&task=job-one')
  })

  it('uses server capabilities for read-only behavior, not legacy manual analysis source', async () => {
    const server = fixtureProblem({ capabilities: { ...fixtureProblem().capabilities!, can_edit: false, can_generate: false, can_confirm_content: false } })
    vi.stubGlobal('fetch', vi.fn(async () => json(server)))
    mount()
    await screen.findByText('服务端返回只读能力；请从题库整卷退回后修改。')
    expect(screen.queryByRole('button', { name: '保存草稿' })).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox', { name: '答案' })).not.toBeInTheDocument()
  })
})
