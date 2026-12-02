import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearCredentials, getCredentials, setCredentials } from './queries/auth'
import { getAuthHeader, getAuthHeaders } from './authHeaders'

// 保留真实 auth storage/caching，只 spy getter，避免另造登录存储来让测试变绿。
vi.mock('./queries/auth', async (importOriginal) => {
  const auth = await importOriginal<typeof import('./queries/auth')>()
  return { ...auth, getCredentials: vi.fn(auth.getCredentials) }
})

beforeEach(() => {
  clearCredentials()
  vi.mocked(getCredentials).mockClear()
})

afterEach(() => {
  clearCredentials()
  vi.restoreAllMocks()
})

function utf8Basic(username: string, password: string): string {
  const bytes = new TextEncoder().encode(`${username}:${password}`)
  return `Basic ${btoa(String.fromCharCode(...bytes))}`
}

describe('existing HTTP Basic credentials', () => {
  it('reads the existing auth storage, not a new token key', () => {
    localStorage.setItem('auth', JSON.stringify({ username: 'test-user', password: 'test-password' }))

    expect(getAuthHeader()).toBe(`Basic ${btoa('test-user:test-password')}`)
    expect(getCredentials).toHaveBeenCalled()
    expect(localStorage.length).toBe(1)
  })

  it.each(['not-json', '{"token":"not-credentials"}', 'null', '[]'])('ignores malformed storage without sending undefined credentials: %s', (storage) => {
    localStorage.setItem('auth', storage)

    expect(getAuthHeader()).toBeNull()
  })

  it.each([
    new Headers({ 'X-Test': 'headers' }),
    [['X-Test', 'tuple']] as [string, string][],
    { 'X-Test': 'object' },
  ])('preserves HeadersInit forms while adding Basic auth', (initial) => {
    setCredentials('test-user', 'test-password')
    const headers = getAuthHeaders(initial)

    expect(headers.get('X-Test')).toBeTruthy()
    expect(headers.get('Authorization')).toBe(`Basic ${btoa('test-user:test-password')}`)
    expect(new Headers(initial).has('Authorization')).toBe(false)
  })

  it('preserves an explicit Authorization header', () => {
    setCredentials('test-user', 'test-password')

    expect(getAuthHeaders({ Authorization: 'Bearer test-token' }).get('Authorization')).toBe('Bearer test-token')
  })

  it.each([
    { label: 'CJK', username: '测试老师', password: '假密码用于测试' },
    { label: 'Latin-1', username: 'test-user', password: 'pässwörd' },
  ])('encodes $label Basic credentials as UTF-8 bytes, not raw btoa text', ({ username, password }) => {
    // 都是合成凭证。此回归必须测试真实编码；不 mock btoa 或跳过已知的编码缺陷。
    setCredentials(username, password)
    const expected = utf8Basic(username, password)

    expect(getAuthHeader()).toBe(expected)
    expect(getAuthHeaders().get('Authorization')).toBe(expected)
  })
})
