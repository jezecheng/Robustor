import { useMemo, useState } from 'react'
import { Button } from '../../ui/Button'
import { Sheet } from '../../ui/Sheet'
import type { TaskActionView, TaskCardView } from './taskView'
import { uuid } from '../../utils/uuid'

export type TaskActionDialogProps = {
  task: TaskCardView
  action: 'cancel' | 'retry'
  pending?: boolean
  error?: string | null
  requireChargeAcknowledgement?: boolean
  onClose: () => void
  onConfirm: (request: TaskActionView) => void
}

export function TaskActionDialog({ task, action, pending, error, requireChargeAcknowledgement, onClose, onConfirm }: TaskActionDialogProps) {
  const [acknowledged, setAcknowledged] = useState(false)
  const clientIdempotencyKey = useMemo(() => uuid(), [task.id, action])
  const uncertain = action === 'retry' && (task.status === 'interrupted' || requireChargeAcknowledgement === true)
  return <div role="dialog" aria-modal="true" aria-label={action === 'cancel' ? '确认取消任务' : '确认重试失败部分'}>
    <Sheet open title={action === 'cancel' ? '取消任务' : '重试失败部分'} onClose={() => { if (!pending) onClose() }} footer={
      <>
        <Button variant="ghost" disabled={pending} onClick={onClose}>返回</Button>
        <Button variant={action === 'cancel' ? 'danger' : 'primary'} disabled={pending || (uncertain && !acknowledged)}
          onClick={() => onConfirm({ taskId: task.id, action, failedUnitsOnly: true,
            acknowledgePossibleCharge: acknowledged, clientIdempotencyKey })}>
          {pending ? '请求提交中…' : action === 'cancel' ? '确认取消' : '仅重试失败部分'}
        </Button>
      </>
    }>
      <div className="stack">
        <strong style={{ overflowWrap: 'anywhere' }}>{task.sourceName}</strong>
        <p style={{ margin: 0 }}>{action === 'cancel'
          ? '提交取消请求后，需等待后台安全停止。已完成结果与模型请求记录保留，不会提前显示为“已取消”。'
          : '只重试失败单元，保留成功结果、原始批次与历史执行轮次。不会重复已成功的试卷或题目。'}</p>
        {uncertain && <label style={{ color: 'var(--warn)' }}>
          <input type="checkbox" checked={acknowledged} onChange={(event) => setAcknowledged(event.target.checked)} />
          我理解上次模型请求可能已经产生费用，重试可能再次收费。
        </label>}
        {error && <div role="alert" style={{ color: 'var(--danger)' }}>{error}</div>}
      </div>
    </Sheet>
  </div>
}
