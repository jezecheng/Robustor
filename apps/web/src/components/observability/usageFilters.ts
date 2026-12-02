import type { AiUsageFilters, UsageBucket } from '../../api/queries/aiUsage'
import { normalizeAiUsageFilters } from '../../api/queries/aiUsage'
import { businessMonthRange, businessRangeToUtc, businessRecentDays, businessToday, parseApiTime, type ApiTime } from '../../utils/time'

export type UsagePreset = 'today' | '7d' | 'month' | 'all' | 'custom'
/** UI state is separate from the applied server FilterSpec. */
export type UsageFilterDraft = {
  preset: UsagePreset
  startDate: string
  endDate: string
  scene: string
  subject: string
  documentId: string
  model: string
  providerName: string
  requestStatus: '' | NonNullable<AiUsageFilters['request_status']>
  operationStatus: '' | NonNullable<AiUsageFilters['operation_status']>
}

export const USAGE_PRESETS: { value: UsagePreset; label: string }[] = [
  { value: 'today', label: '今天' }, { value: '7d', label: '近 7 天' },
  { value: 'month', label: '本月' }, { value: 'all', label: '全部' },
  { value: 'custom', label: '自定义' },
]

export function createUsageFilterDraft(now?: ApiTime): UsageFilterDraft {
  const dates = businessRecentDays(7, now)
  return { preset: '7d', startDate: dates.start, endDate: dates.end, scene: '', subject: '', documentId: '', model: '', providerName: '', requestStatus: '', operationStatus: '' }
}

export function selectUsagePreset(draft: UsageFilterDraft, preset: UsagePreset, now?: ApiTime): UsageFilterDraft {
  if (preset === 'all' || preset === 'custom') return { ...draft, preset }
  const today = businessToday(now)
  const range = preset === 'today' ? { start: today, end: today }
    : preset === 'month' ? businessMonthRange(now) : businessRecentDays(7, now)
  return { ...draft, preset, startDate: range.start, endDate: range.end }
}

export function filtersFromDraft(draft: UsageFilterDraft): AiUsageFilters {
  if (draft.preset !== 'all' && (!draft.startDate || !draft.endDate)) throw new RangeError('请填写 GMT+8 开始与结束日期')
  const range = draft.preset === 'all' ? {} : businessRangeToUtc(draft.startDate, draft.endDate)
  return normalizeAiUsageFilters({
    ...range, scene: draft.scene, subject: draft.subject, document_id: draft.documentId,
    model: draft.model, provider_name: draft.providerName,
    request_status: draft.requestStatus || undefined,
    operation_status: draft.operationStatus || undefined,
  })
}

export function usageBucket(filters: AiUsageFilters): UsageBucket {
  const start = parseApiTime(filters.start)
  const end = parseApiTime(filters.end)
  return !start || !end || end.getTime() - start.getTime() > 92 * 86_400_000 ? 'month' : 'day'
}

export function appliedRangeLabel(draft: UsageFilterDraft): string {
  return draft.preset === 'all' ? '全部时间' : `${draft.startDate} 至 ${draft.endDate}（含首尾日）`
}
