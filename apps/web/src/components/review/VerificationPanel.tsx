import { useState } from 'react'
import type { VerificationOut } from '../../api/queries/answers'
import type { WorkflowProblemOut } from '../../api/queries/workflow'
import { Button } from '../../ui/Button'
import { formatDateTime } from '../../utils/time'
import { contentParts, partTitle } from '../exam/model'
import { WorkbenchDialog } from './WorkbenchDialog'

const STATUS: Record<string, string> = { not_requested: '尚未请求 AI 校验', running: 'AI 校验中', passed: 'AI 校验通过', warning: 'AI 校验有提醒', failed: 'AI 校验失败', skipped: '老师明确跳过 AI 校验' }

export function VerificationPanel({ problem, latest, unsaved, pending, error, onVerify, onSkip, unavailable = false }: {
  problem: WorkflowProblemOut; latest?: VerificationOut | null; unsaved?: boolean; pending?: boolean; error?: string
  onVerify?: (partId: string | null) => void; onSkip?: (partId: string | null) => void
  unavailable?: boolean
}) {
  const [partId, setPartId] = useState('')
  const [skipOpen, setSkipOpen] = useState(false)
  // Prefer the fresh persisted projection for the same receipt ID. A previous
  // POST response must not resurrect "passed" after a save marked it stale.
  const verification = latest && latest.id !== problem.verification?.id ? latest : problem.verification ?? latest
  const stale = Boolean(unsaved || verification?.is_stale || verification?.content_revision != null && verification.content_revision !== problem.content_revision)
  const allowed = problem.capabilities?.can_edit && !unsaved && !pending && !unavailable
  return <section className="wb-block" aria-label="独立 AI 校验意见">
    <h3>独立 AI 校验意见</h3>
    <div className={stale ? 'wb-lock-note' : 'wb-hint'}>{stale ? '意见已过期或存在未保存输入；不代表当前答案已通过。' : STATUS[verification?.status ?? problem.verification_status]}</div>
    <div className="wb-hint">意见绑定已保存内容与答案版本，不修改答案或 Lock。发布仍需老师明确确认最终答案。</div>
    {unavailable && <div className="wb-lock-note">图片答案 / AI 校验独立接口尚未接入，以下操作暂不可用。本轮可手工填写答案，并在发布时明确确认最终答案；不假装已完成 OCR 或跳过记录。</div>}
    {verification?.summary && <p>{verification.summary}</p>}
    {!!verification?.opinions?.length && <ul className="wb-readiness-list">{verification.opinions.map((opinion, index) => <li key={index}>{opinion.detail}{opinion.part_id && <span className="wb-hint"> · 小问 ID {opinion.part_id}</span>}</li>)}</ul>}
    {verification?.created_at && <div className="wb-hint">记录时间 {formatDateTime(verification.created_at)}（GMT+8） · 内容 v{verification.content_revision ?? '—'} / 答案 v{verification.answer_revision ?? '—'}</div>}
    {verification?.error && <div className="exam-error">{verification.error}</div>}
    <div className="wb-action-row">
      {!!problem.content?.parts?.length && <select className="input" style={{ width: 'auto' }} aria-label="AI 校验目标" value={partId} disabled={!allowed} onChange={(event) => setPartId(event.target.value)}>
        <option value="">整题（含所有保留小问）</option>{contentParts(problem.content).filter((part) => !part.parts?.length).map((part, index) => <option key={part.part_id} value={part.part_id}>{partTitle(part, index)} · {part.part_id}</option>)}
      </select>}
      {onVerify && <Button size="sm" disabled={!allowed} onClick={() => onVerify(partId || null)}>可选 AI 校验已保存答案</Button>}
      {onSkip && <Button size="sm" variant="ghost" disabled={!allowed} onClick={() => setSkipOpen(true)}>明确跳过 AI 校验</Button>}
    </div>
    {error && <div role="alert" className="exam-error">{error}</div>}
    {skipOpen && <WorkbenchDialog title="明确跳过 AI 校验" busy={pending} onClose={() => setSkipOpen(false)} footer={<>
      <Button variant="ghost" onClick={() => setSkipOpen(false)} disabled={pending}>取消</Button><Button variant="primary" disabled={!allowed} onClick={() => { onSkip?.(partId || null); setSkipOpen(false) }}>记录跳过（不发布）</Button>
    </>}><p>本次不请求 AI 检查答案，但发布前仍须老师核对所有最终答案。</p><p>跳过校验不代表图片 OCR 免费；已经发生的 OCR 用量会独立记录。</p></WorkbenchDialog>}
  </section>
}
