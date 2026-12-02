import '@testing-library/jest-dom/vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { Link, MemoryRouter, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { UploadExamDialog } from './UploadExamDialog'
import { UploadDialogHost } from './UploadDialogHost'
import { UploadBatchReceipts } from './UploadBatchReceipts'
import { UploadMachine, UploadTransferError } from './uploadMachine'
import type { UploadGateway, UploadReceiptView } from './uploadMachine'
import { UploadQueue, openUploadDialog } from './uploadQueue'

afterEach(() => { cleanup(); sessionStorage.clear() })

const pdf = (name: string) => new File(['%PDF-fixture'], name, { type: 'application/pdf', lastModified: 100 })
function receipt(fileClientId: string): UploadReceiptView {
  return { operationId: 'operation-fixture', fileClientId, documentId: `doc-${fileClientId}`, taskId: `task-${fileClientId}`, sourceName: 'fixture.pdf' }
}
function fixture() {
  let id = 0
  const gateway: UploadGateway = {
    createBatch: vi.fn(async () => ({ operationId: 'operation-fixture' })),
    findReceipt: vi.fn(async () => null),
    uploadFile: vi.fn(async ({ fileClientId }) => receipt(fileClientId)),
    completeBatch: vi.fn(async () => undefined),
  }
  const controller = new UploadMachine({ gateway, makeId: () => `fixture-${++id}` })
  return { controller, gateway }
}

describe('UploadExamDialog (explicit fixture gateway)', () => {
  it('allows multi-selection/removal and confirms every remaining PDF once', async () => {
    const { controller, gateway } = fixture()
    render(<UploadExamDialog open controller={controller} onClose={vi.fn()} />)
    expect(screen.getByRole('dialog', { name: '上传试卷' })).toBeInTheDocument()
    expect(screen.getByLabelText('选择 PDF 文件')).toHaveAttribute('multiple')
    fireEvent.change(screen.getByLabelText('选择 PDF 文件'), { target: { files: [pdf('math.pdf'), pdf('physics.pdf'), pdf('english.pdf')] } })
    fireEvent.click(screen.getByRole('button', { name: '移除 physics.pdf' }))
    expect(screen.queryByText('physics.pdf')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '上传并开始处理' }))
    await waitFor(() => expect(gateway.uploadFile).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.getAllByText('已接收 · 后台处理已提交')).toHaveLength(2))
    expect(screen.queryByRole('button', { name: '移除 math.pdf' })).not.toBeInTheDocument()
    expect(screen.getByLabelText('选择 PDF 文件')).toBeDisabled()
  })

  it('displays real byte progress but does not claim success before the receipt', async () => {
    const { controller, gateway } = fixture()
    let resolve!: (value: UploadReceiptView) => void
    vi.mocked(gateway.uploadFile).mockImplementation(({ onProgress }) => {
      onProgress({ loaded: 50, total: 100 })
      return new Promise((res) => { resolve = res })
    })
    controller.addFiles([pdf('math.pdf')])
    render(<UploadExamDialog open controller={controller} onClose={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: '上传并开始处理' }))
    await waitFor(() => expect(screen.getByRole('progressbar')).toHaveAttribute('value', '50'))
    expect(screen.getByText(/真实字节进度/)).toHaveTextContent('50 B / 100 B（50%）')
    expect(screen.queryByText('已接收 · 后台处理已提交')).not.toBeInTheDocument()
    await act(async () => { resolve(receipt(controller.getSnapshot().files[0].fileClientId)) })
    expect(screen.getByText('已接收 · 后台处理已提交')).toBeInTheDocument()
  })

  it('keeps failure/retry UI and immutable successful receipts', async () => {
    const { controller, gateway } = fixture()
    controller.addFiles([pdf('good.pdf'), pdf('bad.pdf')])
    const badId = controller.getSnapshot().files[1].fileClientId
    vi.mocked(gateway.uploadFile).mockImplementation(async ({ fileClientId }) => {
      if (fileClientId === badId) throw new UploadTransferError('fixture network error', true)
      return receipt(fileClientId)
    })
    render(<UploadExamDialog open controller={controller} onClose={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: '上传并开始处理' }))
    await waitFor(() => expect(screen.getByRole('button', { name: '重试 bad.pdf' })).toBeEnabled())
    expect(screen.getByText(/fixture network error/)).toBeInTheDocument()
    expect(screen.getByText(/结果未确认/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '重试 good.pdf' })).not.toBeInTheDocument()
    vi.mocked(gateway.findReceipt).mockResolvedValueOnce(receipt(badId))
    fireEvent.click(screen.getByRole('button', { name: '重试 bad.pdf' }))
    await waitFor(() => expect(screen.getAllByText('已接收 · 后台处理已提交')).toHaveLength(2))
    expect(gateway.uploadFile).toHaveBeenCalledTimes(2)
  })

  it('provides keyboard closing/focus restoration without discarding selected files', () => {
    const { controller } = fixture()
    const onClose = vi.fn()
    const opener = document.createElement('button')
    document.body.append(opener); opener.focus()
    const view = render(<UploadExamDialog open controller={controller} onClose={onClose} />)
    fireEvent.change(screen.getByLabelText('选择 PDF 文件'), { target: { files: [pdf('math.pdf')] } })
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledTimes(1)
    view.rerender(<UploadExamDialog open={false} controller={controller} onClose={onClose} />)
    expect(document.activeElement).toBe(opener)
    expect(controller.getSnapshot().files).toHaveLength(1)
    opener.remove()
  })
})

