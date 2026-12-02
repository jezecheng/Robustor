import { getAuthHeaders, redactAuthSecrets } from './authHeaders'

export type ApiErrorOptions = { code?: string; current_revision?: number }

/** 不展示任意错误 JSON（其中可能含 validation input、密码或服务商 Key）。 */
export function redactSensitiveText(text: string): string {
  return redactAuthSecrets(text)
    .replace(/\b(Basic|Bearer)\s+[A-Za-z0-9+/=_\-.]+/gi, '$1 [已隐藏]')
    .replace(/(["']?(?:api[ _-]?key|authorization|password|passwd|new_password|secret|client_secret|access_token|refresh_token|token|密码|密钥)["']?\s*[:=]\s*)(?:"[^"\n]*"|'[^'\n]*'|[^\s,;}]+)/gi, '$1[已隐藏]')
    .replace(/\b(?:sk-[A-Za-z0-9_-]{8,}|AIza[A-Za-z0-9_-]{20,})\b/g, '[已隐藏]')
}

export class ApiError extends Error {
  readonly status: number
  readonly code?: string
  readonly current_revision?: number

  constructor(message: string, status: number, options: ApiErrorOptions = {}) {
    super(redactSensitiveText(message).slice(0, 1000))
    this.name = 'ApiError'
    this.status = status
    this.code = options.code
    this.current_revision = options.current_revision
  }
}

// VITE_API_BASE 沿用 auth.ts 的语义：服务器根地址，默认同源。
const SERVER_BASE = (import.meta.env.VITE_API_BASE || '').replace(/\/+$/, '')
export const API_BASE = `${SERVER_BASE}/api`

export type ApiRequestInit = RequestInit & { notifyOnError?: boolean }
export type ApiResponseType = 'json' | 'blob' | 'text' | 'response'
export type ApiFetchInit = ApiRequestInit & { responseType?: ApiResponseType }

/** API 相对路径；兼容旧 /api 前缀但只生成一次，拒绝外部 URL 携带凭证。 */
export function apiUrl(path: string): string {
  if (/^(?:[a-z][a-z\d+.-]*:|\/\/)/i.test(path)) {
    throw new ApiError('API 请求必须使用相对路径', 0, { code: 'INVALID_REQUEST_PATH' })
  }
  let relative = path.startsWith('/') || path.startsWith('?') || !path ? path : `/${path}`
  while (/^\/api(?=\/|\?|$)/.test(relative)) relative = relative.slice('/api'.length)
  return `${API_BASE}${relative}`
}

function isAbortError(error: unknown): boolean {
  return typeof error === 'object' && error !== null && 'name' in error && error.name === 'AbortError'
}

function notifyError(error: ApiError, enabled: boolean): void {
  if (enabled && typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('api-error', { detail: error }))
  }
}

function record(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
}

const HTTP_CODES: Record<number, string> = {
  401: 'UNAUTHENTICATED',
  403: 'FORBIDDEN',
  404: 'NOT_FOUND',
  409: 'CONFLICT',
  413: 'PAYLOAD_TOO_LARGE',
  422: 'VALIDATION_ERROR',
}

function redactRequestSecrets(message: string, body: BodyInit | null | undefined): string {
  const sensitiveKey = /^(?:api[ _-]?key|authorization|(?:new[_-]?)?password|passwd|(?:client[_-]?)?secret|(?:access[_-]?|refresh[_-]?)?token)$/i
  const hide = (value: unknown) => {
    if (typeof value === 'string' && value) message = message.split(value).join('[已隐藏]')
  }
  const visit = (value: unknown, depth = 0): void => {
    if (depth > 8) return
    if (Array.isArray(value)) value.forEach((item) => visit(item, depth + 1))
    const object = record(value)
    if (!object) return
    for (const [key, item] of Object.entries(object)) {
      if (sensitiveKey.test(key)) hide(item)
      else visit(item, depth + 1)
    }
  }
  if (typeof body === 'string') {
    try { visit(JSON.parse(body)) } catch { /* 不展示/记录原请求体 */ }
  } else if (typeof FormData !== 'undefined' && body instanceof FormData) {
    body.forEach((value, key) => { if (sensitiveKey.test(key)) hide(value) })
  }
  return message
}

