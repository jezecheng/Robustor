import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { taskQueryKeys } from '../../api/queries/tasks'
import { UploadExamDialog } from './UploadExamDialog'
import { getDefaultUploadQueue } from './defaultUploadQueue'
import { OPEN_UPLOAD_EVENT } from './uploadQueue'
import type { OpenUploadDetail, UploadQueue } from './uploadQueue'

export type UploadDialogHostProps = {
  queue?: UploadQueue
  maxFileBytes?: number | null
  onMissingBatch?: (detail: OpenUploadDetail) => void
}

/** The Layout owner mounts this exactly once; F1 intentionally does not modify Layout. */
export function UploadDialogHost({ queue = getDefaultUploadQueue(), maxFileBytes, onMissingBatch }: UploadDialogHostProps = {}) {
  const [activeBatchId, setActiveBatchId] = useState<string | null>(null)
  const snapshot = useSyncExternalStore(queue.subscribe, queue.getSnapshot, queue.getSnapshot)
  const navigate = useNavigate()
  const location = useLocation()
  const queryClient = useQueryClient()
  const seenReceipts = useRef(new Set<string>())

  useEffect(() => {
    let changed = false
    for (const batch of snapshot.batches) {
      for (const file of batch.files) {
        if (!file.receipt) continue
        const key = `${file.receipt.operationId}:${file.fileClientId}`
        if (!seenReceipts.current.has(key)) { seenReceipts.current.add(key); changed = true }
      }
    }
    if (changed) void queryClient.invalidateQueries({ queryKey: taskQueryKeys.all })
  }, [snapshot.batches, queryClient])

  // Layout effects ensure the legacy /upload passive redirect can dispatch the event on first mount.
  useLayoutEffect(() => {
    const open = (event: Event) => {
      const detail = (event as CustomEvent<OpenUploadDetail>).detail
      const machine = queue.openBatch(detail)
      if (machine) setActiveBatchId(machine.getSnapshot().clientBatchId)
      else if (detail) onMissingBatch?.(detail)
    }
    window.addEventListener(OPEN_UPLOAD_EVENT, open)
    return () => window.removeEventListener(OPEN_UPLOAD_EVENT, open)
  }, [queue, onMissingBatch])

  useEffect(() => queue.onFilesSettled((batch) => {
    if (!batch.operationId) return
    void queryClient.invalidateQueries({ queryKey: taskQueryKeys.all })
    setActiveBatchId((current) => current === batch.clientBatchId ? null : current)
    const destination = `/jobs?operation=${encodeURIComponent(batch.operationId)}`
    if (`${location.pathname}${location.search}` !== destination) navigate(destination)
  }), [queue, navigate, location.pathname, location.search, queryClient])

  const controller = activeBatchId ? queue.getBatch(activeBatchId) : undefined
  if (!controller) return null
  return <UploadExamDialog open controller={controller} maxFileBytes={maxFileBytes}
    persistenceError={snapshot.persistenceError}
    onClose={() => setActiveBatchId(null)}
    onNewBatch={() => setActiveBatchId(queue.createBatch().getSnapshot().clientBatchId)} />
}
