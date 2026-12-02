import { UploadMachine, isUploadBusy, uploadRecord } from './uploadMachine'
import type { UploadBatchRecord, UploadBatchSnapshot, UploadMachineOptions } from './uploadMachine'

export const OPEN_UPLOAD_EVENT = 'robustor:open-upload'
export type OpenUploadDetail = { operationId?: string; clientBatchId?: string; newBatch?: boolean }

export function openUploadDialog(detail?: OpenUploadDetail) {
  window.dispatchEvent(new CustomEvent<OpenUploadDetail>(OPEN_UPLOAD_EVENT, { detail }))
}

export type UploadQueueSnapshot = {
  batches: readonly UploadBatchSnapshot[]
  persistenceError: string | null
}

type QueueOptions = Omit<UploadMachineOptions, 'record' | 'onFilesSettled'> & {
  storage?: Pick<Storage, 'getItem' | 'setItem'>
  storageKey?: string
}

/** Mount once above routes. Closing a dialog/navigation never destroys failed Files or their identities. */
export class UploadQueue {
  private machines = new Map<string, UploadMachine>()
  private listeners = new Set<() => void>()
  private settledListeners = new Set<(snapshot: UploadBatchSnapshot) => void>()
  private snapshot: UploadQueueSnapshot = { batches: [], persistenceError: null }
  private readonly storageKey: string
  private persistenceBlocked = false

  constructor(private readonly options: QueueOptions) {
    this.storageKey = options.storageKey ?? 'robustor:upload-receipts:v1'
    try {
      const stored = options.storage?.getItem(this.storageKey)
      if (stored) {
        const records: unknown = JSON.parse(stored)
        if (!Array.isArray(records) || !records.every(isUploadRecord)) throw new Error('invalid local receipts')
        for (const record of records) this.register(record)
      }
    } catch {
      this.persistenceBlocked = true
      this.snapshot = { ...this.snapshot, persistenceError: '本地上传回执无法恢复，请在任务中心确认已接收文件，勿盲目重复上传。' }
    }
    this.refresh(false)
  }

  getSnapshot = () => this.snapshot
  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => { this.listeners.delete(listener) }
  }
  onFilesSettled = (listener: (snapshot: UploadBatchSnapshot) => void) => {
    this.settledListeners.add(listener)
    return () => { this.settledListeners.delete(listener) }
  }
  getBatch = (clientBatchId: string) => this.machines.get(clientBatchId)
  getBatchForOperation = (operationId: string) =>
    [...this.machines.values()].find((machine) => machine.getSnapshot().operationId === operationId)

  createBatch() {
    const machine = this.register()
    this.refresh()
    return machine
  }

  openBatch(detail?: OpenUploadDetail) {
    if (detail?.clientBatchId) return this.getBatch(detail.clientBatchId)
    if (detail?.operationId) return this.getBatchForOperation(detail.operationId)
    if (!detail?.newBatch) {
      const resumable = [...this.machines.values()].reverse().find((machine) => {
        const snapshot = machine.getSnapshot()
        return isUploadBusy(snapshot) || snapshot.files.some((file) => file.status !== 'accepted') ||
          !snapshot.hasSubmitted || snapshot.completion !== 'completed'
      })
      if (resumable) return resumable
    }
    return this.createBatch()
  }

  private register(record?: UploadBatchRecord) {
    const machine = new UploadMachine({
      ...this.options, record,
      onFilesSettled: (snapshot) => this.settledListeners.forEach((listener) => listener(snapshot)),
    })
    this.machines.set(machine.getSnapshot().clientBatchId, machine)
    machine.subscribe(() => this.refresh())
    return machine
  }

  private refresh(persist = true) {
    this.snapshot = { ...this.snapshot, batches: [...this.machines.values()].map((machine) => machine.getSnapshot()) }
    if (persist && this.options.storage && !this.persistenceBlocked) {
      try {
        this.options.storage.setItem(this.storageKey, JSON.stringify(this.snapshot.batches.map(uploadRecord)))
      } catch {
        this.snapshot = { ...this.snapshot, persistenceError: '无法保存本地上传回执；刷新前请记录批次编号，失败文件仍保留在当前页面。' }
      }
    }
    this.listeners.forEach((listener) => listener())
  }
}

/** Local storage validation only; server responses must be decoded against generated DTOs separately. */
function isUploadRecord(value: unknown): value is UploadBatchRecord {
  if (!value || typeof value !== 'object' || !('version' in value) || value.version !== 1 || !('snapshot' in value)) return false
  const snapshot = value.snapshot
  if (!snapshot || typeof snapshot !== 'object') return false
  const s = snapshot as Record<string, unknown>
  if (typeof s.clientBatchId !== 'string' || !s.clientBatchId || typeof s.createdAtMs !== 'number' || !Number.isFinite(s.createdAtMs) ||
      !(s.operationId === null || typeof s.operationId === 'string') || typeof s.hasSubmitted !== 'boolean' ||
      !['selecting', 'creating', 'create_failed', 'uploading', 'finalizing', 'settled'].includes(String(s.phase)) ||
      !['not_requested', 'pending', 'completed', 'failed'].includes(String(s.completion)) ||
      !(s.batchError === null || typeof s.batchError === 'string') ||
      !(s.completionError === null || typeof s.completionError === 'string') ||
      !Array.isArray(s.validationIssues) || !s.validationIssues.every((item) => typeof item === 'string') || !Array.isArray(s.files)) return false
  const ids = new Set<string>()
  return s.files.every((file: unknown) => {
    if (!file || typeof file !== 'object') return false
    const f = file as Record<string, unknown>
    const d = f.descriptor as Record<string, unknown> | undefined
    const p = f.progress as Record<string, unknown> | undefined
    if (typeof f.fileClientId !== 'string' || !f.fileClientId || ids.has(f.fileClientId) ||
        !['ready', 'checking', 'uploading', 'accepted', 'failed'].includes(String(f.status)) ||
        !Number.isInteger(f.attempts) || Number(f.attempts) < 0 || typeof f.receiptUncertain !== 'boolean' ||
        !(f.error === null || typeof f.error === 'string') ||
        !d || typeof d.name !== 'string' || typeof d.type !== 'string' || typeof d.size !== 'number' || d.size < 0 ||
        typeof d.lastModified !== 'number' || !p || typeof p.loaded !== 'number' || p.loaded < 0 ||
        !(p.total === null || (typeof p.total === 'number' && p.total > 0))) return false
    ids.add(f.fileClientId)
    if (f.receipt === null) return f.status !== 'accepted'
    if (!f.receipt || typeof f.receipt !== 'object') return false
    const r = f.receipt as Record<string, unknown>
    return f.status === 'accepted' && r.operationId === s.operationId && r.fileClientId === f.fileClientId &&
      typeof r.documentId === 'string' && Boolean(r.documentId) && typeof r.taskId === 'string' && Boolean(r.taskId) &&
      typeof r.sourceName === 'string'
  })
}
