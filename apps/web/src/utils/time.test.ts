import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  addBusinessDays,
  businessDateKey,
  businessMonthRange,
  businessRangeToUtc,
  businessRecentDays,
  businessToday,
  elapsedSeconds,
  formatDate,
  formatDateTime,
  formatDuration,
  formatTime,
  parseApiTime,
} from './time'

afterEach(() => vi.useRealTimers())

describe('parseApiTime', () => {
  it.each([
    '2026-12-02T01:30:45.123Z',
    '2026-12-02T01:30:45.123',
    '2026-12-02 01:30:45.123',
    '2026-12-02T09:30:45.123+08:00',
    '2026-12-01T17:30:45.123-08:00',
    '2026-12-02T07:00:45.123+0530',
    ' 2026-12-02t01:30:45.123z ',
  ])('recognizes the same instant: %s', (value) => {
    expect(parseApiTime(value)?.toISOString()).toBe('2026-12-02T01:30:45.123Z')
  })

  it('supports minute precision and truncates API microseconds without rounding across a second', () => {
    expect(parseApiTime('2026-12-02T01:30')?.toISOString()).toBe('2026-12-02T01:30:00.000Z')
    expect(parseApiTime('2026-12-02T01:30:59.999999Z')?.toISOString()).toBe('2026-12-02T01:30:59.999Z')
    expect(parseApiTime('2026-12-02T01:30:00.1Z')?.getUTCMilliseconds()).toBe(100)
  })

  it('copies Date values and accepts Unix milliseconds including zero', () => {
    const date = new Date('2026-12-02T01:30:00Z')
    const parsed = parseApiTime(date)
    expect(parsed?.getTime()).toBe(date.getTime())
    expect(parsed).not.toBe(date)
    expect(parseApiTime(0)?.toISOString()).toBe('1970-01-01T00:00:00.000Z')
  })

  it('handles leap years and years below 100 without implicit 1900 offsets', () => {
    expect(parseApiTime('2000-02-29T00:00:00Z')?.toISOString()).toBe('2000-02-29T00:00:00.000Z')
    expect(parseApiTime('0099-01-02T00:00:00Z')?.toISOString()).toBe('0099-01-02T00:00:00.000Z')
  })

  it.each([
    null, undefined, '', 'not-a-time', '2026-12-02', '12/02/2026 01:30',
    '2026-02-29T00:00:00Z', '1900-02-29T00:00:00Z', '2026-04-31T00:00:00Z',
    '2026-13-01T00:00:00Z', '2026-01-00T00:00:00Z', '0000-01-01T00:00:00Z',
    '2026-12-02T24:00:00Z', '2026-12-02T01:60:00Z', '2026-12-02T01:30:60Z',
    '2026-12-02T01:30:00+24:00', '2026-12-02T01:30:00+08:60',
    '2026-12-02T01:30:00+8:00', '2026-12-02T01:30:00+08:00Z',
    Number.NaN, Number.POSITIVE_INFINITY, new Date('invalid'),
  ])('rejects invalid or ambiguous input: %s', (value) => {
    expect(parseApiTime(value)).toBeNull()
  })
})

describe('GMT+8 display and natural days (run under multiple TZ environments)', () => {
  it.each([
    ['2026-11-30T15:59:59Z', '2026-11-30 23:59:59'],
    ['2026-11-30T16:00:00Z', '2026-12-01 00:00:00'],
    ['2026-12-31T16:01:02Z', '2027-01-01 00:01:02'],
    ['2024-02-28T16:00:00Z', '2024-02-29 00:00:00'],
    ['2026-03-08T01:59:59-08:00', '2026-03-08 17:59:59'],
    ['2026-03-08T03:00:00-07:00', '2026-03-08 18:00:00'],
  ])('formats %s independently of browser TZ', (value, expected) => {
    expect(formatDateTime(value)).toBe(expected)
    expect(formatDate(value)).toBe(expected.slice(0, 10))
    expect(formatTime(value)).toBe(expected.slice(11))
    expect(businessDateKey(value)).toBe(expected.slice(0, 10))
  })

  it('can omit seconds explicitly, and never turns midnight into 24:00', () => {
    expect(formatDateTime('2026-11-30T16:00:00', { seconds: false })).toBe('2026-12-01 00:00')
    expect(formatTime('2026-11-30T16:00:00', { seconds: false })).toBe('00:00')
  })

  it.each([null, undefined, '', '2026-02-30T01:00:00Z', Number.NaN])('displays unknown values as —: %s', (value) => {
    expect(formatDateTime(value)).toBe('—')
    expect(formatDate(value)).toBe('—')
    expect(formatTime(value)).toBe('—')
    expect(businessDateKey(value)).toBeNull()
  })

  it('gets today and month-to-date from the GMT+8 clock at a UTC month boundary', () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-11-30T16:00:00Z'))
    expect(businessToday()).toBe('2026-12-01')
    expect(businessMonthRange()).toEqual({ start: '2026-12-01', end: '2026-12-01' })
    expect(businessRecentDays(3)).toEqual({ start: '2026-11-29', end: '2026-12-01' })
    vi.setSystemTime(new Date('2026-12-31T16:00:00Z'))
    expect(businessToday()).toBe('2027-01-01')
    expect(businessMonthRange()).toEqual({ start: '2027-01-01', end: '2027-01-01' })
  })

  it('accepts an injected API/server clock for today and current month', () => {
    expect(businessToday('2026-12-02T01:30:00')).toBe('2026-12-02')
    expect(businessMonthRange('2026-12-02T01:30:00+00:00')).toEqual({ start: '2026-12-01', end: '2026-12-02' })
    expect(() => businessToday('invalid')).toThrow(RangeError)
    expect(() => businessMonthRange(null)).toThrow(RangeError)
    expect(() => businessRecentDays(0)).toThrow(RangeError)
    expect(() => businessRecentDays(1.5)).toThrow(RangeError)
  })
})

