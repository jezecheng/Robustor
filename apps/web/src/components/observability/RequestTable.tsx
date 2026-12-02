import { Fragment, useEffect, useId, useState, type ReactNode } from 'react'
import { requestDebugRoute, useDownloadRequestDebug, type AiRequest, type AiUsageRequestList } from '../../api/queries/aiUsage'
import { formatDateTime, formatDuration } from '../../utils/time'
import { attemptLabel, businessStatusLabel, formatCount, operationLabel, requestCost, requestToken, REQUEST_STATUS_LABELS, shortId, statusTone } from './format'
import { ObservationEmpty, ObservationError, ObservationLoading } from './ObservationState'
import { RequestDetail, RequestDetailContent } from './RequestDetail'
import { safeObservationText } from './redaction'
import './observability.css'

export type RequestTableProps = {
  data?: AiUsageRequestList
  loading?: boolean
  fetching?: boolean
  placeholder?: boolean
  error?: unknown
  page: number
  size: number
  onPage: (page: number) => void
  onSize: (size: number) => void
  onRetry?: () => void
}

export type PureRequestTableProps = RequestTableProps & {
  renderDetail?: (request: AiRequest) => ReactNode
  onDownload?: (requestId: string) => void
  downloadingId?: string
}

function Badge({ value, children }: { value?: string | null; children: ReactNode }) {
  return <span className="obs-badge" data-tone={statusTone(value)}>{children}</span>
}