function responseError(data: unknown, response: Response, headers: Headers, requestBody: BodyInit | null | undefined): ApiError {
  const body = record(data)
  const detail = record(body?.detail)
  let message = response.statusText || `HTTP ${response.status}`
  if (typeof body?.detail === 'string') message = body.detail
  else if (typeof detail?.detail === 'string') message = detail.detail
  else if (typeof detail?.message === 'string') message = detail.message
  else if (typeof body?.message === 'string') message = body.message
  else if (Array.isArray(body?.detail)) {
    // FastAPI validation 的 input/ctx 不允许进入 toast 或 Error 对象。
    const messages = body.detail.slice(0, 3).map(record)
      .map((item) => typeof item?.msg === 'string' ? item.msg : '')
      .filter(Boolean)
    if (messages.length) message = messages.join('；')
  }

  // 显式提供的 Authorization 同样不能被服务端错误原样回显。
  const authorization = headers.get('Authorization')
  if (authorization) {
    message = message.split(authorization).join('[已隐藏]')
    const token = authorization.replace(/^\S+\s+/, '')
    if (token) message = message.split(token).join('[已隐藏]')
  }
  message = redactRequestSecrets(message, requestBody)
  const code = body?.code ?? detail?.code
  const revision = body?.current_revision ?? detail?.current_revision
  return new ApiError(message, response.status, {
    code: typeof code === 'string' && /^[a-z\d_.-]{1,100}$/i.test(code)
      ? code : HTTP_CODES[response.status] ?? `HTTP_${response.status}`,
    current_revision: typeof revision === 'number' && Number.isSafeInteger(revision) && revision >= 0
      ? revision : undefined,
  })
}

async function authenticatedRequest(url: string, init: ApiRequestInit): Promise<Response> {
  const { notifyOnError = true, ...requestInit } = init
  requestInit.signal?.throwIfAborted()
  const headers = getAuthHeaders(requestInit.headers)
  if (typeof requestInit.body === 'string' && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  let response: Response
  try {
    response = await fetch(url, { ...requestInit, headers })
  } catch (error) {
    // 取消请求不是网络故障，保留 AbortError/自定义 signal.reason，也不弹错误 toast。
    if (requestInit.signal?.aborted || isAbortError(error)) throw error
    const netError = new ApiError('无法连接后端，请检查网络或稍后重试', 0, { code: 'NETWORK_ERROR' })
    notifyError(netError, notifyOnError)
    throw netError
  }

  requestInit.signal?.throwIfAborted()
  if (!response.ok) {
    let data: unknown
    try {
      data = await response.json()
    } catch (error) {
      if (requestInit.signal?.aborted || isAbortError(error)) throw error
      // 非 JSON 错误体不直接展示，避免 HTML/堆栈/调试材料泄露。
    }
    const error = responseError(data, response, headers, requestInit.body)
    notifyError(error, notifyOnError)
    throw error
  }
  return response
}

async function readBody<T>(response: Response, read: () => Promise<T>, init: ApiRequestInit, jsonBody = false): Promise<T> {
  try {
    const result = await read()
    init.signal?.throwIfAborted()
    return result
  } catch (error) {
    if (init.signal?.aborted || isAbortError(error)) throw error
    const invalidJson = jsonBody && typeof error === 'object' && error !== null &&
      'name' in error && error.name === 'SyntaxError'
    const failure = invalidJson
      ? new ApiError('后端返回了无效的 JSON 响应', response.status, { code: 'INVALID_RESPONSE' })
      : new ApiError('后端响应读取失败，请稍后重试', 0, { code: 'NETWORK_ERROR' })
    notifyError(failure, init.notifyOnError !== false)
    throw failure
  }
}

/** 共用鉴权、错误和 AbortSignal 的 Response 通道，可读取下载响应头。 */
export function apiRequest(path: string, init: ApiRequestInit = {}): Promise<Response> {
  return authenticatedRequest(apiUrl(path), init)
}

export function apiFetch(path: string, init: ApiFetchInit & { responseType: 'blob' }): Promise<Blob>
export function apiFetch(path: string, init: ApiFetchInit & { responseType: 'text' }): Promise<string>
export function apiFetch(path: string, init: ApiFetchInit & { responseType: 'response' }): Promise<Response>
export function apiFetch<T>(path: string, init?: ApiFetchInit): Promise<T>
export async function apiFetch<T>(path: string, init: ApiFetchInit = {}): Promise<T | Blob | string | Response> {
  const { responseType = 'json', ...requestInit } = init
  const response = await apiRequest(path, requestInit)
  requestInit.signal?.throwIfAborted()
  if (responseType === 'response') return response
  if (responseType === 'blob') return readBody(response, () => response.blob(), requestInit)
  if (responseType === 'text') return readBody(response, () => response.text(), requestInit)
  if (response.status === 204) return undefined as T
  return readBody(response, () => response.json() as Promise<T>, requestInit, true)
}

export function apiFetchBlob(path: string, init: ApiRequestInit = {}): Promise<Blob> {
  return apiFetch(path, { ...init, responseType: 'blob' })
}

function protectedResourceUrl(path: string): string {
  if (/^https?:\/\//i.test(path)) {
    const url = new URL(path)
    const origin = new URL(SERVER_BASE || window.location.origin, window.location.origin).origin
    if (url.origin !== origin || url.username || url.password) {
      throw new ApiError('不能向外部资源发送登录凭证', 0, { code: 'INVALID_RESOURCE_URL' })
    }
    return url.href
  }
  const resource = path.startsWith('media/') ? `/${path}` : path
  if (/^\/media(?:\/|$)/.test(resource)) return `${SERVER_BASE}${resource}`
  return apiUrl(resource)
}

/** 新 /assets/.../content 与旧 /media/... 都通过同一鉴权通道读取。 */
export async function fetchProtectedBlob(path: string, init: ApiRequestInit = {}): Promise<Blob> {
  const response = await authenticatedRequest(protectedResourceUrl(path), init)
  return readBody(response, () => response.blob(), init)
}

export type ProtectedObjectUrl = { url: string; revoke: () => void }

/** 图片预览用对象 URL；组件在换图/卸载时必须调用 revoke，且应取消旧请求。 */
export async function createProtectedObjectUrl(path: string, init: ApiRequestInit = {}): Promise<ProtectedObjectUrl> {
  const blob = await fetchProtectedBlob(path, init)
  init.signal?.throwIfAborted()
  const url = URL.createObjectURL(blob)
  let revoked = false
  return {
    url,
    revoke: () => {
      if (revoked) return
      URL.revokeObjectURL(url)
      revoked = true
    },
  }
}

function safeFilename(name: string): string {
  return name.split(/[\\/]/).pop()?.replace(/[\u0000-\u001f\u007f]/g, '').trim() || 'download'
}

function responseFilename(response: Response): string | undefined {
  const disposition = response.headers.get('Content-Disposition') || ''
  const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1]
  if (encoded) {
    try { return safeFilename(decodeURIComponent(encoded)) } catch { /* 回退至普通文件名 */ }
  }
  const plain = disposition.match(/filename="([^"]+)"|filename=([^;]+)/i)
  return plain ? safeFilename(plain[1] || plain[2]) : undefined
}

