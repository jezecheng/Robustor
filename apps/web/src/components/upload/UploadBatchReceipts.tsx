import { Button } from '../../ui/Button'
import type { UploadBatchSnapshot } from './uploadMachine'

export type UploadBatchReceiptsProps = {
  batches: readonly UploadBatchSnapshot[]
  onResume: (clientBatchId: string) => void
  highlightedOperationId?: string | null
}

/** Upload failures are not fake server tasks. Keep them as clearly separate local HTTP receipts. */
export function UploadBatchReceipts({ batches, onResume, highlightedOperationId }: UploadBatchReceiptsProps) {
  const pending = batches.filter((batch) => batch.hasSubmitted &&
    (batch.files.some((file) => file.status !== 'accepted') || batch.completion !== 'completed'))
  if (!pending.length) return null
  return <section className="stack" aria-label="待确认上传回执">
    {pending.map((batch) => {
      const accepted = batch.files.filter((file) => file.status === 'accepted').length
      return <div key={batch.clientBatchId} className="card" style={{
        padding: 'var(--space-4)',
        borderColor: batch.operationId === highlightedOperationId ? 'var(--accent)' : undefined,
      }}>
        <div className="row-wrap">
          <div className="grow">
            <strong>上传回执 · 已接收 {accepted} / {batch.files.length} 个文件</strong>
            <div className="muted" style={{ fontSize: 12, overflowWrap: 'anywhere' }}>
              {batch.operationId ? `批次 ${batch.operationId}` : '批次回执尚未确认'} · 未接收文件保留，可查询回执或补传。
            </div>
          </div>
          <Button size="sm" onClick={() => onResume(batch.clientBatchId)}>查看回执 / 补传</Button>
        </div>
        {batch.completionError && <div style={{ color: 'var(--warn)' }}>批次收尾待重试，成功文件无需重传。</div>}
        <div className="muted" style={{ fontSize: 12 }}>这是本地上传请求回执；后台处理状态以下方服务器任务为准。</div>
      </div>
    })}
  </section>
}
