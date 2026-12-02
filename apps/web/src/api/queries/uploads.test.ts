import { describe, expect, it, vi } from 'vitest'
import { sendMultipartWithProgress, uploadPaths } from './uploads'
import { UploadTransferError } from '../../components/upload/uploadMachine'

class FixtureXhr {
  upload = { onprogress: null as ((event: ProgressEvent) => void) | null }
  onload: (() => void) | null = null
  onerror: (() => void) | null = null
  ontimeout: (() => void) | null = null
  onabort: (() => void) | null = null
  status = 200
  responseText = '{"fixture_receipt":"received"}'
  withCredentials = false
  timeout = 0
  open = vi.fn()
  send = vi.fn()
  setRequestHeader = vi.fn()
  abort = vi.fn(() => this.onabort?.())
}

function fixture() {
  const xhr = new FixtureXhr()
  const body = new FormData()
  body.append('file', new File(['%PDF-fixture'], 'fixture.pdf', { type: 'application/pdf' }))
  body.append('file_client_id', 'client-fixture')
  const onProgress = vi.fn()
  const decodeReceipt = vi.fn((value: unknown) => value)
  const promise = sendMultipartWithProgress({
    url: '/api/uploads/batches/operation-fixture/files', body,
    headers: { Authorization: 'Basic FIXTURE_ONLY', 'Content-Type': 'application/json' },
    withCredentials: true, onProgress, decodeReceipt,
    createXhr: () => xhr as unknown as XMLHttpRequest,
  })
  return { xhr, body, promise, onProgress, decodeReceipt }
}

describe('XHR transport (fake XMLHttpRequest; no network)', () => {
  it('uses POST multipart, injected authentication headers and real upload byte events', async () => {
    const { xhr, body, promise, onProgress } = fixture()
    expect(xhr.open).toHaveBeenCalledWith('POST', '/api/uploads/batches/operation-fixture/files', true)
    expect(xhr.send).toHaveBeenCalledWith(body)
    expect(xhr.setRequestHeader).toHaveBeenCalledTimes(1)
    expect(xhr.setRequestHeader).toHaveBeenCalledWith('authorization', 'Basic FIXTURE_ONLY')
    expect(xhr.withCredentials).toBe(true)
    xhr.upload.onprogress?.(new ProgressEvent('progress', { loaded: 30, total: 120, lengthComputable: true }))
    expect(onProgress).toHaveBeenCalledWith({ loaded: 30, total: 120 })
    xhr.upload.onprogress?.(new ProgressEvent('progress', { loaded: 120, total: 120, lengthComputable: true }))
    let accepted = false
    void promise.then(() => { accepted = true })
    await Promise.resolve()
    expect(accepted).toBe(false)
    xhr.onload?.()
    expect(await promise).toEqual({ fixture_receipt: 'received' })
    expect(xhr.upload.onprogress).toBeNull()
  })

  it('does not manufacture a total or percentage for an uncomputable byte event', async () => {
    const { xhr, promise, onProgress } = fixture()
    xhr.upload.onprogress?.(new ProgressEvent('progress', { loaded: 90, total: 0, lengthComputable: false }))
    expect(onProgress).toHaveBeenCalledWith({ loaded: 90, total: null })
    xhr.onload?.()
    await promise
  })

  it.each(['onerror', 'ontimeout', 'onabort'] as const)('marks %s as uncertain so a retry must check receipts', async (event) => {
    const { xhr, promise } = fixture()
    xhr[event]?.()
    await expect(promise).rejects.toMatchObject({ receiptUncertain: true })
  })

  it('retains a server validation failure as a definitive file failure', async () => {
    const { xhr, promise } = fixture()
    xhr.status = 413
    xhr.responseText = '{"detail":"fixture too large"}'
    xhr.onload?.()
    await expect(promise).rejects.toMatchObject({ message: 'fixture too large', receiptUncertain: false, status: 413 })
  })

  it('treats an invalid successful receipt as uncertain, not success', async () => {
    const xhr = new FixtureXhr()
    const promise = sendMultipartWithProgress({
      url: '/fixture', body: new FormData(), headers: {}, onProgress: vi.fn(),
      decodeReceipt: () => { throw new Error('fixture invalid DTO') },
      createXhr: () => xhr as unknown as XMLHttpRequest,
    })
    xhr.onload?.()
    await expect(promise).rejects.toBeInstanceOf(UploadTransferError)
  })

  it('aborts a requested in-flight upload and removes listeners', async () => {
    const xhr = new FixtureXhr()
    const controller = new AbortController()
    const promise = sendMultipartWithProgress({
      url: '/fixture', body: new FormData(), headers: {}, signal: controller.signal,
      onProgress: vi.fn(), decodeReceipt: (body) => body,
      createXhr: () => xhr as unknown as XMLHttpRequest,
    })
    controller.abort()
    await expect(promise).rejects.toMatchObject({ receiptUncertain: true })
    expect(xhr.abort).toHaveBeenCalledTimes(1)
    expect(xhr.onload).toBeNull()
  })

  it('encodes operation path segments and never adds a second /api prefix', () => {
    expect(uploadPaths.file('op/a b')).toBe('/uploads/batches/op%2Fa%20b/files')
    expect(uploadPaths.complete('op')).toBe('/uploads/batches/op/complete')
  })
})
