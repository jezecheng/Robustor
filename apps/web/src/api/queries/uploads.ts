import { apiFetch, apiUrl, ApiError } from '../client'
import { getAuthHeaders } from '../authHeaders'
import type { components } from '../types'
import { UploadTransferError } from '../../components/upload/uploadMachine'
import type { UploadByteProgress, UploadGateway, UploadReceiptView } from '../../components/upload/uploadMachine'

type ApiUploadItem = components['schemas']['UploadItemOut']

/** Transport only: authentication and DTO decoding are supplied by the shared client/API adapter. */
export type XhrUploadRequest<T> = {
  url: string
  body: FormData
  headers: HeadersInit
  withCredentials?: boolean
  signal?: AbortSignal
  timeoutMs?: number
  onProgress: (progress: UploadByteProgress) => void
  decodeReceipt: (body: unknown) => T
  createXhr?: () => XMLHttpRequest
}

/** A 100% byte event is not a success. Only a valid successful HTTP receipt resolves. */
export function sendMultipartWithProgress<T>(request: XhrUploadRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = (request.createXhr ?? (() => new XMLHttpRequest()))()
    let settled = false
    const cleanup = () => {
      request.signal?.removeEventListener('abort', onAbort)
      xhr.onload = xhr.onerror = xhr.ontimeout = xhr.onabort = null
      xhr.upload.onprogress = null
    }
    const finish = (result: { value: T } | { error: UploadTransferError }) => {
      if (settled) return
      settled = true
      cleanup()
      if ('error' in result) reject(result.error)
      else resolve(result.value)
    }
    const onAbort = () => {
      xhr.abort()
      finish({ error: new UploadTransferError('上传已中断，后台是否收到文件尚未确认。', true) })
    }

    if (request.signal?.aborted) {
      finish({ error: new UploadTransferError('上传尚未开始。', false) })
      return
    }
    try {
      xhr.open('POST', request.url, true)
      xhr.withCredentials = request.withCredentials ?? false
      xhr.timeout = request.timeoutMs ?? 0
      // Never send a JSON/multipart Content-Type: the browser must add the multipart boundary.
      new Headers(request.headers).forEach((value, name) => {
        if (name.toLowerCase() !== 'content-type') xhr.setRequestHeader(name, value)
      })
      xhr.upload.onprogress = (event) => {
        if (!settled) request.onProgress({
          loaded: event.loaded, total: event.lengthComputable && event.total > 0 ? event.total : null,
        })
      }
      xhr.onload = () => {
        let body: unknown
        try { body = xhr.responseText ? JSON.parse(xhr.responseText) : null } catch {
          finish({ error: new UploadTransferError('服务器回执无法解析，将先确认是否已接收。', true, xhr.status) })
          return
        }
        if (xhr.status < 200 || xhr.status >= 300) {
          const errorBody = objectOf(body)
          const nested = objectOf(errorBody?.detail)
          const detail = typeof errorBody?.detail === 'string' ? errorBody.detail
            : typeof nested?.detail === 'string' ? nested.detail : `上传失败（HTTP ${xhr.status}）。`
          const code = errorBody?.code ?? nested?.code
          finish({ error: new UploadTransferError(detail, xhr.status === 0 || xhr.status === 409 || xhr.status >= 500, xhr.status,
            { code: safeCode(code) }) })
          return
        }
        try { finish({ value: request.decodeReceipt(body) }) } catch (error) {
          finish({ error: error instanceof UploadTransferError ? error
            : new UploadTransferError('服务器未返回有效的文件回执，将先确认是否已接收。', true, xhr.status, { code: 'INVALID_RESPONSE' }) })
        }
      }
      xhr.onerror = () => finish({ error: new UploadTransferError('网络连接中断，后台是否收到文件尚未确认。', true) })
      xhr.ontimeout = () => finish({ error: new UploadTransferError('上传请求超时，将先查询回执再重试。', true) })
      xhr.onabort = () => finish({ error: new UploadTransferError('上传已中断，后台是否收到文件尚未确认。', true) })
      request.signal?.addEventListener('abort', onAbort, { once: true })
      xhr.send(request.body)
    } catch (error) {
      finish({ error: new UploadTransferError(error instanceof Error ? error.message : '无法开始上传。', true) })
    }
  })
}

export const uploadPaths = {
  createBatch: '/uploads/batches',
  file: (operationId: string) => `/uploads/batches/${encodeURIComponent(operationId)}/files`,
  complete: (operationId: string) => `/uploads/batches/${encodeURIComponent(operationId)}/complete`,
} as const

function objectOf(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null
}

function nonempty(value: unknown): value is string { return typeof value === 'string' && Boolean(value.trim()) }
function safeCode(value: unknown): string | undefined {
  return typeof value === 'string' && /^[a-z\d_.-]{1,100}$/i.test(value) ? value : undefined
}

