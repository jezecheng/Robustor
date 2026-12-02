import { useEffect, useState, useSyncExternalStore } from 'react'
import { useSearchParams } from 'react-router-dom'
import { defaultTaskGateway, useTaskAction, useTaskDetail, useTasks } from '../api/queries/tasks'
import type { TaskGateway } from '../api/queries/tasks'
import { ApiError } from '../api/client'
import { DeleteJobDialog } from '../components/DeleteJobDialog'
import { TaskActionDialog } from '../components/tasks/TaskActionDialog'
import { TaskCenterView } from '../components/tasks/TaskCenterView'
import { TaskDetailPanel } from '../components/tasks/TaskDetailPanel'
import type { TaskDetailSlots } from '../components/tasks/TaskDetailPanel'
import { taskPageHasActive } from '../components/tasks/taskProgress'
import { DEFAULT_TASK_FILTERS, taskHasActivity } from '../components/tasks/taskView'
import type { TaskCardView, TaskFiltersView, TaskFormatters } from '../components/tasks/taskView'
import { useTaskClock } from '../components/tasks/useTaskClock'
import { defaultTaskFormatters } from '../components/tasks/taskFormatters'
import { UploadBatchReceipts } from '../components/upload/UploadBatchReceipts'
import { openUploadDialog } from '../components/upload/uploadQueue'
import type { UploadQueue } from '../components/upload/uploadQueue'
import { getDefaultUploadQueue } from '../components/upload/defaultUploadQueue'
import { Button } from '../ui/Button'
import { EventLogViewer } from '../components/observability/EventLogViewer'
import { TaskRequests } from '../components/observability/TaskRequests'

const defaultSlots: TaskDetailSlots = {
  events: (scope) => <EventLogViewer jobId={scope.jobId} active={scope.poll} />,
  requests: (scope) => <TaskRequests jobId={scope.jobId} active={scope.poll} />,
}

export type JobsProps = {
  /** Overrides are for controlled tests/integration; production has typed defaults, never fixture defaults. */
  gateway?: TaskGateway
  formatters?: TaskFormatters
  slots?: TaskDetailSlots
  uploadQueue?: UploadQueue
}

export default function Jobs({ gateway = defaultTaskGateway, formatters = defaultTaskFormatters,
  slots = defaultSlots, uploadQueue = getDefaultUploadQueue() }: JobsProps) {
  const [params, setParams] = useSearchParams()
  const operationId = params.get('operation')
  const linkedTaskId = params.get('task')
  const [filters, setFilters] = useState<TaskFiltersView>({ ...DEFAULT_TASK_FILTERS, operationId: operationId ?? undefined })
  const [viewingTaskId, setViewingTaskId] = useState<string | undefined>(linkedTaskId ?? undefined)
  const [action, setAction] = useState<{ task: TaskCardView; kind: 'cancel' | 'retry' } | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<TaskCardView | null>(null)
  const tasks = useTasks(gateway, filters)
  const detail = useTaskDetail(gateway, viewingTaskId)
  const taskAction = useTaskAction(gateway)
  const uploads = useSyncExternalStore(uploadQueue.subscribe, uploadQueue.getSnapshot, uploadQueue.getSnapshot)
  const listClock = tasks.data?.clock
  const detailClock = detail.data?.clock
  const clock = detailClock && (!listClock || detailClock.serverNowMs > listClock.serverNowMs ||
    (detailClock.serverNowMs === listClock.serverNowMs && detailClock.receivedAtMs > listClock.receivedAtMs)) ? detailClock : listClock
  const serverNowMs = useTaskClock(clock,
    Boolean(tasks.data && (tasks.data.hasActiveTasks ?? taskPageHasActive(tasks.data.groups))) || Boolean(detail.data &&
      (taskHasActivity(detail.data.task) || (detail.data.children?.active ?? 0) > 0)))

  useEffect(() => {
    setFilters((previous) => previous.operationId === (operationId ?? undefined) ? previous
      : { ...DEFAULT_TASK_FILTERS, operationId: operationId ?? undefined })
  }, [operationId])
  useEffect(() => { if (linkedTaskId) setViewingTaskId(linkedTaskId) }, [linkedTaskId])

  return <div className="page">
    <div className="page-head">
      <div><h1 className="page-title">任务中心</h1><p className="page-desc">查看每份试卷的排队、处理与待校验结果。上传提交后即可离开，不必等待 AI。</p></div>
    </div>
    <UploadBatchReceipts batches={uploads.batches} highlightedOperationId={operationId}
      onResume={(clientBatchId) => openUploadDialog({ clientBatchId })} />
    {uploads.persistenceError && <div role="alert" style={{ color: 'var(--warn)' }}>{uploads.persistenceError}</div>}
    {operationId && <div className="row-wrap">
      <span className="tag">当前操作批次</span><span className="grow muted" style={{ overflowWrap: 'anywhere' }}>{operationId}</span>
      <Button size="sm" variant="ghost" onClick={() => { const next = new URLSearchParams(params); next.delete('operation'); setParams(next) }}>查看全部任务</Button>
    </div>}
    <TaskCenterView data={tasks.data} loading={tasks.isLoading} refreshing={tasks.isFetching} error={tasks.error?.message}
        filters={filters} onFiltersChange={setFilters} onRefresh={() => { void tasks.refetch() }} onOpenUpload={() => openUploadDialog()}
        onViewDetail={setViewingTaskId} onAction={(task, kind) => { taskAction.reset(); setAction({ task, kind }) }}
        onDelete={(task) => setDeleteTarget(task)}
        formatters={formatters} serverNowMs={serverNowMs}
        highlightedOperationId={operationId} highlightedTaskId={linkedTaskId}
        actionPendingTaskId={taskAction.isPending ? action?.task.id : undefined} />
      {viewingTaskId && <TaskDetailPanel key={viewingTaskId} open taskId={viewingTaskId} detail={detail.data} loading={detail.isLoading}
        error={detail.error?.message} onClose={() => setViewingTaskId(undefined)} slots={slots} formatters={formatters}
        serverNowMs={serverNowMs} />}
      {action && <TaskActionDialog key={`${action.task.id}:${action.kind}`} task={action.task} action={action.kind}
        pending={taskAction.isPending} error={taskAction.error?.message} onClose={() => setAction(null)}
        requireChargeAcknowledgement={taskAction.error instanceof ApiError && taskAction.error.code === 'possible_charge_requires_acknowledgement'}
        onConfirm={(request) => taskAction.mutate(request, { onSuccess: (result) => {
          setAction(null)
          if (request.action === 'retry') {
            setViewingTaskId(undefined)
            setFilters({ ...DEFAULT_TASK_FILTERS, operationId: result.operationId ?? undefined })
            const next = new URLSearchParams(params)
            next.delete('task')
            if (result.operationId) next.set('operation', result.operationId)
            else next.delete('operation')
            setParams(next)
          }
        } })} />}
      {deleteTarget && <DeleteJobDialog key={deleteTarget.id}
        jobId={deleteTarget.id}
        jobName={deleteTarget.sourceName}
        jobType={deleteTarget.kind === 'ingest' ? 'ingest' : 'exam'}
        open onClose={() => setDeleteTarget(null)}
        onDeleted={() => { setDeleteTarget(null); void tasks.refetch() }} />}
  </div>
}
