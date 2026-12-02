import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearCredentials, getCredentials, setCredentials } from './queries/auth'
import {
  ApiError, apiFetch, apiFetchBlob, apiRequest, apiUrl, createProtectedObjectUrl,
  downloadApiFile, fetchProtectedBlob, patchJSON, postJSON, putJSON, redactSensitiveText,
} from './client'

// 测试不依赖开发机的 API 地址，也不访问真实后端。
vi.hoisted(() => { vi.stubEnv('VITE_API_BASE', '') })
vi.mock('./queries/auth', async (importOriginal) => {
  const auth = await importOriginal<typeof import('./queries/auth')>()
  return { ...auth, getCredentials: vi.fn(auth.getCredentials) }
})

const fetchMock = vi.fn<typeof fetch>()
const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), {
  status, headers: { 'Content-Type': 'application/json' },
})

// jsdom Blob 没有 .arrayBuffer()/.text()，用 FileReader 验证真实字节。
function blobBytes(blob: Blob): Promise<ArrayBuffer> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result as ArrayBuffer)
    reader.onerror = () => reject(reader.error)
    reader.readAsArrayBuffer(blob)
  })
}

async function blobText(blob: Blob): Promise<string> {
  return new TextDecoder().decode(await blobBytes(blob))
}

async function apiErrorFrom(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise
  } catch (error) {
    if (!(error instanceof ApiError)) throw error
    return error
  }
  throw new Error('Expected request to reject with ApiError')
}

beforeEach(() => {
  clearCredentials()
  vi.mocked(getCredentials).mockClear()
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  clearCredentials()
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

afterAll(() => vi.unstubAllEnvs())

describe('API transport', () => {
  it('uses one /api prefix and forwards the exact AbortSignal and caller headers', async () => {
    setCredentials('test-user', 'test-password')
    const controller = new AbortController()
    fetchMock.mockResolvedValue(json({ ok: true }))

    await expect(apiFetch('/api/problems?page=2', {
      signal: controller.signal, headers: [['X-Test', 'yes']],
    })).resolves.toEqual({ ok: true })

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/problems?page=2')
    expect(init?.signal).toBe(controller.signal)
    expect(new Headers(init?.headers).get('X-Test')).toBe('yes')
    expect(new Headers(init?.headers).get('Authorization')).toBe(`Basic ${btoa('test-user:test-password')}`)
    expect(apiUrl('/api/api/jobs')).toBe('/api/jobs')
  })

  it('does not send credentials to absolute external API paths', async () => {
    setCredentials('test-user', 'test-password')

    await expect(apiFetch('https://other.example/api/jobs')).rejects.toMatchObject({ code: 'INVALID_REQUEST_PATH' })
    await expect(apiFetch('//other.example/api/jobs')).rejects.toMatchObject({ code: 'INVALID_REQUEST_PATH' })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it.each([postJSON, patchJSON, putJSON])('JSON helpers preserve signal and set a JSON body', async (send) => {
    const controller = new AbortController()
    fetchMock.mockResolvedValue(json({ id: 'fake-id' }))

    await send('/problems/fake-id', { expected_revision: 3 }, { signal: controller.signal })

    const [, init] = fetchMock.mock.calls[0]
    expect(init?.signal).toBe(controller.signal)
    expect(init?.body).toBe('{"expected_revision":3}')
    expect(new Headers(init?.headers).get('Content-Type')).toBe('application/json')
  })

  it.each([
    new FormData(), new Blob(['fake-image'], { type: 'image/png' }), new URLSearchParams({ x: 'y' }),
  ])('does not label a multipart/blob/form body as JSON', async (body) => {
    fetchMock.mockResolvedValue(json({ ok: true }))

    await apiFetch('/uploads', { method: 'POST', body })

    const [, init] = fetchMock.mock.calls[0]
    expect(init?.body).toBe(body)
    expect(new Headers(init?.headers).has('Content-Type')).toBe(false)
  })

  it('returns undefined for 204 and supports text/Response response modes', async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }))
    await expect(apiFetch('/empty')).resolves.toBeUndefined()

    fetchMock.mockResolvedValueOnce(new Response('debug text'))
    await expect(apiFetch('/debug', { responseType: 'text' })).resolves.toBe('debug text')

    const response = new Response('fake-file', { headers: { 'X-Test': 'yes' } })
    fetchMock.mockResolvedValueOnce(response)
    await expect(apiFetch('/file', { responseType: 'response' })).resolves.toBe(response)
    expect(fetchMock.mock.calls[2][1]).not.toHaveProperty('responseType')
  })

  it('retains AbortError and does not dispatch a network-error toast', async () => {
    const controller = new AbortController()
    const cancellation = new DOMException('cancelled', 'AbortError')
    const dispatch = vi.spyOn(window, 'dispatchEvent')
    fetchMock.mockRejectedValue(cancellation)

    await expect(apiFetch('/jobs', { signal: controller.signal })).rejects.toBe(cancellation)
    expect(dispatch).not.toHaveBeenCalled()
  })

  it('honors a pre-aborted custom signal reason before sending a request', async () => {
    const controller = new AbortController()
    const reason = new Error('intentional test cancellation')
    controller.abort(reason)
    const dispatch = vi.spyOn(window, 'dispatchEvent')

    await expect(apiFetch('/jobs', { signal: controller.signal })).rejects.toBe(reason)
    expect(fetchMock).not.toHaveBeenCalled()
    expect(dispatch).not.toHaveBeenCalled()
  })

  it('honors cancellation while decoding a JSON response, not a false success', async () => {
    const controller = new AbortController()
    const reason = new Error('intentional response cancellation')
    const response = json({ ok: true })
    vi.spyOn(response, 'json').mockImplementation(async () => {
      controller.abort(reason)
      return { ok: true }
    })
    fetchMock.mockResolvedValue(response)
    const dispatch = vi.spyOn(window, 'dispatchEvent')

    await expect(apiFetch('/jobs', { signal: controller.signal })).rejects.toBe(reason)
    expect(dispatch).not.toHaveBeenCalled()
  })
})

