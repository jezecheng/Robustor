import { useAiRequest, type AiRequest } from '../../api/queries/aiUsage'
import { formatDateTime, formatDuration } from '../../utils/time'
import { attemptLabel, businessStatusLabel, operationLabel, requestCost, requestToken, REQUEST_STATUS_LABELS, sceneLabel } from './format'
import { safeObservationText } from './redaction'
import { SafeJsonViewer } from './SafeJsonViewer'
import { ObservationError, ObservationLoading } from './ObservationState'
import './observability.css'

function Fact({ label, value }: { label: string; value: string | number | null | undefined }) {
  return <div><dt>{label}</dt><dd>{value === null || value === undefined || value === '' ? '—' : safeObservationText(String(value))}</dd></div>
}

/** Pure presentation, also used by fixture tests and the standalone debug page. */
export function RequestDetailContent({ request }: { request: AiRequest }) {
  const legacy = request.record_kind !== 'http_attempt'
  const duration = request.request_started_at && request.request_finished_at && request.latency_ms !== null && request.latency_ms !== undefined
    ? request.latency_ms / 1000 : null
  return <div className="obs-detail">
    <div className="obs-detail-heading"><h3>请求详情</h3><span className="obs-note">{attemptLabel(request)}</span></div>
    {legacy && <p className="obs-notice">这是历史逻辑记录，无法确认实际 HTTP 尝试次数、服务商请求 ID 或完整调试数据。</p>}
    {request.usage_known !== true && <p className="obs-notice">服务商未返回可确认的用量；未知 Token 与费用不是 0。</p>}
    <dl className="obs-facts">
      <Fact label="内部请求 ID" value={request.id} />
      <Fact label="服务商请求 ID" value={legacy ? null : request.provider_request_id} />
      <Fact label="响应 ID" value={legacy ? null : request.response_id} />
      <Fact label="逻辑调用 ID" value={request.call_id} />
      <Fact label="操作 ID" value={request.operation_id} />
      <Fact label="任务 / 运行 ID" value={[request.job_id, request.run_id].filter(Boolean).join(' / ')} />
      <Fact label="操作" value={operationLabel(request)} />
      <Fact label="使用场景" value={sceneLabel(request.scene)} />
      <Fact label="试卷" value={request.document_name ?? request.document_id} />
      <Fact label="题目" value={request.problem_number ? `第 ${request.problem_number} 题` : request.problem_id} />
      <Fact label="模型 / Provider" value={`${request.model || '—'} / ${request.provider_name || '—'}`} />
      <Fact label="请求状态" value={REQUEST_STATUS_LABELS[request.status ?? 'unknown']} />
      <Fact label="HTTP 状态码" value={request.http_status} />
      <Fact label="请求开始（GMT+8）" value={formatDateTime(request.request_started_at)} />
      <Fact label="请求结束（GMT+8）" value={formatDateTime(request.request_finished_at)} />
      <Fact label="操作开始 / 筛选依据（GMT+8）" value={formatDateTime(request.operation_started_at)} />
      <Fact label="记录时间（GMT+8）" value={formatDateTime(request.created_at)} />
      <Fact label="解析状态" value={businessStatusLabel(request.parse_status)} />
      <Fact label="应用状态" value={businessStatusLabel(request.application_status)} />
      <Fact label="业务状态" value={businessStatusLabel(request.business_status)} />
      <Fact label="耗时" value={formatDuration(duration)} />
      <Fact label="总 Token" value={requestToken(request, 'total_tokens')} />
      <Fact label="输入 / 输出 Token" value={`${requestToken(request, 'prompt_tokens')} / ${requestToken(request, 'completion_tokens')}`} />
      <Fact label="缓存（输入子集）/ 推理（输出子集）" value={`${requestToken(request, 'cached_tokens')} / ${requestToken(request, 'reasoning_tokens')}`} />
      <Fact label="估算费用 / 历史价格快照" value={requestCost(request)} />
      <Fact label="Prompt 版本" value={request.prompt_version} />
      <Fact label="Prompt Hash" value={request.prompt_hash} />
    </dl>
    {request.error && <p className="obs-error" role="note">原因：{safeObservationText(request.error).slice(0, 2000)}</p>}
    <div className="obs-detail-blocks">
      {request.request_parameters && <details><summary>脱敏请求参数与 Prompt</summary><SafeJsonViewer value={request.request_parameters} title="脱敏请求参数" /></details>}
      {request.response && <details><summary>脱敏响应摘要</summary><SafeJsonViewer value={request.response} title="脱敏响应摘要" /></details>}
      {request.pricing_snapshot && <details><summary>请求时的价格与计费规则</summary><p className="obs-note">缓存属于输入，推理属于输出；费用使用请求发生时的价格快照，不按当前设置重算。</p><SafeJsonViewer value={{ pricing: request.pricing_snapshot, billing_policy: request.billing_policy }} title="历史价格快照" /></details>}
    </div>
  </div>
}

/** Mounted only when a row is expanded: no eager per-row detail requests. */
export function RequestDetail({ requestId, active = true }: { requestId: string; active?: boolean }) {
  const query = useAiRequest(requestId, active)
  return <div aria-busy={query.isFetching}>
    {query.isPending && active && <ObservationLoading>正在读取请求详情…</ObservationLoading>}
    {query.isError && <ObservationError title="请求详情读取失败" error={query.error} onRetry={() => void query.refetch()} />}
    {query.data && <><div className="obs-filter-actions" style={{ padding: '12px 16px 0' }}><button className="btn btn-secondary btn-sm" type="button" disabled={query.isFetching} onClick={() => void query.refetch()}>{query.isFetching ? '详情更新中…' : '刷新详情'}</button></div><RequestDetailContent request={query.data} /></>}
  </div>
}
