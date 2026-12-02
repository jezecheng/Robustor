import { describe, expect, it } from 'vitest'
import { appliedRangeLabel, createUsageFilterDraft, filtersFromDraft, selectUsagePreset, usageBucket } from './usageFilters'

describe('GMT+8 applied usage filters', () => {
  const now = '2026-12-02T01:30:00Z'
  it('uses seven inclusive business dates and an exclusive UTC end boundary', () => {
    const draft = createUsageFilterDraft(now)
    expect(draft.startDate).toBe('2026-11-26')
    expect(draft.endDate).toBe('2026-12-02')
    const filters = filtersFromDraft(draft)
    expect(filters.start).toBe('2026-11-25T16:00:00.000Z')
    expect(filters.end).toBe('2026-12-02T16:00:00.000Z')
    expect(filters.time_basis).toBe('operation_started_at')
    expect(filters.business_timezone).toBe('Asia/Shanghai')
    expect(filters).not.toHaveProperty('start_date')
  })

  it('uses the GMT+8 month even when the browser reference instant is still November', () => {
    const draft = selectUsagePreset(createUsageFilterDraft(now), 'month', '2026-11-30T17:00:00Z')
    expect(draft.startDate).toBe('2026-12-01')
    expect(draft.endDate).toBe('2026-12-01')
    expect(filtersFromDraft(draft).start).toBe('2026-11-30T16:00:00.000Z')
  })

  it('includes today, permits all time, and leaves custom edits unapplied', () => {
    const draft = createUsageFilterDraft(now)
    const today = selectUsagePreset(draft, 'today', now)
    expect(today.startDate).toBe(today.endDate)
    const all = selectUsagePreset(draft, 'all', now)
    expect(filtersFromDraft(all)).not.toHaveProperty('start')
    expect(filtersFromDraft(all)).not.toHaveProperty('end')
    expect(appliedRangeLabel(all)).toBe('全部时间')
    expect(selectUsagePreset(draft, 'custom', now).startDate).toBe(draft.startDate)
    expect(usageBucket(filtersFromDraft(all))).toBe('month')
  })

  it('keeps request and operation statuses separate and trims exact-match names', () => {
    const filters = filtersFromDraft({ ...createUsageFilterDraft(now), requestStatus: 'failed', operationStatus: 'succeeded', documentId: ' document-1 ', model: ' model ', providerName: ' provider ' })
    expect(filters.request_status).toBe('failed')
    expect(filters.operation_status).toBe('succeeded')
    expect(filters.document_id).toBe('document-1')
    expect(filters.model).toBe('model')
    expect(filters.provider_name).toBe('provider')
  })

  it('rejects invalid or reversed dates without swapping them or losing the final day', () => {
    const draft = createUsageFilterDraft(now)
    expect(() => filtersFromDraft({ ...draft, startDate: '2026-02-29' })).toThrow()
    expect(() => filtersFromDraft({ ...draft, startDate: '2026-12-03' })).toThrow()
    expect(() => filtersFromDraft({ ...draft, endDate: '' })).toThrow(/请填写/)
  })
})