/** Data-only table. No query is needed unless a supplied action/slot uses one. */
export function PureRequestTable({
  data, loading = false, fetching = false, placeholder = false, error,
  page, size, onPage, onSize, onRetry, renderDetail, onDownload, downloadingId,
}: PureRequestTableProps) {
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set())
  const prefix = useId()
  useEffect(() => setExpanded(new Set()), [page, size])
  const items = data?.items ?? []
  const total = data?.total
  const pages = Math.max(1, Math.ceil((total ?? 0) / size))
  const busy = loading || fetching

  function toggle(id: string) {
    setExpanded((previous) => {
      const next = new Set(previous)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  return <section className="card obs-request-card" aria-busy={busy}>
    <header className="card-head obs-wrap">
      <div className="grow"><h2 className="card-title">模型请求明细</h2><p className="card-sub">请求开始时间倒序 · 共 {formatCount(total)} 条记录 · 时间为 GMT+8</p></div>
      {fetching && data && <span className="obs-note" role="status">{placeholder ? `正在读取第 ${page} 页，暂显示上一页记录…` : '正在更新请求记录…'}</span>}
    </header>
    {Boolean(error) && <ObservationError title={data ? '刷新失败，仍显示上次记录' : '请求明细读取失败'} error={error} onRetry={onRetry} />}
    {loading && !data && !error && <ObservationLoading>正在读取模型请求…</ObservationLoading>}
    {!loading && !error && items.length === 0 && <ObservationEmpty title="此筛选下暂无模型请求">可调整筛选或在任务发起后刷新；这里不会自动调用 AI。</ObservationEmpty>}
    {items.length > 0 && <div className="obs-table-scroll" role="region" aria-label="模型请求表，可横向滚动" tabIndex={0}>
      <table className="obs-table obs-request-table">
        <caption className="obs-sr-only">每条真实 HTTP 尝试独立显示；历史逻辑记录不代表一次 HTTP 请求。缓存与推理不额外计入总 Token。</caption>
        <thead><tr>
          <th scope="col">请求开始时间</th><th scope="col">请求 ID / 尝试</th><th scope="col">模型 / Provider</th>
          <th scope="col">操作 / 试卷 / 题目</th><th scope="col">请求状态</th><th scope="col">业务状态</th>
          <th scope="col" className="obs-number">总 Token</th><th scope="col" className="obs-number">输入</th><th scope="col" className="obs-number">输出</th>
          <th scope="col">耗时</th><th scope="col">估算费用</th><th scope="col">详情 / 调试</th>
        </tr></thead>
        <tbody>{items.map((request) => {
          const open = expanded.has(request.id)
          const detailId = `${prefix}-${request.id}`
          const legacy = request.record_kind !== 'http_attempt'
          const business = request.business_status ?? request.application_status ?? request.parse_status
          const duration = request.request_started_at && request.request_finished_at && request.latency_ms !== null && request.latency_ms !== undefined
            ? request.latency_ms / 1000 : null
          return <Fragment key={request.id}>
            <tr>
              <td className="obs-nowrap"><span className="mono">{formatDateTime(request.request_started_at)}</span>{legacy && <small className="obs-secondary">记录于 {formatDateTime(request.created_at)}</small>}</td>
              <td><span className="mono obs-id" title={request.id}>{shortId(request.id)}</span><small className="obs-secondary">{attemptLabel(request)}</small><small className="obs-secondary obs-id" title={legacy ? undefined : request.provider_request_id ?? undefined}>服务商 ID：{!legacy && request.provider_request_id ? shortId(request.provider_request_id) : '—'}</small></td>
              <td><strong className="obs-cell-title">{safeObservationText(request.model || '—')}</strong><small className="obs-secondary">{safeObservationText(request.provider_name || '—')}</small></td>
              <td><strong className="obs-cell-title">{operationLabel(request)}</strong><small className="obs-secondary obs-object">{safeObservationText(request.document_name || request.document_id || '试卷未关联')}{request.problem_number ? ` · 第 ${safeObservationText(request.problem_number)} 题` : request.problem_id ? ` · 题目 ${shortId(request.problem_id)}` : ''}</small></td>
              <td><Badge value={request.status}>{REQUEST_STATUS_LABELS[request.status ?? 'unknown']}</Badge>{request.http_status !== null && request.http_status !== undefined && <small className="obs-secondary">HTTP {request.http_status}</small>}</td>
              <td><Badge value={business}>{safeObservationText(businessStatusLabel(business))}</Badge></td>
              <td className="mono obs-number">{requestToken(request, 'total_tokens')}</td><td className="mono obs-number">{requestToken(request, 'prompt_tokens')}</td><td className="mono obs-number">{requestToken(request, 'completion_tokens')}</td>
              <td className="obs-nowrap">{formatDuration(duration)}</td><td className="mono obs-nowrap">{requestCost(request)}</td>
              <td><div className="obs-row-actions">
                <button className="btn btn-ghost btn-sm" type="button" aria-expanded={open} aria-controls={detailId} aria-label={`${open ? '收起' : '展开'}请求 ${request.id} 详情`} onClick={() => toggle(request.id)}>{open ? '收起' : '详情'}</button>
                {request.has_debug ? <a className="btn btn-ghost btn-sm" href={requestDebugRoute(request.id)} target="_blank" rel="noopener noreferrer" aria-label={`新窗口调试请求 ${request.id}`}>调试 ↗</a> : <span className="obs-note">无调试快照</span>}
                <button className="btn btn-ghost btn-sm" type="button" aria-label={`下载请求 ${request.id} 调试 ZIP`} disabled={!request.has_debug || !onDownload || Boolean(downloadingId)} onClick={() => onDownload?.(request.id)}>{downloadingId === request.id ? '下载中…' : 'ZIP'}</button>
              </div></td>
            </tr>
            {open && <tr id={detailId} className="obs-detail-row"><td colSpan={12}>{renderDetail ? renderDetail(request) : <RequestDetailContent request={request} />}</td></tr>}
          </Fragment>
        })}</tbody>
      </table>
    </div>}
    <footer className="obs-pagination">
      <span className="obs-note">第 {page} / {pages} 页 · 共 {formatCount(total)} 条</span>
      <label>每页条数<select className="input" aria-label="请求每页条数" value={size} disabled={busy} onChange={(event) => onSize(Number(event.target.value))}>{[20, 50, 100].map((value) => <option key={value} value={value}>{value} 条</option>)}</select></label>
      <button className="btn btn-secondary btn-sm" type="button" disabled={busy || page <= 1} onClick={() => onPage(page - 1)}>上一页</button>
      <button className="btn btn-secondary btn-sm" type="button" disabled={busy || !data || page >= pages} onClick={() => onPage(page + 1)}>下一页</button>
    </footer>
  </section>
}

/** Shared authenticated actions and lazy details for AiUsage and F1. */
export function RequestTable(props: RequestTableProps) {
  const download = useDownloadRequestDebug()
  return <div className="obs-stack">
    {download.isError && <ObservationError title="调试 ZIP 下载失败" error={download.error} />}
    {download.isSuccess && <p className="obs-note" role="status">调试 ZIP 已交给浏览器下载。</p>}
    <PureRequestTable {...props}
      downloadingId={download.isPending ? download.variables : undefined}
      onDownload={(id) => download.mutate(id)}
      renderDetail={(request) => <RequestDetail requestId={request.id} />}
    />
  </div>
}