describe('structured and safe errors', () => {
  it.each([
    { code: 'revision_conflict', detail: '请刷新后再保存', current_revision: 7 },
    { detail: { code: 'revision_conflict', detail: '请刷新后再保存', current_revision: 7 } },
    { detail: { code: 'revision_conflict', message: '请刷新后再保存', current_revision: 7 } },
  ])('preserves code and current_revision from the error contract', async (data) => {
    fetchMock.mockResolvedValue(json(data, 409))

    await expect(apiFetch('/workflow/problems/fake-id')).rejects.toMatchObject({
      name: 'ApiError', status: 409, code: 'revision_conflict', current_revision: 7, message: '请刷新后再保存',
    })
  })

  it('does not expose validation input/ctx or raw arbitrary JSON', async () => {
    fetchMock.mockResolvedValue(json({ detail: [{
      loc: ['body', 'password'], msg: '密码至少六位', input: 'fake-new-secret', ctx: { api_key: 'fake-provider-secret' },
    }] }, 422))

    const error = await apiErrorFrom(apiFetch('/auth/users'))

    expect(error).toBeInstanceOf(ApiError)
    expect(error.message).toBe('密码至少六位')
    expect(JSON.stringify(error)).not.toContain('fake-new-secret')
    expect(JSON.stringify(error)).not.toContain('fake-provider-secret')
  })

  it('redacts known credentials, common Key/password fields and Authorization', async () => {
    setCredentials('test-user', 'fake-login-secret')
    fetchMock.mockResolvedValue(json({
      detail: `fake-login-secret api_key="sk-fake-provider-key-12345" Authorization: Basic ${btoa('test-user:fake-login-secret')}`,
    }, 500))

    const error = await apiErrorFrom(apiFetch('/jobs'))

    expect(error.message).not.toContain('fake-login-secret')
    expect(error.message).not.toContain('sk-fake-provider-key-12345')
    expect(error.message).not.toContain(btoa('test-user:fake-login-secret'))
    expect(redactSensitiveText('API Key: fake-key 密码="fake-password"')).not.toContain('fake-key')
    expect(redactSensitiveText('API Key: fake-key 密码="fake-password"')).not.toContain('fake-password')
  })

  it('redacts an explicit caller token echoed without a Bearer prefix', async () => {
    fetchMock.mockResolvedValue(json({ detail: 'request failed: fake-caller-token' }, 403))

    const error = await apiErrorFrom(apiFetch('/jobs', { headers: { Authorization: 'Bearer fake-caller-token' } }))

    expect(error.message).not.toContain('fake-caller-token')
  })

  it('redacts newly submitted nested credentials even if the server echoes an unlabeled value', async () => {
    fetchMock.mockResolvedValue(json({ detail: 'invalid value fake-new-password / fake-provider-key' }, 422))

    const error = await apiErrorFrom(postJSON('/settings', {
      credentials: { new_password: 'fake-new-password' }, providers: [{ api_key: 'fake-provider-key' }],
    }))

    expect(error.code).toBe('VALIDATION_ERROR')
    expect(error.message).not.toContain('fake-new-password')
    expect(error.message).not.toContain('fake-provider-key')
  })

  it('does not expose raw HTML/tracebacks or the network cause', async () => {
    fetchMock.mockResolvedValueOnce(new Response('<html>fake-provider-secret</html>', { status: 500 }))
    await expect(apiFetch('/jobs')).rejects.toMatchObject({ status: 500, code: 'HTTP_500', message: 'HTTP 500' })

    fetchMock.mockRejectedValueOnce(new TypeError('fake-provider-secret could not connect'))
    const error = await apiErrorFrom(apiFetch('/jobs'))

    expect(error).toMatchObject({ status: 0, code: 'NETWORK_ERROR' })
    expect(error.message).not.toContain('fake-provider-secret')
    expect(error).not.toHaveProperty('cause')
  })

  it('recognizes malformed success JSON and can suppress the shared toast', async () => {
    fetchMock.mockResolvedValue(new Response('not-json'))
    const dispatch = vi.spyOn(window, 'dispatchEvent')

    await expect(apiFetch('/jobs', { notifyOnError: false })).rejects.toMatchObject({ code: 'INVALID_RESPONSE', status: 200 })
    expect(dispatch).not.toHaveBeenCalled()
    expect(fetchMock.mock.calls[0][1]).not.toHaveProperty('notifyOnError')
  })

  it.each([
    [401, 'UNAUTHENTICATED'], [403, 'FORBIDDEN'], [404, 'NOT_FOUND'], [413, 'PAYLOAD_TOO_LARGE'],
  ] as const)('provides a stable HTTP fallback code for %s', async (status, code) => {
    fetchMock.mockResolvedValue(json({}, status))

    await expect(apiRequest('/jobs')).rejects.toMatchObject({ status, code })
  })
})