describe('GMT+8 calendar arithmetic and UTC half-open ranges', () => {
  it.each([
    ['2026-11-30', 1, '2026-12-01'],
    ['2027-01-01', -1, '2026-12-31'],
    ['2024-02-28', 1, '2024-02-29'],
    ['2024-02-29', 1, '2024-03-01'],
    ['2026-03-07', 2, '2026-03-09'],
  ])('adds calendar days: %s + %s', (date, days, expected) => {
    expect(addBusinessDays(date, days)).toBe(expected)
  })

  it('includes both selected days and all last-day milliseconds, not the exclusive next midnight', () => {
    const range = businessRangeToUtc('2026-11-30', '2026-12-02')
    expect(range).toEqual({ start: '2026-11-29T16:00:00.000Z', end: '2026-12-02T16:00:00.000Z' })
    const start = parseApiTime(range.start)!.getTime()
    const end = parseApiTime(range.end)!.getTime()
    const included = (value: string) => {
      const time = parseApiTime(value)!.getTime()
      return time >= start && time < end
    }
    expect(included('2026-11-30T00:00:00+08:00')).toBe(true)
    expect(included('2026-12-02T23:59:59.999+08:00')).toBe(true)
    expect(included('2026-11-29T23:59:59.999+08:00')).toBe(false)
    expect(included('2026-12-03T00:00:00+08:00')).toBe(false)
  })

  it.each([
    ['2026-12-31', '2027-01-01', '2026-12-30T16:00:00.000Z', '2027-01-01T16:00:00.000Z'],
    ['2024-02-29', '2024-02-29', '2024-02-28T16:00:00.000Z', '2024-02-29T16:00:00.000Z'],
    ['2026-03-08', '2026-03-08', '2026-03-07T16:00:00.000Z', '2026-03-08T16:00:00.000Z'],
  ])('handles cross-year, leap and DST dates: %s to %s', (start, end, utcStart, utcEnd) => {
    expect(businessRangeToUtc(start, end)).toEqual({ start: utcStart, end: utcEnd })
  })

  it.each(['', '2026-02-29', '2026-04-31', '2026-1-01', '2026-12-02T00:00:00Z', ' 2026-12-02', '0000-01-01'])('rejects invalid calendar dates: %s', (date) => {
    expect(() => businessRangeToUtc(date, '2026-12-02')).toThrow(RangeError)
    expect(() => businessRangeToUtc('2026-01-01', date)).toThrow(RangeError)
    expect(() => addBusinessDays(date, 1)).toThrow(RangeError)
  })

  it('rejects reversed ranges, fractional day counts and out-of-range arithmetic', () => {
    expect(() => businessRangeToUtc('2026-12-03', '2026-12-02')).toThrow(RangeError)
    expect(() => addBusinessDays('2026-12-02', 0.5)).toThrow(RangeError)
    expect(() => addBusinessDays('2026-12-02', Number.POSITIVE_INFINITY)).toThrow(RangeError)
    expect(() => addBusinessDays('0001-01-01', -1)).toThrow(RangeError)
    expect(() => addBusinessDays('9999-12-31', 1)).toThrow(RangeError)
    expect(() => businessRangeToUtc(null as unknown as string, '2026-12-02')).toThrow(RangeError)
  })
})

describe('elapsed time and duration', () => {
  it('measures elapsed time across business days without adding eight hours to an instant', () => {
    expect(elapsedSeconds('2026-11-30T23:59:59+08:00', '2026-12-01T00:01:00+08:00')).toBe(61)
    expect(elapsedSeconds('2026-11-30T15:59:59', '2026-11-30T16:01:00Z')).toBe(61)
    expect(elapsedSeconds('2026-12-02T01:30:00.100Z', '2026-12-02T01:30:00.350Z')).toBe(0.25)
    expect(elapsedSeconds('invalid', '2026-12-02T01:30:00Z')).toBeNull()
    expect(elapsedSeconds('2026-12-02T01:30:00Z', '2026-12-02T01:29:00Z')).toBeNull()
  })

  it.each([
    [0, '0 秒'], [0.5, '<1 秒'], [59.9, '59 秒'], [60, '1 分'],
    [61, '1 分 1 秒'], [3600, '1 小时'], [3661, '1 小时 1 分 1 秒'],
    [90061, '1 天 1 小时 1 分 1 秒'],
    [null, '—'], [undefined, '—'], [-1, '—'], [Number.NaN, '—'], [Number.POSITIVE_INFINITY, '—'],
  ])('formats seconds without treating unknown as zero: %s', (value, expected) => {
    expect(formatDuration(value)).toBe(expected)
  })
})
