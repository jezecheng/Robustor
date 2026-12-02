import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import type { KeyboardEvent } from 'react'
import { Button } from '../../ui/Button'
import { Sheet } from '../../ui/Sheet'
import { canSubmitUpload, isUploadBusy } from './uploadMachine'
import type { UploadMachine } from './uploadMachine'

export type UploadExamDialogProps = {
  open: boolean
  controller: UploadMachine
  onClose: () => void
  onNewBatch?: () => void
  maxFileBytes?: number | null
  persistenceError?: string | null
}

export function formatUploadBytes(bytes: number) {
  if (bytes < 1024) return `${Math.round(bytes)} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

export function UploadExamDialog({ open, controller, onClose, onNewBatch, maxFileBytes, persistenceError }: UploadExamDialogProps) {
  const snapshot = useSyncExternalStore(controller.subscribe, controller.getSnapshot, controller.getSnapshot)
  const [dragging, setDragging] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const busy = isUploadBusy(snapshot)
  const failed = snapshot.files.filter((file) => file.status === 'failed')
  const accepted = snapshot.files.filter((file) => file.status === 'accepted')

  useEffect(() => {
    if (!open) return
    const previous = document.activeElement as HTMLElement | null
    root.current?.querySelector<HTMLElement>('button')?.focus()
    return () => { if (previous?.isConnected) previous.focus() }
  }, [open, controller])

  if (!open) return null
  const submitLabel = busy ? snapshot.phase === 'finalizing' ? '批次收尾中…' : '上传提交中…'
    : snapshot.operationId && !failed.length && accepted.length === snapshot.files.length
      ? '重试批次收尾' : snapshot.hasSubmitted ? '仅重试未接收文件' : '上传并开始处理'

  const trapFocus = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key !== 'Tab') return
    const elements = Array.from(root.current?.querySelectorAll<HTMLElement>(
      'button:not(:disabled), input:not(:disabled), a[href], select:not(:disabled), [tabindex="0"]',
    ) ?? [])
    const first = elements[0]
    const last = elements[elements.length - 1]
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus() }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
  }

  return (
    <div ref={root} role="dialog" aria-modal="true" aria-label="上传试卷" onKeyDown={trapFocus}>
      <Sheet open title="上传试卷" onClose={onClose} footer={
        <>
          {snapshot.hasSubmitted && onNewBatch && <Button variant="ghost" disabled={busy} onClick={onNewBatch}>上传另一批</Button>}
          <Button variant="primary" disabled={!canSubmitUpload(snapshot)} onClick={() => { void controller.submit() }}>
            {submitLabel}
          </Button>
        </>
      }>
        <div className="stack">
          <p style={{ margin: 0 }}>可选择多个 PDF，<strong>每个文件独立创建一张试卷</strong>，不会合卷。</p>
          <div className="muted" style={{ fontSize: 12 }}>
            上传后仅提取内容并保存草稿，不会自动发布或生成答案。AI 用量与费用尚不能在上传前准确预估。
          </div>
          <div
            className="empty"
            style={dragging && !snapshot.hasSubmitted ? { background: 'var(--accent-soft)', borderColor: 'var(--accent)' } : undefined}
            onDragOver={(event) => { event.preventDefault(); if (!snapshot.hasSubmitted) setDragging(true) }}
            onDragLeave={() => setDragging(false)}
            onDrop={(event) => {
              event.preventDefault(); setDragging(false)
              if (!snapshot.hasSubmitted) controller.addFiles(Array.from(event.dataTransfer.files))
            }}
          >
            <label className="stack">
              <span className="empty-title">{dragging ? '松手添加 PDF' : '选择或拖拽多个 PDF'}</span>
              <input type="file" accept=".pdf,application/pdf" multiple aria-label="选择 PDF 文件"
                disabled={snapshot.hasSubmitted}
                onChange={(event) => {
                  controller.addFiles(Array.from(event.target.files ?? [])); event.target.value = ''
                }} />
            </label>
            <div className="empty-hint">
              {maxFileBytes != null ? `单文件不超过 ${formatUploadBytes(maxFileBytes)}` : '仅支持 PDF；单文件大小由服务器校验。'}
            </div>
          </div>

          {!!snapshot.validationIssues.length && <div role="alert" style={{ color: 'var(--warn)' }}>
            {snapshot.validationIssues.map((issue, index) => <div key={index}>{issue}</div>)}
          </div>}
          {snapshot.files.length > 0 && <div className="muted" style={{ fontSize: 12 }}>
            共 {snapshot.files.length} 个文件 · {formatUploadBytes(snapshot.files.reduce((sum, file) => sum + file.descriptor.size, 0))}
            {snapshot.hasSubmitted && ` · 已接收 ${accepted.length} 个 · 未接收 ${snapshot.files.length - accepted.length} 个`}
          </div>}
          <ul className="stack" style={{ margin: 0, padding: 0, listStyle: 'none' }} aria-label="上传文件列表">
            {snapshot.files.map((item) => {
              const transferring = item.status === 'uploading'
              const percent = item.progress.total == null ? null : Math.min(100, Math.floor(item.progress.loaded / item.progress.total * 100))
              return <li key={item.fileClientId} className="stack" style={{
                padding: 'var(--space-3)', border: '1px solid var(--line)', borderRadius: 'var(--radius-sm)', background: 'var(--surface-2)',
              }}>
                <div className="row">
                  <strong className="grow" style={{ overflowWrap: 'anywhere' }}>{item.descriptor.name}</strong>
                  {!snapshot.hasSubmitted && <Button size="sm" variant="ghost" aria-label={`移除 ${item.descriptor.name}`}
                    onClick={() => controller.removeFile(item.fileClientId)}>移除</Button>}
                </div>
                <div className="muted" style={{ fontSize: 12 }}>{formatUploadBytes(item.descriptor.size)}</div>
                {item.status === 'ready' && <span>待提交{!item.file && ' · 请重新选择原 PDF'}</span>}
                {item.status === 'checking' && <span role="status">正在查询已提交回执，不重复创建试卷…</span>}
                {transferring && <div className="stack" style={{ gap: 'var(--space-1)' }}>
                  <progress aria-label={`${item.descriptor.name} 字节上传进度`}
                    {...(item.progress.total != null ? { value: item.progress.loaded, max: item.progress.total } : {})}
                    style={{ width: '100%', accentColor: 'var(--accent)' }} />
                  <span className="muted" style={{ fontSize: 12 }}>
                    已传输 {formatUploadBytes(item.progress.loaded)}{item.progress.total != null && ` / ${formatUploadBytes(item.progress.total)}（${percent}%）`}
                    {percent === 100 ? ' · 字节已传完，等待服务器确认' : ' · 真实字节进度'}
                  </span>
                </div>}
                {item.status === 'accepted' && <span style={{ color: 'var(--ok)' }}>已接收 · 后台处理已提交</span>}
                {item.status === 'failed' && <>
                  <div role="alert" style={{ color: 'var(--danger)', overflowWrap: 'anywhere' }}>{item.error}</div>
                  {item.receiptUncertain && <div className="muted" style={{ fontSize: 12 }}>结果未确认；重试时先查询回执，已接收文件不会再次上传。</div>}
                  <Button size="sm" disabled={busy || (!item.file && item.attempts === 0)}
                    onClick={() => { void controller.submit([item.fileClientId]) }}>重试 {item.descriptor.name}</Button>
                </>}
                {!item.file && item.status !== 'accepted' && !busy && <label className="stack" style={{ fontSize: 12 }}>
                  重新选择原文件：{item.descriptor.name}
                  <input type="file" accept=".pdf,application/pdf" aria-label={`重新选择 ${item.descriptor.name}`}
                    onChange={(event) => {
                      const file = event.target.files?.[0]
                      if (file) controller.attachFile(item.fileClientId, file)
                      event.target.value = ''
                    }} />
                </label>}
                {item.receipt && <details style={{ fontSize: 12 }}>
                  <summary>查看上传回执</summary>
                  <div style={{ overflowWrap: 'anywhere' }}>文件回执：{item.fileClientId}</div>
                  <div style={{ overflowWrap: 'anywhere' }}>试卷：{item.receipt.documentId}</div>
                  <div style={{ overflowWrap: 'anywhere' }}>任务：{item.receipt.taskId}</div>
                </details>}
              </li>
            })}
          </ul>
          {snapshot.batchError && <div role="alert" style={{ color: 'var(--danger)' }}>批次创建失败：{snapshot.batchError}。重试保留同一幂等键。</div>}
          {snapshot.completionError && <div role="alert" style={{ color: 'var(--warn)' }}>批次收尾失败：{snapshot.completionError}。已接收回执保留，无需重复上传成功文件。</div>}
          {persistenceError && <div role="alert" style={{ color: 'var(--warn)' }}>{persistenceError}</div>}
          {snapshot.operationId && <div className="muted" style={{ fontSize: 12, overflowWrap: 'anywhere' }}>批次：{snapshot.operationId}</div>}
          <div className="muted" style={{ fontSize: 12 }}>
            {busy ? '关闭弹窗后上传继续；请勿刷新或关闭浏览器。' : '上传请求结束后自动前往任务中心，不等待 AI 完成。失败文件保留，可单独补传。'}
          </div>
        </div>
      </Sheet>
    </div>
  )
}
