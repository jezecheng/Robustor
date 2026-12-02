import { afterEach, describe, expect, it, vi } from 'vitest'
import { UploadMachine, UploadTransferError, canSubmitUpload, uploadRecord } from './uploadMachine'
import type { UploadGateway, UploadReceiptView } from './uploadMachine'

afterEach(() => vi.unstubAllGlobals())

function pdf(name: string, contents = '%PDF-fixture') {
  return new File([contents], name, { type: 'application/pdf', lastModified: 100 })
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

function fixture() {
  let nextId = 0
  const receipt = (fileClientId: string): UploadReceiptView => ({
    operationId: 'operation-fixture', fileClientId,
    documentId: `document-${fileClientId}`, taskId: `task-${fileClientId}`, sourceName: 'fixture.pdf',
  })
  const gateway: UploadGateway = {
    createBatch: vi.fn(async () => ({ operationId: 'operation-fixture' })),
    findReceipt: vi.fn(async () => null),
    uploadFile: vi.fn(async ({ fileClientId }) => receipt(fileClientId)),
    completeBatch: vi.fn(async () => undefined),
  }
  const onFilesSettled = vi.fn()
  const machine = new UploadMachine({
    gateway, makeId: () => `client-${++nextId}`, now: () => 1000, onFilesSettled,
  })
  return { gateway, machine, receipt, onFilesSettled }
}

describe('UploadMachine (explicit client fixtures, no API/AI calls)', () => {
  it('uses distinct default UUIDs without crypto.randomUUID and retains them on create retry', async () => {
    const crypto = globalThis.crypto
    vi.stubGlobal('crypto', { getRandomValues: crypto.getRandomValues.bind(crypto) })
    const { gateway } = fixture()
    const machine = new UploadMachine({ gateway })
    machine.addFiles([pdf('math.pdf'), pdf('physics.pdf')])
    const batchId = machine.getSnapshot().clientBatchId
    const fileIds = machine.getSnapshot().files.map((file) => file.fileClientId)
    const ids = [batchId, ...fileIds]
    expect(new Set(ids).size).toBe(3)
    ids.forEach((id) => expect(id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/))
    vi.mocked(gateway.createBatch).mockRejectedValueOnce(new Error('fixture lost create response'))
    await machine.submit()
    expect(machine.getSnapshot().phase).toBe('create_failed')
    await machine.submit()
    expect(gateway.createBatch).toHaveBeenCalledTimes(2)
    expect(vi.mocked(gateway.createBatch).mock.calls[0][0]).toEqual(vi.mocked(gateway.createBatch).mock.calls[1][0])
    expect(machine.getSnapshot().clientBatchId).toBe(batchId)
    expect(machine.getSnapshot().files.map((file) => file.fileClientId)).toEqual(fileIds)
    expect(machine.getSnapshot().files.every((file) => file.status === 'accepted')).toBe(true)
  })

  it('selects multiple PDFs, rejects invalid/empty/duplicate entries, and deletes only pending selections', () => {
    const { machine } = fixture()
    const first = pdf('math.pdf')
    machine.addFiles([first, pdf('physics.PDF'), first, new File(['x'], 'image.png', { type: 'image/png' }), pdf('empty.pdf', '')])
    expect(machine.getSnapshot().files).toHaveLength(2)
    expect(machine.getSnapshot().validationIssues).toHaveLength(3)
    const second = machine.getSnapshot().files[1].fileClientId
    machine.removeFile(machine.getSnapshot().files[0].fileClientId)
    expect(machine.getSnapshot().files.map((file) => file.fileClientId)).toEqual([second])
  })

  it('enforces the configured size limit without inventing a server default', () => {
    const { gateway } = fixture()
    const machine = new UploadMachine({ gateway, maxFileBytes: 3 })
    machine.addFiles([pdf('large.pdf')])
    expect(machine.getSnapshot().files).toHaveLength(0)
    expect(machine.getSnapshot().validationIssues[0]).toContain('超过单文件大小限制')
  })

  it('one confirmation sends every selected file with a distinct stable identity and keeps all receipts', async () => {
    const { machine, gateway } = fixture()
    machine.addFiles([pdf('math.pdf'), pdf('physics.pdf'), pdf('english.pdf')])
    const ids = machine.getSnapshot().files.map((file) => file.fileClientId)
    await machine.submit()
    expect(gateway.createBatch).toHaveBeenCalledTimes(1)
    expect(gateway.uploadFile).toHaveBeenCalledTimes(3)
    expect(machine.getSnapshot().files.map((file) => file.fileClientId)).toEqual(ids)
    expect(machine.getSnapshot().files.map((file) => file.receipt?.documentId)).toEqual(ids.map((id) => `document-${id}`))
    expect(machine.getSnapshot().files.every((file) => file.status === 'accepted')).toBe(true)
    machine.removeFile(ids[0])
    machine.addFiles([pdf('later.pdf')])
    await machine.submit([ids[0]])
    expect(machine.getSnapshot().files).toHaveLength(3)
    expect(gateway.uploadFile).toHaveBeenCalledTimes(3)
    expect(gateway.completeBatch).toHaveBeenCalledTimes(1)
  })

  it('shares the in-flight promise for double confirmation and never treats all transmitted bytes as acceptance', async () => {
    const { machine, gateway, receipt } = fixture()
    const sending = deferred<UploadReceiptView>()
    vi.mocked(gateway.uploadFile).mockImplementation(({ onProgress }) => {
      onProgress({ loaded: 100, total: 100 })
      return sending.promise
    })
    machine.addFiles([pdf('math.pdf')])
    const first = machine.submit()
    const second = machine.submit()
    expect(first).toBe(second)
    await Promise.resolve()
    const item = machine.getSnapshot().files[0]
    expect(item.status).toBe('uploading')
    expect(item.progress).toEqual({ loaded: 100, total: 100 })
    expect(item.receipt).toBeNull()
    sending.resolve(receipt(item.fileClientId))
    await first
    expect(gateway.uploadFile).toHaveBeenCalledTimes(1)
    expect(machine.getSnapshot().files[0].status).toBe('accepted')
  })

  it('retains failures, checks receipts first, and retries only failed files with the same file_client_id', async () => {
    const { machine, gateway, receipt } = fixture()
    machine.addFiles([pdf('math.pdf'), pdf('physics.pdf'), pdf('english.pdf')])
    const failedId = machine.getSnapshot().files[1].fileClientId
    vi.mocked(gateway.uploadFile).mockImplementation(async ({ fileClientId }) => {
      if (fileClientId === failedId) throw new UploadTransferError('fixture 413', false, 413)
      return receipt(fileClientId)
    })
    await machine.submit()
    const successReceipts = machine.getSnapshot().files.filter((file) => file.status === 'accepted').map((file) => file.receipt)
    expect(machine.getSnapshot().files[1].status).toBe('failed')
    expect(machine.getSnapshot().files[1].file).not.toBeNull()
    expect(canSubmitUpload(machine.getSnapshot())).toBe(true)
    vi.mocked(gateway.uploadFile).mockImplementation(async ({ fileClientId }) => receipt(fileClientId))
    await machine.submit()
    expect(gateway.findReceipt).toHaveBeenCalledWith('operation-fixture', failedId)
    expect(gateway.uploadFile).toHaveBeenCalledTimes(4)
    expect(vi.mocked(gateway.uploadFile).mock.calls[3][0].fileClientId).toBe(failedId)
    expect(machine.getSnapshot().files.filter((file) => file.fileClientId !== failedId).map((file) => file.receipt)).toEqual(successReceipts)
  })

  it('recovers an already received file after a lost response without a second multipart request', async () => {
    const { machine, gateway, receipt } = fixture()
    machine.addFiles([pdf('math.pdf')])
    vi.mocked(gateway.uploadFile).mockRejectedValueOnce(new UploadTransferError('response lost', true))
    await machine.submit()
    const id = machine.getSnapshot().files[0].fileClientId
    vi.mocked(gateway.findReceipt).mockResolvedValueOnce(receipt(id))
    await machine.submit()
    expect(gateway.uploadFile).toHaveBeenCalledTimes(1)
    expect(machine.getSnapshot().files[0].status).toBe('accepted')
  })

  it('does not replay a file when receipt lookup is unavailable', async () => {
    const { machine, gateway } = fixture()
    machine.addFiles([pdf('math.pdf')])
    vi.mocked(gateway.uploadFile).mockRejectedValue(new UploadTransferError('network fixture', true))
    await machine.submit()
    vi.mocked(gateway.findReceipt).mockRejectedValueOnce(new Error('lookup fixture unavailable'))
    await machine.submit()
    expect(gateway.uploadFile).toHaveBeenCalledTimes(1)
    expect(machine.getSnapshot().files[0].receiptUncertain).toBe(true)
    expect(machine.getSnapshot().files[0].error).toContain('未重复上传')
  })

  it('signals settled HTTP uploads immediately, without waiting for completion or background processing', async () => {
    const { machine, gateway, onFilesSettled } = fixture()
    const completing = deferred<void>()
    vi.mocked(gateway.completeBatch).mockReturnValue(completing.promise)
    machine.addFiles([pdf('math.pdf')])
    const submitted = machine.submit()
    await vi.waitFor(() => expect(onFilesSettled).toHaveBeenCalledTimes(1))
    expect(machine.getSnapshot().phase).toBe('finalizing')
    expect(onFilesSettled.mock.calls[0][0].operationId).toBe('operation-fixture')
    completing.resolve(undefined)
    await submitted
  })

  it('waits for every file request to settle even if an earlier file fails', async () => {
    const { machine, gateway, receipt, onFilesSettled } = fixture()
    const last = deferred<UploadReceiptView>()
    machine.addFiles([pdf('bad.pdf'), pdf('slow.pdf')])
    const slowId = machine.getSnapshot().files[1].fileClientId
    vi.mocked(gateway.uploadFile).mockImplementation(async ({ fileClientId }) => {
      if (fileClientId === slowId) return last.promise
      throw new UploadTransferError('fixture rejected', false)
    })
    const submitted = machine.submit()
    await vi.waitFor(() => expect(gateway.uploadFile).toHaveBeenCalledTimes(2))
    expect(onFilesSettled).not.toHaveBeenCalled()
    expect(gateway.completeBatch).not.toHaveBeenCalled()
    last.resolve(receipt(slowId))
    await submitted
    expect(onFilesSettled).toHaveBeenCalledTimes(1)
    expect(machine.getSnapshot().files.map((file) => file.status)).toEqual(['failed', 'accepted'])
  })

  it('retries batch completion without uploading successful files again', async () => {
    const { machine, gateway } = fixture()
    vi.mocked(gateway.completeBatch).mockRejectedValueOnce(new Error('fixture completion failed'))
    machine.addFiles([pdf('math.pdf')])
    await machine.submit()
    expect(machine.getSnapshot().completion).toBe('failed')
    await machine.submit()
    expect(machine.getSnapshot().completion).toBe('completed')
    expect(gateway.uploadFile).toHaveBeenCalledTimes(1)
    expect(gateway.completeBatch).toHaveBeenCalledTimes(2)
  })

  it('keeps the batch idempotency key and immutable manifest after an ambiguous create failure', async () => {
    const { machine, gateway } = fixture()
    vi.mocked(gateway.createBatch).mockRejectedValueOnce(new Error('fixture lost create response'))
    machine.addFiles([pdf('math.pdf')])
    await machine.submit()
    expect(machine.getSnapshot().phase).toBe('create_failed')
    machine.removeFile(machine.getSnapshot().files[0].fileClientId)
    machine.addFiles([pdf('other.pdf')])
    await machine.submit()
    expect(machine.getSnapshot().files).toHaveLength(1)
    expect(vi.mocked(gateway.createBatch).mock.calls[0][0]).toEqual(vi.mocked(gateway.createBatch).mock.calls[1][0])
  })

  it('restores receipts/identities, requires the original PDF for failed bytes, and excludes accepted files', async () => {
    const { machine, gateway, receipt } = fixture()
    const original = pdf('bad.pdf')
    machine.addFiles([pdf('good.pdf'), original])
    const badId = machine.getSnapshot().files[1].fileClientId
    vi.mocked(gateway.uploadFile).mockImplementation(async ({ fileClientId }) => {
      if (fileClientId === badId) throw new UploadTransferError('fixture failed', false)
      return receipt(fileClientId)
    })
    await machine.submit()
    const record = uploadRecord(machine.getSnapshot())
    expect(JSON.stringify(record)).not.toContain('"file":')
    const restored = new UploadMachine({ gateway, record })
    expect(restored.getSnapshot().files[0].receipt).toEqual(machine.getSnapshot().files[0].receipt)
    expect(restored.getSnapshot().files[1].fileClientId).toBe(badId)
    await restored.submit()
    expect(gateway.uploadFile).toHaveBeenCalledTimes(2)
    expect(restored.getSnapshot().files[1].error).toContain('重新选择原 PDF')
    expect(restored.attachFile(badId, pdf('different.pdf'))).toBe(false)
    expect(restored.attachFile(badId, original)).toBe(true)
    vi.mocked(gateway.uploadFile).mockImplementation(async ({ fileClientId }) => receipt(fileClientId))
    await restored.submit()
    expect(gateway.uploadFile).toHaveBeenCalledTimes(3)
  })

  it('restores an interrupted request as uncertain and recovers a receipt before requesting any bytes', async () => {
    const { machine, gateway, receipt } = fixture()
    const sending = deferred<UploadReceiptView>()
    vi.mocked(gateway.uploadFile).mockReturnValue(sending.promise)
    machine.addFiles([pdf('math.pdf')])
    const pending = machine.submit()
    await vi.waitFor(() => expect(machine.getSnapshot().files[0].status).toBe('uploading'))
    const restored = new UploadMachine({ gateway, record: uploadRecord(machine.getSnapshot()) })
    const id = restored.getSnapshot().files[0].fileClientId
    expect(restored.getSnapshot().files[0].receiptUncertain).toBe(true)
    vi.mocked(gateway.findReceipt).mockResolvedValueOnce(receipt(id))
    await restored.submit()
    expect(gateway.uploadFile).toHaveBeenCalledTimes(1)
    sending.resolve(receipt(id))
    await pending
  })

  it('reattaches the original PDF with a changed browser MIME hint without replacing its stable file ID', () => {
    const { machine, gateway } = fixture()
    const original = new File(['%PDF-fixture'], 'math.pdf', { type: '', lastModified: 100 })
    machine.addFiles([original])
    const restored = new UploadMachine({ gateway, record: uploadRecord(machine.getSnapshot()) })
    const id = restored.getSnapshot().files[0].fileClientId
    expect(restored.attachFile(id, new File(['%PDF-fixture'], 'math.pdf', { type: 'application/pdf', lastModified: 100 }))).toBe(true)
    expect(restored.getSnapshot().files[0].fileClientId).toBe(id)
  })

  it('rejects mismatched receipts rather than accepting another file/document correlation', async () => {
    const { machine, gateway, receipt } = fixture()
    machine.addFiles([pdf('math.pdf')])
    vi.mocked(gateway.uploadFile).mockResolvedValueOnce(receipt('wrong-client-id'))
    await machine.submit()
    expect(machine.getSnapshot().files[0].receipt).toBeNull()
    expect(machine.getSnapshot().files[0].status).toBe('failed')
    expect(machine.getSnapshot().files[0].receiptUncertain).toBe(true)
  })

  it('flags a server response that merges different file identities into the same document instead of claiming independent volumes', async () => {
    const { machine, gateway, receipt } = fixture()
    machine.addFiles([pdf('math.pdf'), pdf('physics.pdf')])
    vi.mocked(gateway.uploadFile).mockImplementation(async ({ fileClientId }) => ({ ...receipt(fileClientId), documentId: 'wrong-shared-document' }))
    await machine.submit()
    expect(machine.getSnapshot().files.filter((file) => file.status === 'accepted')).toHaveLength(1)
    expect(machine.getSnapshot().files.find((file) => file.status === 'failed')?.error).toContain('不能将多个 PDF 当作一卷')
  })

  it('ignores nonfinite, decreasing and late byte events without changing an accepted receipt', async () => {
    const { machine, gateway, receipt } = fixture()
    let emit!: Parameters<UploadGateway['uploadFile']>[0]['onProgress']
    vi.mocked(gateway.uploadFile).mockImplementation(async ({ fileClientId, onProgress }) => {
      emit = onProgress
      onProgress({ loaded: 40, total: 100 })
      onProgress({ loaded: 20, total: 100 })
      onProgress({ loaded: NaN, total: 100 })
      return receipt(fileClientId)
    })
    machine.addFiles([pdf('math.pdf')])
    await machine.submit()
    expect(machine.getSnapshot().files[0].progress.loaded).toBe(40)
    emit({ loaded: 99, total: 100 })
    expect(machine.getSnapshot().files[0].progress.loaded).toBe(40)
  })
})
