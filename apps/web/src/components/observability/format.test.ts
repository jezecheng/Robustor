import { describe, expect, it } from 'vitest'
import { attemptLabel, formatCost, formatCount, operationLabel, requestCost, requestToken } from './format'
import { requestFixture } from './__tests__/fixtures'

describe('observability presentation facts', () => {
  it('does not treat unknown usage as the legacy numeric zero', () => {
    const request = requestFixture({ usage_known: false, total_tokens: 0, prompt_tokens: 0 })
    expect(requestToken(request, 'total_tokens')).toBe('—')
    expect(requestToken(request, 'prompt_tokens')).toBe('—')
    expect(requestCost(request)).toBe('—')
  })

  it('retains genuinely known zero usage and free prices', () => {
    const request = requestFixture({ total_tokens: 0, estimated_cost: '0' })
    expect(requestToken(request, 'total_tokens')).toBe('0')
    expect(requestCost(request)).toBe('CNY 0.00')
  })

  it('requires a price snapshot and explicit currency', () => {
    expect(requestCost(requestFixture({ pricing_snapshot: null }))).toBe('—')
    expect(requestCost(requestFixture({ cost_currency: null }))).toBe('—')
    expect(formatCost(null, 'USD')).toBe('—')
    expect(formatCost(' ', 'USD')).toBe('—')
    expect(formatCost('NaN', 'USD')).toBe('—')
    expect(formatCost('1', '')).toBe('—')
    expect(formatCost('0.00000001', 'USD')).toBe('USD <0.000001')
  })

  it('does not fabricate the first attempt for historical logical records', () => {
    expect(attemptLabel(requestFixture({ record_kind: 'legacy_logical', attempt_no: 1 }))).toBe('历史逻辑记录 · 尝试次数未知')
    expect(attemptLabel(requestFixture({ attempt_no: null }))).toBe('尝试序号未知')
    expect(attemptLabel(requestFixture())).toBe('第 2 次尝试')
  })

  it('does not sum cache and reasoning into total tokens', () => {
    const request = requestFixture()
    expect(requestToken(request, 'total_tokens')).toBe('1,200')
    expect(requestToken(request, 'cached_tokens')).toBe('300')
    expect(requestToken(request, 'reasoning_tokens')).toBe('50')
  })

  it('uses Chinese operations without guessing object identity', () => {
    expect(operationLabel(requestFixture())).toBe('生成答案与解析')
    expect(operationLabel(requestFixture({ operation_kind: null, scene: 'subject_detect' }))).toBe('科目识别')
    expect(operationLabel(requestFixture({ operation_kind: null, scene: 'future-scene' }))).toBe('其他模型调用')
    expect(formatCount(null)).toBe('—')
    expect(formatCount(0)).toBe('0')
  })
})
