import { Link, useParams } from 'react-router-dom'
import { useAiRequest, useAiRequestDebug, useDownloadRequestDebug } from '../api/queries/aiUsage'
import { ObservationEmpty, ObservationError, ObservationLoading } from '../components/observability/ObservationState'
import { RequestDetailContent } from '../components/observability/RequestDetail'
import { DebugSnapshotViewer } from '../components/observability/SafeJsonViewer'
import '../components/observability/observability.css'

/** Integrator registers /debug/requests/:requestId under the teacher route guard. */
export default function RequestDebug() {
  const { requestId } = useParams<{ requestId: string }>()
  const request = useAiRequest(requestId)
  const hasDebug = request.data?.has_debug === true
  const debug = useAiRequestDebug(requestId, hasDebug)
  const download = useDownloadRequestDebug()
  const refreshing = request.isFetching || (hasDebug && debug.isFetching)

  return <div className="page">
    <header className="page-head obs-wrap"><div><h1 className="page-title">模型请求调试</h1><p className="page-desc">只读、鉴权后的脱敏快照。HTTP 成功与解析、业务应用结果分别记录。</p></div><div className="page-actions obs-wrap">
      <Link className="btn btn-secondary btn-sm" to="/ai-usage">返回 AI 用量</Link>
      <button className="btn btn-secondary btn-sm" type="button" disabled={!requestId || refreshing} onClick={() => { void request.refetch(); if (hasDebug) void debug.refetch() }}>{refreshing ? '刷新中…' : '刷新'}</button>
      <button className="btn btn-primary btn-sm" type="button" disabled={!requestId || !hasDebug || download.isPending} onClick={() => requestId && download.mutate(requestId)}>{download.isPending ? '下载中…' : '下载调试 ZIP'}</button>
    </div></header>
    {!requestId && <ObservationEmpty title="未指定请求 ID" />}
    {requestId && request.isPending && <ObservationLoading>正在读取请求信息…</ObservationLoading>}
    {request.isError && <ObservationError title="请求信息读取失败" error={request.error} onRetry={() => void request.refetch()} />}
    {download.isError && <ObservationError title="调试 ZIP 下载失败" error={download.error} />}
    {download.isSuccess && <p className="obs-note" role="status">调试 ZIP 已交给浏览器下载。</p>}
    {request.data && <section className="card"><RequestDetailContent request={request.data} /></section>}
    {request.data && !hasDebug && <ObservationEmpty title="此记录暂无可用调试快照">历史逻辑记录可能没有实际请求快照；不会伪造请求内容或尝试次数。</ObservationEmpty>}
    {hasDebug && debug.isPending && <ObservationLoading>正在读取脱敏调试快照…</ObservationLoading>}
    {hasDebug && debug.isError && <ObservationError title="调试快照读取失败" error={debug.error} onRetry={() => void debug.refetch()} />}
    {hasDebug && debug.data !== undefined && <DebugSnapshotViewer value={debug.data} />}
  </div>
}
