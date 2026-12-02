import { redactSensitiveText } from '../../api/client'

const OMIT_KEY = /(?:apikey|privatekey|accesskey|authorization|password|passwd|secret|accesstoken|refreshtoken|credentials?|cookie|base64|b64json|imagedata|rawbytes|密钥|密码)|^(?:key|token|idtoken|sessiontoken|authtoken|bearertoken)$/i
const PATH_KEY = /(?:path|directory)|^(?:dir|root)$|(?:^|_)(?:dir|root)(?:$|_)/i

/** Server redaction is authoritative; this prevents accidental UI re-exposure. */
export function safeObservationText(text: string): string {
  return redactSensitiveText(text)
    .replace(/data:[^\s"'<>]*;base64,[A-Za-z0-9+/=\s]+/gi, '[图片数据已隐藏]')
    .replace(/\b[A-Za-z0-9+/]{160,}={0,2}\b/g, '[编码数据已隐藏]')
    .replace(/(?:[A-Za-z]:[\\/]|\/(?:Users|home|private|var|tmp|etc|opt|srv|mnt|workspace|data|media|Volumes)\/)[^\s"'<>),;]+/g, '[路径已隐藏]')
    .replace(/\b(?:data|media)[\\/][^\s"'<>),;]+/g, '[路径已隐藏]')
}

export function sanitizeObservation(value: unknown, depth = 0): unknown {
  if (depth > 10) return '[内容层级已截断]'
  if (typeof value === 'string') {
    const safe = safeObservationText(value)
    return safe.length > 60_000 ? `${safe.slice(0, 60_000)}\n[长文本已截断，请使用受控 ZIP 排查]` : safe
  }
  if (value === null || typeof value === 'boolean') return value
  if (typeof value === 'number') return Number.isFinite(value) ? value : null
  if (Array.isArray(value)) {
    const items = value.slice(0, 1000).map((item) => sanitizeObservation(item, depth + 1))
    return value.length > 1000 ? [...items, '[列表已截断]'] : items
  }
  if (typeof value === 'object' && value !== null) {
    return Object.fromEntries(Object.entries(value).slice(0, 1000)
      .filter(([key]) => !OMIT_KEY.test(key.replace(/[_ -]/g, '')) && !PATH_KEY.test(key))
      .map(([key, item]) => [safeObservationText(key), sanitizeObservation(item, depth + 1)]))
  }
  return null
}

/** Progress events must not turn raw model output into teacher-facing logs. */
export function eventMetadata(value: Record<string, unknown> | undefined): unknown {
  if (!value) return {}
  const entries = Object.entries(value).filter(([key]) =>
    !/(?:prompt|response|payload|raw|image|base64)/i.test(key))
  return sanitizeObservation(Object.fromEntries(entries))
}

export function observationJson(value: unknown): string {
  return JSON.stringify(sanitizeObservation(value), null, 2) ?? '—'
}
