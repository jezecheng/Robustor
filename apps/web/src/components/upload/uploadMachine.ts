import { ApiError } from '../../api/client'
import type { ApiErrorOptions } from '../../api/client'
import { uuid } from '../../utils/uuid'

/** Client-side upload state, not API DTOs. The generated API adapter supplies UploadGateway. */
export type UploadReceiptView = {
  operationId: string
  fileClientId: string
  documentId: string
  taskId: string
  sourceName: string
}

export type UploadFileDescriptor = {
  name: string
  size: number
  type: string
  lastModified: number
}

export type UploadByteProgress = { loaded: number; total: number | null }
export type UploadFileState = 'ready' | 'checking' | 'uploading' | 'accepted' | 'failed'
export type UploadPhase = 'selecting' | 'creating' | 'create_failed' | 'uploading' | 'finalizing' | 'settled'

export type UploadFileView = {
  fileClientId: string
  descriptor: UploadFileDescriptor
  file: File | null
  status: UploadFileState
  attempts: number
  progress: UploadByteProgress
  receipt: UploadReceiptView | null
  error: string | null
  receiptUncertain: boolean
}

export type UploadBatchSnapshot = {
  clientBatchId: string
  createdAtMs: number
  operationId: string | null
  phase: UploadPhase
  hasSubmitted: boolean
  files: readonly UploadFileView[]
  validationIssues: readonly string[]
  batchError: string | null
  completion: 'not_requested' | 'pending' | 'completed' | 'failed'
  completionError: string | null
}

export type UploadGateway = {
  createBatch(input: {
    clientBatchId: string
    files: readonly { fileClientId: string; descriptor: UploadFileDescriptor }[]
  }): Promise<{ operationId: string }>
  /** null must mean the server confirmed there is no receipt; an unavailable lookup must reject. */
  findReceipt(operationId: string, fileClientId: string): Promise<UploadReceiptView | null>
  uploadFile(input: {
    operationId: string
    fileClientId: string
    file: File
    onProgress: (progress: UploadByteProgress) => void
  }): Promise<UploadReceiptView>
  completeBatch(input: {
    operationId: string
    files: readonly {
      fileClientId: string
      receipt: UploadReceiptView | null
      error: string | null
      receiptUncertain: boolean
    }[]
  }): Promise<void>
}

export class UploadTransferError extends ApiError {
  constructor(message: string, public readonly receiptUncertain: boolean, status = 0, options: ApiErrorOptions = {}) {
    super(message, status, options)
    this.name = 'UploadTransferError'
  }
}

export type UploadBatchRecord = {
  version: 1
  snapshot: Omit<UploadBatchSnapshot, 'files'> & {
    files: Array<Omit<UploadFileView, 'file'>>
  }
}

export type UploadMachineOptions = {
  gateway: UploadGateway
  maxFileBytes?: number | null
  concurrency?: number
  makeId?: () => string
  now?: () => number
  record?: UploadBatchRecord
  /** Fired as soon as all file HTTP requests settle, before batch completion and without waiting for AI. */
  onFilesSettled?: (snapshot: UploadBatchSnapshot) => void
}

const descriptorOf = (file: File): UploadFileDescriptor => ({
  name: file.name, size: file.size, type: file.type, lastModified: file.lastModified,
})

function sameFile(a: UploadFileDescriptor, b: UploadFileDescriptor) {
  // Browser MIME hints can change after a refresh; they are not a file identity.
  return a.name === b.name && a.size === b.size && a.lastModified === b.lastModified
}

function isPdf(file: File) {
  return /\.pdf$/i.test(file.name) && (!file.type || file.type === 'application/pdf' || file.type === 'application/x-pdf')
}

export function isUploadBusy(snapshot: UploadBatchSnapshot) {
  return ['creating', 'uploading', 'finalizing'].includes(snapshot.phase)
}

export function canSubmitUpload(snapshot: UploadBatchSnapshot) {
  if (isUploadBusy(snapshot)) return false
  return snapshot.files.some((item) =>
    (item.status === 'ready' || item.status === 'failed') &&
    (item.file !== null || (snapshot.operationId !== null && item.attempts > 0)),
  ) || (snapshot.operationId !== null && (snapshot.completion === 'failed' || snapshot.completion === 'pending'))
}

export function uploadRecord(snapshot: UploadBatchSnapshot): UploadBatchRecord {
  return {
    version: 1,
    snapshot: {
      ...snapshot,
      files: snapshot.files.map(({ file: _file, ...item }) => ({
        ...item, descriptor: { ...item.descriptor }, progress: { ...item.progress },
        receipt: item.receipt ? { ...item.receipt } : null,
      })),
    },
  }
}

