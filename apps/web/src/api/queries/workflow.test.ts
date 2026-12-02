import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../client'
import { clearCredentials, setCredentials } from './auth'
import { addWorkflowImage, generateWorkflowProblem, getWorkflowProblem, listWorkflowDocuments, patchWorkflowAnalysis, publishWorkflowDocument, readCompleteWorkflowProblems, reorderWorkflowProblems } from './workflow'
import { exportDocumentToLatex } from './documents'
import { fixtureProblem } from '../../components/review/fixtures.test-support'

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
beforeEach(clearCredentials)
afterEach(() => { clearCredentials(); vi.unstubAllGlobals(); vi.restoreAllMocks() })

describe('typed workflow wire contracts (intercepted fetch, no real backend)', () => {
  it('queries persistent drafts with server pagination and ready_only', async () => {
    const request = vi.fn(async (_path: string, _init?: RequestInit) => json({ items: [], total: 61, page: 3, size: 20 }))
    vi.stubGlobal('fetch', request)
    const data = await listWorkflowDocuments({ publication_status: 'draft', ready_only: true, page: 3, size: 20, q: 'old draft' })
    const url = new URL(request.mock.calls[0][0] as string, 'https://test.local')
    expect(url.pathname).toBe('/api/workflow/documents')
    expect(Object.fromEntries(url.searchParams)).toEqual({ publication_status: 'draft', ready_only: 'true', page: '3', size: '20', q: 'old draft' })
    expect(data.total).toBe(61)
  })
  it('sends flattened sparse PATCH and exposes 409 revision information', async () => {
    const request = vi.fn(async (_path: string, _init?: RequestInit) => json({ code: 'revision_conflict', detail: '版本冲突', current_revision: 8 }, 409))
    vi.stubGlobal('fetch', request)
    await expect(patchWorkflowAnalysis('problem-one', { expected_revision: 5, knowledge: { direct: [] }, parts: [{ part_id: 'part-a', answer: 'A' }] })).rejects.toMatchObject({ status: 409, current_revision: 8, code: 'revision_conflict' })
    expect(JSON.parse(request.mock.calls[0][1]!.body as string)).toEqual({ expected_revision: 5, knowledge: { direct: [] }, parts: [{ part_id: 'part-a', answer: 'A' }] })
  })
  it('rejects invalid revisions and unconfirmed final answers before sending any request', async () => {
    const request = vi.fn()
    vi.stubGlobal('fetch', request)
    expect(() => generateWorkflowProblem('p', { expected_revision: 0, update_paths: ['answer'] })).toThrow(ApiError)
    expect(() => publishWorkflowDocument('d', { expected_revision: 2, confirm_final_answers: false as unknown as true })).toThrow('确认最终答案')
    expect(request).not.toHaveBeenCalled()
  })
  it('aligns image query guards, with auth and repeated confirmed_locked_paths', async () => {
    setCredentials('test-teacher', 'test-password')
    const request = vi.fn(async (_path: string, _init?: RequestInit) => json({ id: 'image-one' }))
    vi.stubGlobal('fetch', request)
    await addWorkflowImage('problem-one', { expected_revision: 5, confirmed_locked_paths: ['images'], body: { image_data: 'data:image/png;base64,AA==', caption: null } })
    const url = new URL(request.mock.calls[0][0] as string, 'https://test.local')
    expect(url.searchParams.get('expected_revision')).toBe('5')
    expect(url.searchParams.getAll('confirmed_locked_paths')).toEqual(['images'])
    expect(new Headers(request.mock.calls[0][1]!.headers).get('Authorization')).toBe(`Basic ${btoa('test-teacher:test-password')}`)
  })
  it('reads all explicit pages and rejects incomplete or changing directories', async () => {
    const first = fixtureProblem({ id: 'first' }), second = fixtureProblem({ id: 'second' })
    const request = vi.fn(async (path: string) => json(new URL(path, 'https://test.local').searchParams.get('page') === '1'
      ? { items: [first], total: 2, page: 1, size: 1 } : { items: [second], total: 2, page: 2, size: 1 }))
    vi.stubGlobal('fetch', request)
    expect((await readCompleteWorkflowProblems('document-one')).map((problem) => problem.id)).toEqual(['first', 'second'])
    expect(request).toHaveBeenCalledTimes(2)
    request.mockImplementation(async () => json({ items: [first], total: 2, page: 1, size: 1 }))
    await expect(readCompleteWorkflowProblems('document-one')).rejects.toThrow('目录')
  })
  it('reorders using document revision while leaving printed numbers untouched', async () => {
    const request = vi.fn(async (_path: string, _init?: RequestInit) => json({ items: [], total: 2, page: 1, size: 200 }))
    vi.stubGlobal('fetch', request)
    await reorderWorkflowProblems({ document_id: 'document-one', expected_revision: 9, items: [{ id: 'second', section: 'A', number: '7' }, { id: 'first', section: 'A', number: '7' }] })
    expect(JSON.parse(request.mock.calls[0][1]!.body as string).items).toEqual([{ id: 'second', section: 'A', number: '7' }, { id: 'first', section: 'A', number: '7' }])
    expect(request.mock.calls[0][0]).toContain('expected_revision=9')
  })
  it('exports binary documents through the shared authenticated blob channel', async () => {
    setCredentials('test-teacher', 'test-password')
    const request = vi.fn(async (_path: string, _init?: RequestInit) => new Response('pdf-fixture', { headers: { 'Content-Type': 'application/pdf' } }))
    vi.stubGlobal('fetch', request)
    const blob = await exportDocumentToLatex('document-one', 'pdf')
    expect(blob.size).toBe(11)
    expect(blob.type).toBe('application/pdf')
    expect(request.mock.calls[0][0]).toBe('/api/export/latex')
    expect(new Headers(request.mock.calls[0][1]!.headers).get('Authorization')).toBe(`Basic ${btoa('test-teacher:test-password')}`)
  })
  it('refuses to silently rebind a stable ID from an inconsistent server response', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(fixtureProblem({ id: 'different-problem' }))))
    await expect(getWorkflowProblem('problem-one')).rejects.toMatchObject({ code: 'IDENTITY_MISMATCH' })
    await expect(patchWorkflowAnalysis('problem-one', { expected_revision: 5, answer: 'local' })).rejects.toMatchObject({ code: 'IDENTITY_MISMATCH' })
  })
  it('reads the actual FastAPI nested WorkflowError envelope without overwriting revision state', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json({ detail: { code: 'revision_conflict', detail: '请保留本地编辑', current_revision: 12 } }, 409)))
    await expect(patchWorkflowAnalysis('problem-one', { expected_revision: 5, answer: 'local' })).rejects.toMatchObject({ status: 409, code: 'revision_conflict', current_revision: 12, message: '请保留本地编辑' })
  })
})
