import { getCredentials } from './queries/auth'
import { encodeBasicCredentials } from './basicAuth'

/** 复用既有 auth 存储及 HTTP Basic 登录，不建立第二套凭证缓存。 */
export function getAuthHeader(): string | null {
  try {
    const credentials = getCredentials()
    if (!credentials || typeof credentials.username !== 'string' ||
      typeof credentials.password !== 'string' || !credentials.username) return null
    return encodeBasicCredentials(credentials.username, credentials.password)
  } catch {
    // 损坏/不可用的 storage 或不可编码凭证不能被发送，也不能出现在错误中。
    return null
  }
}

/** 同时支持 Headers、元组数组和普通对象；显式 Authorization 优先。 */
export function getAuthHeaders(initial?: HeadersInit): Headers {
  const headers = new Headers(initial)
  if (!headers.has('Authorization')) {
    const authorization = getAuthHeader()
    if (authorization) headers.set('Authorization', authorization)
  }
  return headers
}

/** 仅用于错误展示的脱敏；不暴露凭证或其编码。 */
export function redactAuthSecrets(text: string): string {
  let result = text
  try {
    const credentials = getCredentials()
    if (credentials && typeof credentials.password === 'string' && credentials.password) {
      result = result.split(credentials.password).join('[已隐藏]')
    }
    const authorization = getAuthHeader()
    if (authorization) {
      result = result.split(authorization).join('[已隐藏]')
      result = result.split(authorization.slice('Basic '.length)).join('[已隐藏]')
    }
  } catch {
    // 不因读取登录存储失败而把原错误/凭证输出到 console。
  }
  return result
}