/** Restoring never claims an interrupted HTTP request failed definitively, nor invents a File. */
function restoreSnapshot(record: UploadBatchRecord): UploadBatchSnapshot {
  const saved = record.snapshot
  return {
    ...saved,
    phase: saved.phase === 'selecting' ? 'selecting' : saved.operationId ? 'settled' : 'create_failed',
    files: saved.files.map((item) => {
      const interrupted = item.status === 'uploading' || item.status === 'checking'
      return {
        ...item,
        file: null,
        status: interrupted ? 'failed' : item.status,
        receiptUncertain: interrupted || item.receiptUncertain,
        error: interrupted ? '上传结果尚未确认，将先查询回执；如未收到，请重新选择原 PDF。' : item.error,
      }
    }),
  }
}

export class UploadMachine {
  private snapshot: UploadBatchSnapshot
  private listeners = new Set<() => void>()
  private inFlight: Promise<UploadBatchSnapshot> | null = null
  private readonly makeId: () => string
  private readonly concurrency: number

  constructor(private readonly options: UploadMachineOptions) {
    this.makeId = options.makeId ?? (() => uuid())
    const concurrency = options.concurrency ?? 2
    this.concurrency = Number.isFinite(concurrency) ? Math.max(1, Math.floor(concurrency)) : 2
    this.snapshot = options.record ? restoreSnapshot(options.record) : {
      clientBatchId: this.makeId(),
      createdAtMs: (options.now ?? Date.now)(),
      operationId: null,
      phase: 'selecting',
      hasSubmitted: false,
      files: [],
      validationIssues: [],
      batchError: null,
      completion: 'not_requested',
      completionError: null,
    }
  }

