import { describe, expect, it } from 'vitest'
import { eventMetadata, observationJson, safeObservationText, sanitizeObservation } from './redaction'

describe('observability UI redaction', () => {
  it('omits secrets, physical paths and image encoding recursively', () => {
    const safe = observationJson({
      api_key: 'sk-fixture-secret-123', authorization: 'Bearer fixture-auth-token', token: 'opaque-token-secret', 'X-Api-Key': 'custom-header-secret',
      original_file_path: '/Users/teacher/private.pdf', debug_directory: '/var/debug',
      request_id: 'request-1', prompt_tokens: 0,
      nested: { password: 'secret', payload: { image_url: { url: `data:image/png;base64,${'A'.repeat(256)}` }, answer: '正常答案' } },
    })
    expect(safe).not.toContain('sk-fixture')
    expect(safe).not.toContain('fixture-auth-token')
    expect(safe).not.toContain('opaque-token-secret')
    expect(safe).not.toContain('custom-header-secret')
    expect(safe).not.toContain('original_file_path')
    expect(safe).not.toContain('debug_directory')
    expect(safe).not.toContain('data:image')
    expect(safe).not.toContain('A'.repeat(160))
    expect(safe).toContain('request-1')
    expect(safe).toContain('正常答案')
    expect(safe).toContain('"prompt_tokens": 0')
  })

  it('redacts secrets and filesystem paths inside error or prompt strings', () => {
    const text = safeObservationText('Authorization: Bearer fixture-auth-token; API_KEY=sk-fixture-secret-123; file /Users/teacher/a.pdf and data/debug/request.json')
    expect(text).not.toContain('fixture-auth-token')
    expect(text).not.toContain('sk-fixture-secret-123')
    expect(text).not.toContain('/Users/teacher')
    expect(text).not.toContain('data/debug')
  })

  it('does not make raw model responses ordinary event metadata', () => {
    expect(eventMetadata({ stage: 'extract', next_step: '核对题目', raw_response: 'large response', user_prompt: 'prompt', response_payload: { result: 'raw' } })).toEqual({ stage: 'extract', next_step: '核对题目' })
  })

  it('bounds deeply nested data and non-finite numbers', () => {
    const cyclic: Record<string, unknown> = { value: Infinity }
    cyclic.self = cyclic
    const safe = JSON.stringify(sanitizeObservation(cyclic))
    expect(safe).toContain('层级已截断')
    expect(safe).toContain('"value":null')
  })
})
