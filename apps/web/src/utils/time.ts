/**
 * API 时间是 UTC 时刻；业务日历与展示固定为 GMT+8，不使用浏览器本地时区。
 * 无时区的 datetime 仅按历史后端约定兼容为 UTC。日期输入请使用日历工具，
 * 不要把 YYYY-MM-DD 交给 new Date() 或 parseApiTime()。
 */

export const BUSINESS_TIME_ZONE = 'Asia/Shanghai'
export const BUSINESS_UTC_OFFSET_MINUTES = 8 * 60

const SECOND_MS = 1000
const DAY_MS = 24 * 60 * 60 * SECOND_MS
const BUSINESS_OFFSET_MS = BUSINESS_UTC_OFFSET_MINUTES * 60 * SECOND_MS
const EMPTY_TIME = '—'

export type ApiTime = string | number | Date | null | undefined
export type TimeFormatOptions = { seconds?: boolean }
/** 首尾都是包含在内的 GMT+8 日历日期（YYYY-MM-DD）。 */
export type BusinessDateRange = { start: string; end: string }
/** UTC ISO 时刻，查询区间为 [start, end)。 */
export type UtcTimeRange = { start: string; end: string }

function pad(value: number, length = 2): string {
  return String(value).padStart(length, '0')
}

function daysInMonth(year: number, month: number): number {
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0)
  return [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1] ?? 0
}

function validCalendarDate(year: number, month: number, day: number): boolean {
  return year >= 1 && year <= 9999 && month >= 1 && month <= 12 &&
    day >= 1 && day <= daysInMonth(year, month)
}

function calendarUtc(year: number, month: number, day: number): Date {
  const date = new Date(0)
  // Date.UTC(0..99, ...) 会隐式加 1900；setUTCFullYear 没有这个问题。
  date.setUTCFullYear(year, month - 1, day)
  date.setUTCHours(0, 0, 0, 0)
  return date
}

/** 严格解析 API datetime，非法值返回 null；number 是 Unix 毫秒。 */
export function parseApiTime(value: ApiTime): Date | null {
  if (value instanceof Date || typeof value === 'number') {
    const date = new Date(value instanceof Date ? value.getTime() : value)
    return Number.isFinite(date.getTime()) ? date : null
  }
  if (typeof value !== 'string') return null

  const match = value.trim().match(
    /^(\d{4})-(\d{2})-(\d{2})[Tt ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,9}))?)?([Zz]|[+-]\d{2}:?\d{2})?$/,
  )
  if (!match) return null

  const [, yearText, monthText, dayText, hourText, minuteText, secondText, fraction, zone] = match
  const year = Number(yearText)
  const month = Number(monthText)
  const day = Number(dayText)
  const hour = Number(hourText)
  const minute = Number(minuteText)
  const second = Number(secondText ?? 0)
  if (!validCalendarDate(year, month, day) || hour > 23 || minute > 59 || second > 59) return null

  let offsetMinutes = 0
  if (zone && !/^[Zz]$/.test(zone)) {
    const offset = zone.slice(1).replace(':', '')
    const offsetHour = Number(offset.slice(0, 2))
    const offsetMinute = Number(offset.slice(2, 4))
    if (offsetHour > 23 || offsetMinute > 59) return null
    offsetMinutes = (zone[0] === '+' ? 1 : -1) * (offsetHour * 60 + offsetMinute)
  }

  const date = calendarUtc(year, month, day)
  // API 可能保留 Python 微秒；浏览器仅能表示毫秒，截断而不是跨秒取整。
  const milliseconds = Number((fraction ?? '').slice(0, 3).padEnd(3, '0'))
  date.setUTCHours(hour, minute, second, milliseconds)
  const instant = new Date(date.getTime() - offsetMinutes * 60 * SECOND_MS)
  return Number.isFinite(instant.getTime()) ? instant : null
}

function businessClock(value: ApiTime): Date | null {
  const instant = parseApiTime(value)
  if (!instant) return null
  const clock = new Date(instant.getTime() + BUSINESS_OFFSET_MS)
  return Number.isFinite(clock.getTime()) ? clock : null
}

function calendarKey(date: Date): string {
  return `${pad(date.getUTCFullYear(), 4)}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())}`
}

function clockTime(date: Date, options: TimeFormatOptions): string {
  const time = `${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())}`
  return options.seconds === false ? time : `${time}:${pad(date.getUTCSeconds())}`
}

/** GMT+8 自然日分组键；非法时刻返回 null。 */
export function businessDateKey(value: ApiTime): string | null {
  const clock = businessClock(value)
  return clock ? calendarKey(clock) : null
}