  getSnapshot = () => this.snapshot
  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => { this.listeners.delete(listener) }
  }

  private update(patch: Partial<UploadBatchSnapshot>) {
    this.snapshot = { ...this.snapshot, ...patch }
    this.listeners.forEach((listener) => listener())
  }

  private updateFile(fileClientId: string, patch: Partial<UploadFileView>) {
    this.update({ files: this.snapshot.files.map((item) =>
      item.fileClientId === fileClientId && item.status !== 'accepted' ? { ...item, ...patch } : item,
    ) })
  }

  addFiles(files: readonly File[]) {
    if (this.snapshot.hasSubmitted) return
    const items = [...this.snapshot.files]
    const issues: string[] = []
    for (const file of files) {
      const descriptor = descriptorOf(file)
      if (!isPdf(file)) {
        issues.push(`${file.name}：仅支持 PDF 文件。`)
      } else if (file.size === 0) {
        issues.push(`${file.name}：文件为空。`)
      } else if (this.options.maxFileBytes != null && file.size > this.options.maxFileBytes) {
        issues.push(`${file.name}：超过单文件大小限制。`)
      } else if (items.some((item) => sameFile(item.descriptor, descriptor))) {
        issues.push(`${file.name}：已在待上传列表中，未重复添加。`)
      } else {
        items.push({
          fileClientId: this.makeId(), descriptor, file, status: 'ready', attempts: 0,
          progress: { loaded: 0, total: null }, receipt: null, error: null, receiptUncertain: false,
        })
      }
    }
    this.update({ files: items, validationIssues: issues })
  }

  /** Only unsubmitted selections may be deleted; accepted receipts are immutable. */
  removeFile(fileClientId: string) {
    if (this.snapshot.hasSubmitted) return
    this.update({ files: this.snapshot.files.filter((item) => item.fileClientId !== fileClientId) })
  }

  attachFile(fileClientId: string, file: File) {
    const item = this.snapshot.files.find((entry) => entry.fileClientId === fileClientId)
    if (!item || item.status === 'accepted' || isUploadBusy(this.snapshot)) return false
    if (!isPdf(file) || !sameFile(item.descriptor, descriptorOf(file))) {
      this.update({ validationIssues: [`${file.name}：与原待上传文件不匹配，请选择原 PDF（名称、大小和修改时间须一致）。`] })
      return false
    }
    this.updateFile(fileClientId, { file })
    this.update({ validationIssues: [] })
    return true
  }

  /** Concurrent confirmations share a promise. Successful files never enter the retry set. */
  submit(fileClientIds?: readonly string[]): Promise<UploadBatchSnapshot> {
    if (this.inFlight) return this.inFlight
    const targets = this.snapshot.files.filter((item) =>
      (item.status === 'ready' || item.status === 'failed') &&
      (!fileClientIds || fileClientIds.includes(item.fileClientId)),
    )
    const needsCompletion = this.snapshot.operationId &&
      (this.snapshot.completion === 'failed' || this.snapshot.completion === 'pending')
    if (!targets.length && !needsCompletion) return Promise.resolve(this.snapshot)
    if (!targets.some((item) => item.file || (this.snapshot.operationId && item.attempts > 0)) && !needsCompletion) {
      this.update({ validationIssues: ['刷新后需要重新选择原 PDF，已接收文件无需重复上传。'] })
      return Promise.resolve(this.snapshot)
    }
    this.inFlight = this.performSubmit(targets.map((item) => item.fileClientId))
      .finally(() => { this.inFlight = null })
    return this.inFlight
  }

  private async performSubmit(targetIds: readonly string[]): Promise<UploadBatchSnapshot> {
    this.update({ hasSubmitted: true, batchError: null, validationIssues: [], completionError: null })
    if (!this.snapshot.operationId) {
      this.update({ phase: 'creating' })
      try {
        const result = await this.options.gateway.createBatch({
          clientBatchId: this.snapshot.clientBatchId,
          files: this.snapshot.files.map(({ fileClientId, descriptor }) => ({ fileClientId, descriptor })),
        })
        if (!result.operationId) throw new Error('服务器未返回有效的批次回执。')
        this.update({ operationId: result.operationId })
      } catch (error) {
        this.update({ phase: 'create_failed', batchError: messageOf(error) })
        return this.snapshot
      }
    }

    this.update({ phase: 'uploading', completion: 'pending' })
    let next = 0
    const worker = async () => {
      while (next < targetIds.length) {
        const id = targetIds[next++]
        await this.transferFile(id)
      }
    }
    await Promise.allSettled(Array.from({ length: Math.min(this.concurrency, targetIds.length) }, worker))
    this.update({ phase: 'finalizing' })
    // Observers (e.g. navigation) must not prevent the idempotent completion request.
    try { this.options.onFilesSettled?.(this.snapshot) } catch { /* UI observer only */ }
    await this.finalizeBatch()
    return this.snapshot
  }

  private acceptReceipt(item: UploadFileView, receipt: UploadReceiptView) {
    if (receipt.operationId !== this.snapshot.operationId || receipt.fileClientId !== item.fileClientId ||
        !receipt.documentId || !receipt.taskId) {
      throw new UploadTransferError('服务器回执与文件不匹配，将先查询回执，不能重复创建试卷。', true)
    }
    if (this.snapshot.files.some((other) => other.fileClientId !== item.fileClientId && other.receipt &&
        (other.receipt.documentId === receipt.documentId || other.receipt.taskId === receipt.taskId))) {
      throw new UploadTransferError('同批次不同文件返回了重复的试卷或任务关联，请先确认后台收件结果；不能将多个 PDF 当作一卷。', true)
    }
    this.updateFile(item.fileClientId, {
      status: 'accepted', file: null, receipt: { ...receipt }, error: null, receiptUncertain: false,
    })
  }

  private async transferFile(fileClientId: string) {
    const item = this.snapshot.files.find((entry) => entry.fileClientId === fileClientId)!
    if (item.status === 'accepted') return
    const operationId = this.snapshot.operationId!
    try {
      // Even a definitive prior error gets a receipt lookup before replaying the same identity.
      if (item.attempts > 0 || item.receiptUncertain) {
        this.updateFile(fileClientId, { status: 'checking', error: null })
        let receipt: UploadReceiptView | null
        try { receipt = await this.options.gateway.findReceipt(operationId, fileClientId) } catch (error) {
          throw new UploadTransferError(`无法确认上传回执，未重复上传：${messageOf(error)}`, true)
        }
        if (receipt) {
          this.acceptReceipt(item, receipt)
          return
        }
      }
      if (!item.file) throw new UploadTransferError('服务器尚未接收此文件，请重新选择原 PDF 后补传。', false)
      const attempt = item.attempts + 1
      this.updateFile(fileClientId, {
        status: 'uploading', attempts: attempt, error: null, receiptUncertain: false,
        progress: { loaded: 0, total: null },
      })
      const receipt = await this.options.gateway.uploadFile({
        operationId, fileClientId, file: item.file,
        onProgress: (progress) => {
          const current = this.snapshot.files.find((entry) => entry.fileClientId === fileClientId)!
          if (current.status !== 'uploading' || current.attempts !== attempt) return
          if (!Number.isFinite(progress.loaded) || progress.loaded < 0) return
          const total = progress.total != null && Number.isFinite(progress.total) && progress.total > 0
            ? progress.total : null
          const loaded = Math.max(current.progress.loaded, total == null ? progress.loaded : Math.min(progress.loaded, total))
          this.updateFile(fileClientId, { progress: { loaded, total } })
        },
      })
      this.acceptReceipt(item, receipt)
    } catch (error) {
      this.updateFile(fileClientId, {
        status: 'failed', error: messageOf(error),
        receiptUncertain: error instanceof UploadTransferError ? error.receiptUncertain : true,
      })
    }
  }

  private async finalizeBatch() {
    try {
      await this.options.gateway.completeBatch({
        operationId: this.snapshot.operationId!,
        files: this.snapshot.files.map(({ fileClientId, receipt, error, receiptUncertain }) =>
          ({ fileClientId, receipt, error, receiptUncertain })),
      })
      this.update({ phase: 'settled', completion: 'completed', completionError: null })
    } catch (error) {
      this.update({ phase: 'settled', completion: 'failed', completionError: messageOf(error) })
    }
  }
}

function messageOf(error: unknown) {
  return error instanceof Error ? error.message : '上传请求失败，请稍后重试。'
}
