import { afterEach, describe, expect, it, vi } from 'vitest'
import { clearCredentials, setCredentials } from './auth'
import { createUploadGateway } from './uploads'
import { UploadMachine, UploadTransferError } from '../../components/upload/uploadMachine'
import { getDefaultUploadQueue } from '../../components/upload/defaultUploadQueue'
import { apiBatchFixture, apiOperationFixture, apiUploadItemFixture } from '../../components/tasks/apiFixtures.test-support'

afterEach(() => { clearCredentials(); vi.unstubAllGlobals(); sessionStorage.clear() })
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
const pdf = () => new File(['%PDF-fixture'], 'http-fixture.pdf', { type: 'application/pdf', lastModified: 100 })

class FixtureXhr {
  upload = { onprogress: null as ((event: ProgressEvent) => void) | null }
  onload: (() => void) | null = null
  onerror: (() => void) | null = null
  ontimeout: (() => void) | null = null
  onabort: (() => void) | null = null
  withCredentials = false
  timeout = 0
  status = 200
  responseText = JSON.stringify(apiUploadItemFixture())
  open = vi.fn()
  send = vi.fn()
  setRequestHeader = vi.fn()
  abort = vi.fn()
}

describe('M0 typed upload adapter (mock HTTP/fake XHR, no API/AI)', () => {
  it('posts the typed stable batch manifest with shared authentication', async () => {
    setCredentials('FIXTURE_USER', 'FIXTURE_PASSWORD')
    const fetch = vi.fn(async (_path: RequestInfo | URL, _init?: RequestInit) => json(apiBatchFixture({ items: [], accepted_count: 0 })))
    vi.stubGlobal('fetch', fetch)
    const descriptor = { name: 'http-fixture.pdf', size: 12, type: 'application/pdf', lastModified: 100 }
    expect(await createUploadGateway().createBatch({ clientBatchId: 'FIXTURE-BATCH-KEY', files: [{ fileClientId: 'api-file-fixture', descriptor }] }))
      .toEqual({ operationId: 'api-operation-fixture' })
    expect(fetch.mock.calls[0][0]).toBe('/api/uploads/batches')
    expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({ client_idempotency_key: 'FIXTURE-BATCH-KEY',
      display_name: 'http-fixture.pdf', files: [{ file_client_id: 'api-file-fixture', source_name: descriptor.name, size_bytes: descriptor.size }] })
    expect(new Headers(fetch.mock.calls[0][1]?.headers).get('Authorization')).toBe(`Basic ${btoa('FIXTURE_USER:FIXTURE_PASSWORD')}`)
  })

  it('uses authenticated XHR multipart and accepts only a correlated received DTO, not the byte event', async () => {
    setCredentials('FIXTURE_USER', 'FIXTURE_PASSWORD')
    const xhr = new FixtureXhr()
    const onProgress = vi.fn()
    const file = pdf()
    const promise = createUploadGateway({ createXhr: () => xhr as unknown as XMLHttpRequest }).uploadFile({
      operationId: 'api-operation-fixture', fileClientId: 'api-file-fixture', file, onProgress,
    })
    expect(xhr.open).toHaveBeenCalledWith('POST', '/api/uploads/batches/api-operation-fixture/files', true)
    expect(xhr.setRequestHeader).toHaveBeenCalledWith('authorization', `Basic ${btoa('FIXTURE_USER:FIXTURE_PASSWORD')}`)
    expect(xhr.setRequestHeader).not.toHaveBeenCalledWith('content-type', expect.anything())
    const body = xhr.send.mock.calls[0][0] as unknown as FormData
    expect(body.get('file_client_id')).toBe('api-file-fixture'); expect(body.get('file')).toBe(file)
    xhr.upload.onprogress?.(new ProgressEvent('progress', { loaded: 150, total: 150, lengthComputable: true }))
    expect(onProgress).toHaveBeenCalledWith({ loaded: 150, total: 150 })
    let resolved = false
    void promise.then(() => { resolved = true })
    await Promise.resolve(); expect(resolved).toBe(false)
    xhr.onload?.()
    expect(await promise).toMatchObject({ documentId: 'api-document-fixture', taskId: 'api-task-fixture', fileClientId: 'api-file-fixture' })
  })

  it('gets a previously received file from typed OperationOut without any multipart replay', async () => {
    const fetch = vi.fn(async (_path: RequestInfo | URL) => json(apiOperationFixture()))
    vi.stubGlobal('fetch', fetch)
    const xhr = vi.fn()
    const receipt = await createUploadGateway({ createXhr: xhr }).findReceipt('api-operation-fixture', 'api-file-fixture')
    expect(receipt?.documentId).toBe('api-document-fixture')
    expect(fetch.mock.calls[0][0]).toBe('/api/operations/api-operation-fixture')
    expect(xhr).not.toHaveBeenCalled()
  })

  it('does not treat a missing or malformed upload_items list as proof of non-receipt', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(apiOperationFixture({ upload_items: undefined }))))
    await expect(createUploadGateway().findReceipt('api-operation-fixture', 'api-file-fixture')).rejects.toThrow('尚不可用')
  })

  it('does not silently treat a malformed entry in a receipt list as absence of the target file', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json({ ...apiOperationFixture(), upload_items: [null] })))
    await expect(createUploadGateway().findReceipt('api-operation-fixture', 'api-file-fixture')).rejects.toMatchObject({ receiptUncertain: true })
  })

  it('only returns null when a complete receipt list explicitly contains no received item', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(apiOperationFixture({ upload_items: [] }))))
    await expect(createUploadGateway().findReceipt('api-operation-fixture', 'api-file-fixture')).resolves.toBeNull()
  })

  it('keeps incomplete/mismatched successful DTOs uncertain instead of accepting fake document/job IDs', async () => {
    const xhr = new FixtureXhr()
    xhr.responseText = JSON.stringify(apiUploadItemFixture({ document_id: null }))
    const promise = createUploadGateway({ createXhr: () => xhr as unknown as XMLHttpRequest }).uploadFile({
      operationId: 'api-operation-fixture', fileClientId: 'api-file-fixture', file: pdf(), onProgress: vi.fn(),
    })
    xhr.onload?.()
    await expect(promise).rejects.toMatchObject({ receiptUncertain: true, code: 'INVALID_RECEIPT' })
  })

  it('posts only definitive failed IDs and confirms submission_complete, without waiting for running AI tasks', async () => {
    const fetch = vi.fn(async (_path: RequestInfo | URL, _init?: RequestInit) => json(apiBatchFixture({ status: 'running', submission_complete: true })))
    vi.stubGlobal('fetch', fetch)
    await createUploadGateway().completeBatch({ operationId: 'api-operation-fixture', files: [
      { fileClientId: 'definite-failure', receipt: null, error: 'fixture 413', receiptUncertain: false },
      { fileClientId: 'unknown-response', receipt: null, error: 'fixture network', receiptUncertain: true },
    ] })
    expect(fetch.mock.calls[0][0]).toBe('/api/uploads/batches/api-operation-fixture/complete')
    expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({ failed_file_client_ids: ['definite-failure'] })
  })

  it('does not prematurely mark the batch submitted when the server has not confirmed submission', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(apiBatchFixture({ submission_complete: false }))))
    await expect(createUploadGateway().completeBatch({ operationId: 'api-operation-fixture', files: [] })).rejects.toThrow('尚未得到服务器确认')
  })

  it('recovers a lost multipart response with the same stable file ID and no duplicate upload or File retention after acceptance', async () => {
    const xhr = new FixtureXhr()
    const createXhr = vi.fn(() => xhr as unknown as XMLHttpRequest)
    const fetch = vi.fn(async (path: RequestInfo | URL) => json(String(path).startsWith('/api/operations/') ? apiOperationFixture()
      : String(path).endsWith('/complete') ? apiBatchFixture({ submission_complete: true }) : apiBatchFixture({ items: [], accepted_count: 0 })))
    vi.stubGlobal('fetch', fetch)
    let id = 0
    const machine = new UploadMachine({ gateway: createUploadGateway({ createXhr }), makeId: () => ++id === 1 ? 'batch-fixture' : 'api-file-fixture' })
    machine.addFiles([pdf()])
    const sending = machine.submit()
    await vi.waitFor(() => expect(xhr.send).toHaveBeenCalledTimes(1))
    xhr.onerror?.()
    await sending
    expect(machine.getSnapshot().files[0].receiptUncertain).toBe(true)
    await machine.submit()
    expect(createXhr).toHaveBeenCalledTimes(1)
    expect(machine.getSnapshot().files[0]).toMatchObject({ status: 'accepted', fileClientId: 'api-file-fixture', file: null })
    expect(machine.getSnapshot().files[0].receipt?.documentId).toBe('api-document-fixture')
  })

  it('redacts structured XHR errors through the shared ApiError path and retains uncertainty', async () => {
    setCredentials('FIXTURE_USER', 'FIXTURE_PASSWORD')
    const xhr = new FixtureXhr()
    xhr.status = 503
    xhr.responseText = JSON.stringify({ detail: { code: 'fixture_provider_error', detail: 'Authorization: Basic ' + btoa('FIXTURE_USER:FIXTURE_PASSWORD') + ' api_key=sk-FixtureSecret123' } })
    const promise = createUploadGateway({ createXhr: () => xhr as unknown as XMLHttpRequest }).uploadFile({
      operationId: 'api-operation-fixture', fileClientId: 'api-file-fixture', file: pdf(), onProgress: vi.fn(),
    })
    xhr.onload?.()
    const error = await promise.catch((failure: unknown) => failure)
    expect(error).toBeInstanceOf(UploadTransferError)
    expect(error).toMatchObject({ receiptUncertain: true, status: 503, code: 'fixture_provider_error' })
    expect(String(error)).not.toContain('FIXTURE_PASSWORD'); expect(String(error)).not.toContain('sk-FixtureSecret123')
  })

  it('constructs one stable default Queue shared by pages and host without issuing any HTTP request', () => {
    const fetch = vi.fn()
    vi.stubGlobal('fetch', fetch)
    expect(getDefaultUploadQueue()).toBe(getDefaultUploadQueue())
    expect(fetch).not.toHaveBeenCalled()
  })
})
