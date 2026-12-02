import { useState } from 'react'
import { useAiUsageRequests, useAiUsageSummary } from '../api/queries/aiUsage'
import { ObservationError } from '../components/observability/ObservationState'
import { RequestTable } from '../components/observability/RequestTable'
import { UsageFilterForm } from '../components/observability/UsageFilterForm'
import { UsageSummaryCards } from '../components/observability/UsageSummaryCards'
import { UsageTrend } from '../components/observability/UsageTrend'
import { appliedRangeLabel, createUsageFilterDraft, filtersFromDraft, usageBucket } from '../components/observability/usageFilters'
import { formatDateTime } from '../utils/time'
import '../components/observability/observability.css'

export default function AiUsage() {
  const [initial] = useState(() => createUsageFilterDraft())
  const [draft, setDraft] = useState(initial)
  const [appliedDraft, setAppliedDraft] = useState(initial)
  const [filters, setFilters] = useState(() => filtersFromDraft(initial))
  const [validation, setValidation] = useState('')
  const [page, setPage] = useState(1)
  const [size, setSize] = useState(20)
  const bucket = usageBucket(filters)
  const summary = useAiUsageSummary(filters, bucket)
  const requests = useAiUsageRequests(filters, page, size)
  const refreshing = summary.isFetching || requests.isFetching

  function apply() {
    try {
      const next = filtersFromDraft(draft)
      setValidation('')
      setFilters(next)
      setAppliedDraft(draft)
      setPage(1)
    } catch (error) {
      setValidation(error instanceof Error ? error.message : '请核对 GMT+8 日期范围')
    }
  }

  function reset() {
    const next = createUsageFilterDraft()
    setDraft(next)
    setAppliedDraft(next)
    setFilters(filtersFromDraft(next))
    setValidation('')
    setPage(1)
  }

  return <div className="page">
    <header className="page-head obs-wrap"><div><h1 className="page-title">AI 用量与请求</h1><p className="page-desc">追踪每次 HTTP 尝试、老师操作及估算费用。未知用量 / 价格不视为免费。</p></div><div className="page-actions"><button className="btn btn-secondary btn-sm" type="button" disabled={refreshing} onClick={() => { void summary.refetch(); void requests.refetch() }}>{refreshing ? '刷新中…' : '刷新'}</button></div></header>
    <UsageFilterForm draft={draft} onChange={(next) => { setDraft(next); setValidation('') }} onApply={apply} onReset={reset}
      pendingChanges={JSON.stringify(draft) !== JSON.stringify(appliedDraft)} error={validation} requests={requests.data?.items} />
    <div className="row-wrap"><p className="obs-note">已应用：{appliedRangeLabel(appliedDraft)} · 按操作开始时间 · GMT+8</p>{summary.data?.server_now && <p className="obs-note">服务器统计时间：{formatDateTime(summary.data.server_now)}</p>}</div>
    {summary.isError && <ObservationError title={summary.data ? '汇总更新失败，显示上次统计' : '用量汇总读取失败'} error={summary.error} onRetry={() => void summary.refetch()} />}
    <UsageSummaryCards totals={summary.data?.totals} loading={summary.isPending} />
    <RequestTable data={requests.data} loading={requests.isPending} fetching={requests.isFetching} placeholder={requests.isPlaceholderData}
      error={requests.error} page={page} size={size} onPage={setPage} onSize={(next) => { setSize(next); setPage(1) }} onRetry={() => void requests.refetch()} />
    <UsageTrend series={summary.data?.series ?? []} bucket={summary.data?.bucket ?? bucket} />
  </div>
}
