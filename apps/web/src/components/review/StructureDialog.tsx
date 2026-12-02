import { useEffect, useState } from 'react'
import type { WorkflowDocumentOut, WorkflowMergeInput, WorkflowProblemOut, WorkflowReorderInput } from '../../api/queries/workflow'
import { readCompleteWorkflowProblems } from '../../api/queries/workflow'
import { Button } from '../../ui/Button'
import { affectedLockedPaths, fieldLabel } from '../exam/locks'
import { problemTitle } from '../exam/model'
import { WorkbenchDialog } from './WorkbenchDialog'
import { moveProblem } from './structure'

export function StructureDialog({ document, mode, sourceId, onClose, onDirtyChange, onMerge, onReorder, pending, error }: {
  document: WorkflowDocumentOut; mode: 'merge' | 'reorder'; sourceId?: string | null
  onClose: () => void; onDirtyChange: (dirty: boolean) => void
  onMerge: (input: WorkflowMergeInput) => void; onReorder: (input: WorkflowReorderInput) => void
  pending?: boolean; error?: string
}) {
  const [rows, setRows] = useState<WorkflowProblemOut[]>([])
  const [originalIds, setOriginalIds] = useState<string[]>([])
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [targetId, setTargetId] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const [confirmedLocks, setConfirmedLocks] = useState(false)
  const [revision] = useState(document.revision)
  useEffect(() => {
    const controller = new AbortController()
    void readCompleteWorkflowProblems(document.id, controller.signal).then((items) => {
      if (controller.signal.aborted) return
      setRows(items); setOriginalIds(items.map((problem) => problem.id)); setLoading(false)
    }).catch((failure) => { if (!controller.signal.aborted) { setLoading(false); setLoadError(failure instanceof Error ? failure.message : '目录读取失败') } })
    return () => controller.abort()
  }, [document.id])
  const changed = mode === 'reorder' ? rows.some((problem, index) => problem.id !== originalIds[index]) : Boolean(targetId)
  useEffect(() => { onDirtyChange(changed); return () => onDirtyChange(false) }, [changed, onDirtyChange])
  const source = rows.find((problem) => problem.id === sourceId)
  const target = rows.find((problem) => problem.id === targetId)
  const locked = mode === 'merge' ? [...new Set([
    ...affectedLockedPaths(source?.field_meta, ['content.stem', 'content.parts', 'images']),
    ...affectedLockedPaths(target?.field_meta, ['content.stem', 'content.parts', 'images']),
  ])] : []
  const close = () => { if (!changed || window.confirm('放弃未提交的结构修改？已有 ID、题号与内容不会改变。')) onClose() }
  const allowed = document.capabilities?.can_edit && !loading && !loadError && !pending
  return <WorkbenchDialog title={mode === 'reorder' ? '调整草稿题目顺序' : '合并草稿题目'} onClose={close} busy={pending} wide footer={<>
    <Button variant="ghost" onClick={close} disabled={pending}>取消</Button>
    {mode === 'reorder' ? <Button variant="primary" disabled={!allowed || !changed} onClick={() => onReorder({ document_id: document.id, expected_revision: revision, items: rows.map((problem) => ({ id: problem.id, section: problem.section, number: problem.number })) })}>保存顺序（不改题号）</Button>
      : <Button variant="primary" disabled={!allowed || !source || !target || !confirmed || locked.length > 0 && !confirmedLocks} onClick={() => onMerge({ body: { source_id: sourceId as string, target_id: targetId }, expected_revision: revision, confirmed_locked_paths: locked })}>确认合并内容</Button>}
  </>}>
    <div className="wb-hint">已读取 {rows.length} / {document.counts?.problem_count ?? 0} 题的完整分页目录。结构操作保留稳定 ID；不会自动重写印刷题号。</div>
    {loading && <div role="status">读取完整目录中…</div>}
    {loadError && <div role="alert" className="exam-error">{loadError}；关闭后重新进入可重读。</div>}
    {mode === 'reorder' ? <div className="wb-item-list">{rows.map((problem, index) => <div key={problem.id} className="wb-structure-row">
      <span><strong>{problemTitle(problem)}</strong><span className="wb-hint"> · ID {problem.id}</span></span>
      <Button size="sm" disabled={!allowed || index === 0} aria-label={`上移${problemTitle(problem)}`} onClick={() => setRows(moveProblem(rows, problem.id, -1))}>↑</Button>
      <Button size="sm" disabled={!allowed || index === rows.length - 1} aria-label={`下移${problemTitle(problem)}`} onClick={() => setRows(moveProblem(rows, problem.id, 1))}>↓</Button>
    </div>)}</div> : <>
      <p>来源题：<strong>{source ? problemTitle(source) : '请先选择当前来源题'}</strong>；来源 ID：{sourceId}</p>
      <label className="wb-field"><span>目标题（保留此 ID）</span><select className="input" aria-label="合并目标题" value={targetId} disabled={!allowed} onChange={(event) => { setTargetId(event.target.value); setConfirmed(false); setConfirmedLocks(false) }}>
        <option value="">请选择同卷目标题</option>{rows.filter((problem) => problem.id !== sourceId).map((problem) => <option key={problem.id} value={problem.id}>{problemTitle(problem)} · {problem.id}</option>)}
      </select></label>
      {target && <div className="wb-two-fields"><div className="wb-preview"><strong>来源内容</strong><p>{source?.content?.stem}</p></div><div className="wb-preview"><strong>目标题内容</strong><p>{target.content?.stem}</p></div></div>}
      <div className="wb-lock-note">只合并题干、配图与小问内容；来源题采用软删除并关联目标题。来源答案、用户关联与笔记保留在原 ID，不会无提示拼接或清空；合并后必须复核答案并重新确认内容。</div>
      <label className="exam-checkbox"><input type="checkbox" checked={confirmed} disabled={!allowed} onChange={(event) => setConfirmed(event.target.checked)} />我已核对两个稳定 ID，知悉答案不会自动合并，并确认上述内容合并。</label>
      {!!locked.length && <><ul>{locked.map((path) => <li key={path}>{fieldLabel(path)} · {path}</li>)}</ul><label className="exam-checkbox"><input type="checkbox" checked={confirmedLocks} disabled={!allowed} onChange={(event) => setConfirmedLocks(event.target.checked)} />明确确认人工修改锁定内容；不偷偷解除 Lock。</label></>}
    </>}
    {document.revision !== revision && <div className="wb-lock-note">试卷已更新至 v{document.revision}；此编辑依据 v{revision}，服务端将检查冲突，不会自动覆盖输入。</div>}
    {error && <div role="alert" className="exam-error">{error}</div>}
  </WorkbenchDialog>
}
