import { useState } from 'react'
import { useAiUsageRequests } from '../../api/queries/aiUsage'
import { ObservationEmpty } from './ObservationState'
import { RequestTable } from './RequestTable'

export type TaskRequestsProps = { jobId?: string; operationId?: string; active?: boolean }

function ScopedRequests({ jobId, operationId, active = false }: TaskRequestsProps) {
  const [page, setPage] = useState(1)
  const [size, setSize] = useState(20)
  const query = useAiUsageRequests(
    { job_id: jobId, operation_id: operationId, include_descendants: Boolean(jobId) },
    page, size, { enabled: Boolean(jobId || operationId), active },
  )
  return <div className="obs-stack">
    <p className="obs-note">{jobId ? '包含此任务及其子任务的请求。' : '包含此操作下的请求。'}自动 HTTP 重试独立记账；历史逻辑记录不伪装为单次尝试。</p>
    <RequestTable data={query.data} loading={query.isPending} fetching={query.isFetching}
      placeholder={query.isPlaceholderData} error={query.error} page={page} size={size}
      onPage={setPage} onSize={(next) => { setSize(next); setPage(1) }} onRetry={() => void query.refetch()} />
  </div>
}

/** F1 slot: unmount hidden panels; active controls polling, not visibility. */
export function TaskRequests(props: TaskRequestsProps) {
  if (!props.jobId && !props.operationId) return <ObservationEmpty title="尚未关联任务或操作" />
  return <ScopedRequests key={`${props.jobId ?? ''}:${props.operationId ?? ''}`} {...props} />
}