describe('authenticated binary resources', () => {
  it('turns a failed binary response stream into a safe recognizable network error', async () => {
    const response = new Response('fake-binary')
    vi.spyOn(response, 'blob').mockRejectedValue(new TypeError('fake-provider-secret stream failure'))
    fetchMock.mockResolvedValue(response)
    const dispatch = vi.spyOn(window, 'dispatchEvent')

    const error = await apiErrorFrom(apiFetchBlob('/assets/fake-id/content', { notifyOnError: false }))

    expect(error).toMatchObject({ status: 0, code: 'NETWORK_ERROR' })
    expect(error.message).not.toContain('fake-provider-secret')
    expect(dispatch).not.toHaveBeenCalled()
  })

  it('does not create an image URL after an aborted blob read', async () => {
    const controller = new AbortController()
    const reason = new DOMException('cancelled blob', 'AbortError')
    const response = new Response('fake-image')
    vi.spyOn(response, 'blob').mockImplementation(async () => {
      controller.abort(reason)
      return new Blob(['fake-image'])
    })
    fetchMock.mockResolvedValue(response)

    await expect(createProtectedObjectUrl('/assets/fake-id/content', { signal: controller.signal })).rejects.toBe(reason)
  })

  it('reads blobs with Basic auth through both blob APIs', async () => {
    setCredentials('test-user', 'test-password')
    fetchMock.mockResolvedValueOnce(new Response(new Uint8Array([0, 1, 2, 255]), { headers: { 'Content-Type': 'image/png' } }))

    const blob = await apiFetchBlob('/assets/fake-id/content')

    expect(blob.type).toBe('image/png')
    expect([...new Uint8Array(await blobBytes(blob))]).toEqual([0, 1, 2, 255])
    expect(new Headers(fetchMock.mock.calls[0][1]?.headers).get('Authorization')).toBe(`Basic ${btoa('test-user:test-password')}`)

    fetchMock.mockResolvedValueOnce(new Response('zip bytes'))
    const zip = await apiFetch('/requests/fake-id/debug.zip', { responseType: 'blob' })
    expect(await blobText(zip)).toBe('zip bytes')
  })

  it.each([
    ['media/pages/fake-id/p1.jpg', '/media/pages/fake-id/p1.jpg'],
    ['/media/pages/fake-id/p1.jpg', '/media/pages/fake-id/p1.jpg'],
    ['/assets/fake-id/content', '/api/assets/fake-id/content'],
    ['/api/assets/fake-id/content', '/api/assets/fake-id/content'],
    [new URL('/api/assets/fake-id/content', window.location.origin).href, new URL('/api/assets/fake-id/content', window.location.origin).href],
  ])('uses the protected path correctly: %s', async (path, expected) => {
    setCredentials('test-user', 'test-password')
    fetchMock.mockResolvedValue(new Response('fake-resource'))

    expect(await blobText(await fetchProtectedBlob(path))).toBe('fake-resource')
    expect(fetchMock.mock.calls[0][0]).toBe(expected)
    expect(new Headers(fetchMock.mock.calls[0][1]?.headers).has('Authorization')).toBe(true)
  })

  it('rejects foreign resource origins and URL credentials before fetching', async () => {
    setCredentials('test-user', 'test-password')
    const credentialsUrl = new URL('/media/fake.jpg', window.location.origin)
    credentialsUrl.username = 'fake-user'
    credentialsUrl.password = 'fake-password'

    await expect(fetchProtectedBlob('https://other.example/media/fake.jpg')).rejects.toMatchObject({ code: 'INVALID_RESOURCE_URL' })
    await expect(fetchProtectedBlob(credentialsUrl.href)).rejects.toMatchObject({ code: 'INVALID_RESOURCE_URL' })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('provides an idempotent object URL revoke contract', async () => {
    const create = vi.fn(() => 'blob:test-image')
    const revoke = vi.fn()
    const NativeURL = URL
    vi.stubGlobal('URL', class extends NativeURL {
      static createObjectURL = create
      static revokeObjectURL = revoke
    })
    fetchMock.mockResolvedValue(new Response('fake-image'))

    const resource = await createProtectedObjectUrl('/assets/fake-id/content')

    expect(resource.url).toBe('blob:test-image')
    expect(revoke).not.toHaveBeenCalled()
    resource.revoke()
    resource.revoke()
    expect(revoke).toHaveBeenCalledTimes(1)
    expect(revoke).toHaveBeenCalledWith('blob:test-image')
  })

  it('downloads through authenticated fetch, takes a safe UTF-8 filename and releases the URL', async () => {
    vi.useFakeTimers()
    setCredentials('test-user', 'test-password')
    const create = vi.fn(() => 'blob:test-download')
    const revoke = vi.fn()
    const NativeURL = URL
    vi.stubGlobal('URL', class extends NativeURL {
      static createObjectURL = create
      static revokeObjectURL = revoke
    })
    let filename = ''
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      filename = this.download
    })
    fetchMock.mockResolvedValue(new Response('fake-zip', {
      headers: { 'Content-Disposition': "attachment; filename*=UTF-8''%E8%B0%83%E8%AF%95.zip" },
    }))

    await downloadApiFile('/requests/fake-id/debug.zip')

    expect(filename).toBe('调试.zip')
    expect(document.querySelector('a[download]')).toBeNull()
    expect(new Headers(fetchMock.mock.calls[0][1]?.headers).has('Authorization')).toBe(true)
    expect(revoke).not.toHaveBeenCalled()
    vi.runAllTimers()
    expect(revoke).toHaveBeenCalledTimes(1)
    expect(revoke).toHaveBeenCalledWith('blob:test-download')
  })

  it('also downloads protected legacy media without an extra /api prefix or a physical-path filename', async () => {
    vi.useFakeTimers()
    setCredentials('test-user', 'test-password')
    const NativeURL = URL
    const revoke = vi.fn()
    vi.stubGlobal('URL', class extends NativeURL {
      static createObjectURL = vi.fn(() => 'blob:test-legacy-file')
      static revokeObjectURL = revoke
    })
    let filename = ''
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      filename = this.download
    })
    fetchMock.mockResolvedValue(new Response('fake-pdf', {
      headers: { 'Content-Disposition': 'attachment; filename="../../fake-paper.pdf"' },
    }))

    await downloadApiFile('/media/originals/fake-paper.pdf')

    expect(fetchMock.mock.calls[0][0]).toBe('/media/originals/fake-paper.pdf')
    expect(filename).toBe('fake-paper.pdf')
    expect(new Headers(fetchMock.mock.calls[0][1]?.headers).has('Authorization')).toBe(true)
    vi.runAllTimers()
    expect(revoke).toHaveBeenCalledWith('blob:test-legacy-file')
  })
})