/** 同源 API/兼容 media 的 ZIP/PDF 下载；不打开裸 URL、不在 URL 中放凭证。 */
export async function downloadApiFile(path: string, filename?: string, init: ApiRequestInit = {}): Promise<void> {
  const response = await authenticatedRequest(protectedResourceUrl(path), init)
  const blob = await readBody(response, () => response.blob(), init)
  init.signal?.throwIfAborted()
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename ? safeFilename(filename) : responseFilename(response) || 'download'
  link.hidden = true
  try {
    document.body.appendChild(link)
    link.click()
  } finally {
    link.remove()
    // 让浏览器先接管下载，再释放；预览则由 createProtectedObjectUrl 的调用者释放。
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
}

/** 仅生成旧资源路径，不附加凭证；受保护图片应改用 fetchProtectedBlob。 */
export function mediaUrl(path: string): string {
  if (!path) return ''
  if (/^https?:\/\//i.test(path)) return path
  return `${SERVER_BASE}${path.startsWith('/') ? path : `/${path}`}`
}

export function postJSON<T>(path: string, body: unknown, init: ApiRequestInit = {}): Promise<T> {
  return apiFetch<T>(path, { ...init, method: 'POST', body: JSON.stringify(body) })
}

export function patchJSON<T>(path: string, body: unknown, init: ApiRequestInit = {}): Promise<T> {
  return apiFetch<T>(path, { ...init, method: 'PATCH', body: JSON.stringify(body) })
}

export function putJSON<T>(path: string, body: unknown, init: ApiRequestInit = {}): Promise<T> {
  return apiFetch<T>(path, { ...init, method: 'PUT', body: JSON.stringify(body) })
}