/** 固定 YYYY-MM-DD；缺失/非法值显示 —。 */
export function formatDate(value: ApiTime): string {
  return businessDateKey(value) ?? EMPTY_TIME
}

/** 固定 HH:mm:ss（seconds: false 可省略秒）；缺失/非法值显示 —。 */
export function formatTime(value: ApiTime, options: TimeFormatOptions = {}): string {
  const clock = businessClock(value)
  return clock ? clockTime(clock, options) : EMPTY_TIME
}

/** 固定 YYYY-MM-DD HH:mm:ss，显示时区为 GMT+8。 */
export function formatDateTime(value: ApiTime, options: TimeFormatOptions = {}): string {
  const clock = businessClock(value)
  return clock ? `${calendarKey(clock)} ${clockTime(clock, options)}` : EMPTY_TIME
}

/** 当前 GMT+8 日历日期；可注入参考时刻用于测试/服务器时钟校准。 */
export function businessToday(now: ApiTime = Date.now()): string {
  const key = businessDateKey(now)
  if (!key) throw new RangeError('无效的参考时间')
  return key
}

function parseBusinessDate(value: string): Date {
  if (typeof value !== 'string') throw new RangeError('日期必须为 YYYY-MM-DD')
  const match = value.match(/^(\d{4})-(\d{2})-(\d{2})$/)
  if (!match) throw new RangeError('日期必须为 YYYY-MM-DD')
  const [, yearText, monthText, dayText] = match
  const year = Number(yearText)
  const month = Number(monthText)
  const day = Number(dayText)
  if (!validCalendarDate(year, month, day)) throw new RangeError('无效的日历日期')
  return calendarUtc(year, month, day)
}

/** GMT+8 日历加减天数，跨月/闰日/DST 均不依赖本地时区。 */
export function addBusinessDays(date: string, days: number): string {
  if (!Number.isSafeInteger(days)) throw new RangeError('天数必须为整数')
  const next = new Date(parseBusinessDate(date).getTime() + days * DAY_MS)
  const year = next.getUTCFullYear()
  if (!Number.isFinite(next.getTime()) || year < 1 || year > 9999) throw new RangeError('日期超出范围')
  return calendarKey(next)
}

/** 本月第一天至今天（包含今天），不是浏览器当地的月份。 */
export function businessMonthRange(now: ApiTime = Date.now()): BusinessDateRange {
  const today = businessToday(now)
  return { start: `${today.slice(0, 7)}-01`, end: today }
}

/** 最近 days 个 GMT+8 自然日，包含今天。 */
export function businessRecentDays(days: number, now: ApiTime = Date.now()): BusinessDateRange {
  if (!Number.isSafeInteger(days) || days < 1) throw new RangeError('天数必须为正整数')
  const end = businessToday(now)
  return { start: addBusinessDays(end, 1 - days), end }
}

/**
 * 将首尾均包含的 GMT+8 日期变为 UTC 半开区间。
 * 结束点是结束日期的次日 00:00+08:00，不能用 23:59:59 截掉毫秒记录。
 */
export function businessRangeToUtc(startDate: string, endDate: string): UtcTimeRange {
  const start = parseBusinessDate(startDate).getTime()
  const end = parseBusinessDate(endDate).getTime()
  if (end < start) throw new RangeError('结束日期不能早于开始日期')
  return {
    start: new Date(start - BUSINESS_OFFSET_MS).toISOString(),
    end: new Date(end + DAY_MS - BUSINESS_OFFSET_MS).toISOString(),
  }
}

/** 真实 elapsed 秒数；无效或倒序时刻返回 null，不把未知显示为 0。 */
export function elapsedSeconds(start: ApiTime, end: ApiTime = Date.now()): number | null {
  const from = parseApiTime(start)
  const to = parseApiTime(end)
  if (!from || !to || to.getTime() < from.getTime()) return null
  return (to.getTime() - from.getTime()) / SECOND_MS
}

/** 参数单位为秒（不是毫秒）；未知/非法耗时显示 —。 */
export function formatDuration(seconds: number | null | undefined): string {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) return EMPTY_TIME
  if (seconds > 0 && seconds < 1) return '<1 秒'
  const whole = Math.floor(seconds)
  const days = Math.floor(whole / 86400)
  const hours = Math.floor((whole % 86400) / 3600)
  const minutes = Math.floor((whole % 3600) / 60)
  const remainder = whole % 60
  const parts: string[] = []
  if (days) parts.push(`${days} 天`)
  if (hours) parts.push(`${hours} 小时`)
  if (minutes) parts.push(`${minutes} 分`)
  if (remainder || !parts.length) parts.push(`${remainder} 秒`)
  return parts.join(' ')
}
