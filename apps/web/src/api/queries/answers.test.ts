import { afterEach, describe, expect, it, vi } from 'vitest'
import { applyAnswerRecognition, recognizeAnswers, skipAnswerVerification, verifyAnswer } from './answers'
import type { RecognitionOut } from './answers'

afterEach(() => vi.unstubAllGlobals())
describe('answers request contracts (intercepted fetch)', () => {
  it('keeps OCR application sparse and explicit about locked paths', async () => {
    const receipt: RecognitionOut = { id: 'recognition-one', operation_id: 'operation-one', job_id: 'job-one', document_id: 'document-one',
      problem_id: 'problem-one', part_id: null, status: 'succeeded', source: 'ocr', content_revision: 1, expected_revision: 5,
      evidence: [], candidates: [], notes: '', error: null, created_by: null, created_at: '2026-12-02T01:00:00Z',
      started_at: null, finished_at: null, applied_at: '2026-12-02T01:01:00Z' }
    const request = vi.fn(async (_path: string, _init?: RequestInit) => new Response(JSON.stringify(receipt), { headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', request)
    await applyAnswerRecognition('recognition-one', { items: [{ candidate_id: 'candidate-one', problem_id: 'problem-one', part_id: 'part-b', expected_revision: 5 }], confirmed_locked_paths: ['answer'] })
    expect(request.mock.calls[0][0]).toBe('/api/answers/recognitions/recognition-one/apply')
    expect(JSON.parse(request.mock.calls[0][1]!.body as string)).toEqual({ items: [{ candidate_id: 'candidate-one', problem_id: 'problem-one', part_id: 'part-b', expected_revision: 5 }], confirmed_locked_paths: ['answer'] })
  })
  it('rejects a mismatched apply receipt without repeating the write', async () => {
    const request = vi.fn(async () => new Response('{"id":"another-recognition"}', { headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', request)
    await expect(applyAnswerRecognition('recognition-one', { items: [{ candidate_id: 'candidate', problem_id: 'problem', expected_revision: 1 }] })).rejects.toThrow('回执身份不一致')
    expect(request).toHaveBeenCalledTimes(1)
  })
  it('verify and skip are separate endpoints using the saved revision', async () => {
    const request = vi.fn(async (_path: string, _init?: RequestInit) => new Response('{}', { headers: { 'Content-Type': 'application/json' } }))
    vi.stubGlobal('fetch', request)
    await verifyAnswer({ expected_revision: 5, problem_id: 'problem-one' })
    await skipAnswerVerification({ expected_revision: 5, problem_id: 'problem-one', reason: '人工核对' })
    expect(request.mock.calls.map((call) => call[0])).toEqual(['/api/answers/verify', '/api/answers/verification/skip'])
    expect(JSON.parse(request.mock.calls[1][1]!.body as string)).toEqual({ expected_revision: 5, problem_id: 'problem-one', reason: '人工核对' })
  })
  it('does not upload unversioned image evidence', () => {
    const request = vi.fn(); vi.stubGlobal('fetch', request)
    const form = new FormData()
    expect(() => recognizeAnswers(form)).toThrow('有效版本')
    expect(request).not.toHaveBeenCalled()
  })
})
