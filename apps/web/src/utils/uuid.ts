/**
 * 生成 UUID v4，兼容 HTTP（非安全上下文）环境。
 *
 * crypto.randomUUID() 只在 HTTPS 或 localhost 可用。
 * 生产环境使用 HTTP 时需要用 crypto.getRandomValues() 回退。
 */
export function uuid(): string {
  // 优先使用原生 randomUUID（更快且规范）
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    try {
      return crypto.randomUUID()
    } catch {
      // 非安全上下文会抛出 TypeError
    }
  }

  // 回退：使用 getRandomValues 手动构造 UUID v4
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    const bytes = new Uint8Array(16)
    crypto.getRandomValues(bytes)
    // 设置版本 (4) 和变体 (10xx)
    bytes[6] = (bytes[6] & 0x0f) | 0x40  // version 4
    bytes[8] = (bytes[8] & 0x3f) | 0x80  // variant 10xx
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
  }

  // 最终回退：Math.random()（不推荐，但比崩溃好）
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0
    const v = c === 'x' ? r : (r & 0x3) | 0x8
    return v.toString(16)
  })
}