/** Validate the receipt facts used by the UI; the DTO itself remains the generated M0 type. */
export function uploadReceiptView(item: ApiUploadItem, operationId: string, fileClientId: string): UploadReceiptView {
  if (item.operation_id !== operationId || item.file_client_id !== fileClientId) {
    throw new UploadTransferError('文件回执与批次或文件身份不一致，未重复创建试卷。', true, 200, { code: 'RECEIPT_MISMATCH' })
  }
  if (item.status === 'failed') {
    throw new UploadTransferError(typeof item.error?.detail === 'string' ? item.error.detail : '服务器未接收此文件。',
      false, 200, { code: safeCode(item.error?.code) })
  }
  if (item.status !== 'received' || !nonempty(item.document_id) || !nonempty(item.job_id) || !nonempty(item.source_name)) {
    throw new UploadTransferError('服务器回执缺少有效的试卷或任务关联，将先查询回执。', true, 200, { code: 'INVALID_RECEIPT' })
  }
  return { operationId, fileClientId, documentId: item.document_id, taskId: item.job_id, sourceName: item.source_name }
}

function decodeUploadItem(body: unknown): ApiUploadItem {
  const item = objectOf(body)
  if (!item || !nonempty(item.operation_id) || !nonempty(item.file_client_id) ||
      !nonempty(item.source_name) || (item.status !== 'received' && item.status !== 'failed')) {
    throw new UploadTransferError('服务器未返回有效的文件回执。', true, 200, { code: 'INVALID_RESPONSE' })
  }
  return body as ApiUploadItem
}

export type UploadGatewayOptions = { createXhr?: () => XMLHttpRequest }

/** Real API adapter; tests replace HTTP/XHR, never the generated DTO contract. */
export function createUploadGateway(options: UploadGatewayOptions = {}): UploadGateway {
  return {
    async createBatch(input) {
      const body: components['schemas']['UploadBatchCreateIn'] = {
        client_idempotency_key: input.clientBatchId,
        display_name: input.files.length === 1 ? input.files[0].descriptor.name : `上传 ${input.files.length} 份试卷`,
        files: input.files.map(({ fileClientId, descriptor }) => ({
          file_client_id: fileClientId, source_name: descriptor.name, size_bytes: descriptor.size,
        })),
      }
      const response = await apiFetch<components['schemas']['UploadBatchOut']>(uploadPaths.createBatch,
        { method: 'POST', body: JSON.stringify(body) })
      if (!nonempty(response?.operation_id)) throw new ApiError('服务器未返回有效的上传批次回执。', 200, { code: 'INVALID_RESPONSE' })
      return { operationId: response.operation_id }
    },
    async findReceipt(operationId, fileClientId) {
      const operation = await apiFetch<components['schemas']['OperationOut']>(`/operations/${encodeURIComponent(operationId)}`)
      // Missing/malformed upload_items is NOT evidence that the server did not receive a file.
      if (operation?.id !== operationId || !Array.isArray(operation.upload_items)) {
        throw new ApiError('服务器上传回执列表尚不可用，不能确认是否已接收。', 200, { code: 'INVALID_RESPONSE' })
      }
      const items = operation.upload_items.map(decodeUploadItem)
      if (items.some((item) => item.operation_id !== operationId)) {
        throw new ApiError('服务器上传回执列表范围不一致，不能确认是否已接收。', 200, { code: 'INVALID_RECEIPT' })
      }
      const matches = items.filter((item) => item.file_client_id === fileClientId)
      if (matches.length > 1) throw new ApiError('服务器返回重复文件回执，请先确认收件结果。', 200, { code: 'DUPLICATE_RECEIPT' })
      if (!matches.length) return null
      const item = matches[0]
      if (item.operation_id !== operationId || (item.status !== 'received' && item.status !== 'failed')) {
        throw new ApiError('服务器文件回执不一致，不能确认是否已接收。', 200, { code: 'INVALID_RECEIPT' })
      }
      return item.status === 'received' ? uploadReceiptView(item, operationId, fileClientId) : null
    },
    async uploadFile({ operationId, fileClientId, file, onProgress }) {
      const metadata: components['schemas']['UploadFileIn'] = {
        file_client_id: fileClientId, source_name: file.name, size_bytes: file.size,
      }
      const body = new FormData()
      body.append('file', file)
      body.append('file_client_id', metadata.file_client_id)
      body.append('source_name', metadata.source_name)
      body.append('size_bytes', String(metadata.size_bytes))
      try {
        return await sendMultipartWithProgress({
          url: apiUrl(uploadPaths.file(operationId)), body, headers: getAuthHeaders(), onProgress,
          createXhr: options.createXhr,
          decodeReceipt: (value) => uploadReceiptView(decodeUploadItem(value), operationId, fileClientId),
        })
      } catch (error) {
        if (error instanceof ApiError && typeof window !== 'undefined') {
          window.dispatchEvent(new CustomEvent('api-error', { detail: error }))
        }
        throw error
      }
    },
    async completeBatch(input) {
      const body: components['schemas']['UploadBatchCompleteIn'] = {
        // An ambiguous lost response must not overwrite a server-authoritative received item.
        failed_file_client_ids: input.files.filter((item) => !item.receipt && !item.receiptUncertain).map((item) => item.fileClientId),
      }
      const result = await apiFetch<components['schemas']['UploadBatchOut']>(uploadPaths.complete(input.operationId),
        { method: 'POST', body: JSON.stringify(body) })
      if (result?.operation_id !== input.operationId || result.submission_complete !== true) {
        throw new ApiError('批次提交收尾尚未得到服务器确认；已接收文件无需重传。', 200, { code: 'SUBMISSION_NOT_CONFIRMED' })
      }
    },
  }
}

export const defaultUploadGateway = createUploadGateway()
