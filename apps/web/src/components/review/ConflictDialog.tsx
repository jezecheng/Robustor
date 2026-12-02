import { useState } from 'react'
import type { WorkflowProblemOut } from '../../api/queries/workflow'
import { getWorkflowProblem } from '../../api/queries/workflow'
import { Button } from '../../ui/Button'
import { WorkbenchDialog } from './WorkbenchDialog'
import type { ProblemDraft } from './draft'
import { readProblemPath } from './draft'
import { fieldLabel } from '../exam/locks'

function display(value: unknown): string {
  return typeof value === 'string' ? value : JSON.stringify(value ?? null, null, 2)
}

export function ConflictDialog({ draft, onClose, onRebase, onDiscard }: {
  draft: ProblemDraft; onClose: () => void; onRebase: (problem: WorkflowProblemOut) => void; onDiscard: (problem: WorkflowProblemOut) => void
}) {
  const [remote, setRemote] = useState<WorkflowProblemOut | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const load = async () => {
    setLoading(true); setError('')
    try { setRemote(await getWorkflowProblem(draft.base.id)) }
    catch (failure) { setError(failure instanceof Error ? failure.message : '读取最新版本失败') }
    finally { setLoading(false) }
  }
  const edits = { ...draft.content, ...draft.analysis }
  return <WorkbenchDialog title="版本冲突：保留本地输入" onClose={onClose} wide busy={loading} footer={<>
    <Button variant="ghost" onClick={onClose} disabled={loading}>继续保留输入</Button>
    <Button onClick={() => void load()} disabled={loading}>{loading ? '读取中…' : '读取最新版本（不覆盖输入）'}</Button>
    {remote && <Button variant="ghost" onClick={() => { if (window.confirm('放弃所有未保存的题目输入并读取最新版本？')) onDiscard(remote) }}>放弃本地输入</Button>}
    {remote?.capabilities?.can_edit && <Button variant="primary" onClick={() => { try { onRebase(remote) } catch (failure) { setError(failure instanceof Error ? failure.message : '无法处理结构冲突') } }}>保留修改，基于最新版本继续</Button>}
  </>}>
    <p>本地依据版本 v{draft.base.revision}。冲突不会自动覆盖任何输入；读取后请逐块比较，再明确决定是否基于最新版本重新保存。</p>
    {remote && <p>服务端版本 v{remote.revision} · {remote.publication_status === 'published' ? '已发布，只读；不能重新保存' : '草稿'}。</p>}
    {Object.entries(edits).map(([path, value]) => <section className="wb-conflict-row" key={path}>
      <h4>{fieldLabel(path)}</h4>
      <div className="wb-two-fields"><label className="wb-field">本地输入<textarea className="input wb-math-input" readOnly rows={3} value={display(value)} /></label>
        {remote && <label className="wb-field">服务端当前内容<textarea className="input wb-math-input" readOnly rows={3} value={display(readProblemPath(remote, path))} /></label>}
      </div>
    </section>)}
    {(draft.addedParts.length > 0 || draft.removedPartIds.length > 0) && <div className="wb-lock-note">小问结构也已修改。新增 ID 会保留；服务端已移除的小问不能按位置重新绑定。请谨慎核对。</div>}
    {error && <div role="alert" className="exam-error">{error}</div>}
  </WorkbenchDialog>
}