function LocationFixture() {
  const location = useLocation()
  return <output data-testid="location">{location.pathname}{location.search}</output>
}

describe('global upload host and receipt retention', () => {
  it('keeps the same queue alive after closing and changing routes, then navigates only after all file requests settle', async () => {
    const { gateway } = fixture()
    let finishGood!: (receipt: UploadReceiptView) => void
    let failBad!: (error: Error) => void
    let complete!: () => void
    vi.mocked(gateway.uploadFile).mockImplementation(({ file }) => file.name === 'good.pdf'
      ? new Promise((resolve) => { finishGood = resolve }) : new Promise((_resolve, reject) => { failBad = reject }))
    vi.mocked(gateway.completeBatch).mockImplementation(() => new Promise((resolve) => { complete = resolve }))
    const queue = new UploadQueue({ gateway, storage: sessionStorage })
    const client = new QueryClient()
    const invalidate = vi.spyOn(client, 'invalidateQueries')
    render(<QueryClientProvider client={client}><MemoryRouter initialEntries={['/review']}>
      <UploadDialogHost queue={queue} /><Link to="/library">切换页面</Link><LocationFixture />
    </MemoryRouter></QueryClientProvider>)
    act(() => openUploadDialog())
    fireEvent.change(screen.getByLabelText('选择 PDF 文件'), { target: { files: [pdf('good.pdf'), pdf('bad.pdf')] } })
    const batchId = queue.getSnapshot().batches[0].clientBatchId
    const fileIds = queue.getSnapshot().batches[0].files.map((file) => file.fileClientId)
    fireEvent.click(screen.getByRole('button', { name: '上传并开始处理' }))
    await waitFor(() => expect(gateway.uploadFile).toHaveBeenCalledTimes(2))
    fireEvent.click(screen.getByRole('button', { name: '关闭' }))
    fireEvent.click(screen.getByRole('link', { name: '切换页面' }))
    expect(screen.getByTestId('location')).toHaveTextContent('/library')
    await act(async () => { finishGood(receipt(fileIds[0])) })
    expect(screen.getByTestId('location')).toHaveTextContent('/library')
    expect(queue.getSnapshot().batches[0].files[0].file).toBeNull()
    expect(queue.getSnapshot().batches[0].files[1].file).not.toBeNull()
    expect(invalidate).toHaveBeenCalled()
    await act(async () => { failBad(new UploadTransferError('fixture failed upload', false)) })
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/jobs?operation=operation-fixture'))
    expect(queue.getSnapshot().batches[0].clientBatchId).toBe(batchId)
    expect(queue.getSnapshot().batches[0].files.map((file) => file.fileClientId)).toEqual(fileIds)
    expect(queue.getSnapshot().batches[0].completion).toBe('pending')
    await act(async () => { complete() })
    act(() => openUploadDialog({ operationId: 'operation-fixture' }))
    expect(screen.getByRole('button', { name: '重试 bad.pdf' })).toBeEnabled()
    expect(screen.queryByRole('button', { name: '重试 good.pdf' })).not.toBeInTheDocument()
  })

  it('opens on robustor:open-upload and navigates when file requests settle, before batch completion', async () => {
    const { gateway } = fixture()
    let complete!: () => void
    vi.mocked(gateway.completeBatch).mockImplementation(() => new Promise((resolve) => { complete = resolve }))
    const queue = new UploadQueue({ gateway, storage: sessionStorage })
    render(<QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={['/review']}>
      <UploadDialogHost queue={queue} /><LocationFixture />
    </MemoryRouter></QueryClientProvider>)
    act(() => openUploadDialog())
    fireEvent.change(screen.getByLabelText('选择 PDF 文件'), { target: { files: [pdf('math.pdf')] } })
    fireEvent.click(screen.getByRole('button', { name: '上传并开始处理' }))
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/jobs?operation=operation-fixture'))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(queue.getSnapshot().batches[0].completion).toBe('pending')
    await act(async () => { complete() })
  })

  it('retains partial failures across navigation and offers a receipt/reupload action, not fake server tasks', async () => {
    const { gateway } = fixture()
    const queue = new UploadQueue({ gateway, storage: sessionStorage })
    const machine = queue.createBatch()
    machine.addFiles([pdf('good.pdf'), pdf('bad.pdf')])
    const badId = machine.getSnapshot().files[1].fileClientId
    vi.mocked(gateway.uploadFile).mockImplementation(async ({ fileClientId }) => {
      if (fileClientId === badId) throw new UploadTransferError('fixture failed', false)
      return receipt(fileClientId)
    })
    await machine.submit()
    const onResume = vi.fn()
    render(<UploadBatchReceipts batches={queue.getSnapshot().batches} onResume={onResume} />)
    expect(screen.getByText('上传回执 · 已接收 1 / 2 个文件')).toBeInTheDocument()
    expect(screen.getByText(/这是本地上传请求回执/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '查看回执 / 补传' }))
    expect(onResume).toHaveBeenCalledWith(machine.getSnapshot().clientBatchId)
    expect(queue.getBatchForOperation('operation-fixture')?.getSnapshot().files[1].file).not.toBeNull()
  })

  it('restores persisted identities/accepted receipts without storing PDF bytes or inventing new IDs', async () => {
    const { gateway } = fixture()
    const queue = new UploadQueue({ gateway, storage: sessionStorage })
    const machine = queue.createBatch()
    machine.addFiles([pdf('math.pdf')]); await machine.submit()
    const restored = new UploadQueue({ gateway, storage: sessionStorage })
    expect(restored.getSnapshot().batches[0].clientBatchId).toBe(machine.getSnapshot().clientBatchId)
    expect(restored.getSnapshot().batches[0].files[0].receipt).toEqual(machine.getSnapshot().files[0].receipt)
    expect(restored.getSnapshot().batches[0].files[0].file).toBeNull()
    expect(sessionStorage.getItem('robustor:upload-receipts:v1')).not.toContain('%PDF-fixture')
    await restored.getBatch(machine.getSnapshot().clientBatchId)?.submit()
    expect(gateway.uploadFile).toHaveBeenCalledTimes(1)
  })

  it('flags unreadable local receipts and does not silently replay them', () => {
    const { gateway } = fixture()
    sessionStorage.setItem('robustor:upload-receipts:v1', '[{"version":999}]')
    const restored = new UploadQueue({ gateway, storage: sessionStorage })
    expect(restored.getSnapshot().persistenceError).toContain('勿盲目重复上传')
    expect(gateway.createBatch).not.toHaveBeenCalled()
  })

  it('does not create a replacement batch when asked to resume an unknown operation', () => {
    const { gateway } = fixture()
    const queue = new UploadQueue({ gateway })
    expect(queue.openBatch({ operationId: 'not-in-this-browser' })).toBeUndefined()
    expect(queue.getSnapshot().batches).toHaveLength(0)
  })
})
