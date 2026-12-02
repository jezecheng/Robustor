import { useState } from 'react'
import type { WorkflowProblemOut } from '../../api/queries/workflow'
import { Button } from '../../ui/Button'
import { ANALYSIS_MODULES, canGeneratePath, fieldLabel } from '../exam/locks'
import { WorkbenchDialog } from './WorkbenchDialog'
import { uuid } from '../../utils/uuid'

export function GenerationDialog({ title, problem, initialPaths, onClose, onGenerate, onRefresh, allowed = true, pending, error }: {
  title: string; problem?: WorkflowProblemOut; initialPaths?: string[]; onClose: () => void
  onGenerate: (paths: string[], idempotencyKey: string) => void; pending?: boolean; error?: string
  onRefresh?: () => void | Promise<void>; allowed?: boolean
}) {
  const [paths, setPaths] = useState<string[]>(() => (initialPaths ?? ANALYSIS_MODULES.map((item) => item.path))
    .filter((path) => !problem || canGeneratePath(problem, path)))
  const [key] = useState(() => uuid())
  const [refreshing, setRefreshing] = useState(false)
  const choices = initialPaths?.length === 1 ? initialPaths : ANALYSIS_MODULES.map((item) => item.path)
  const available = paths.filter((path) => !problem || canGeneratePath(problem, path))
  const canSubmit = allowed && (!problem || problem.capabilities?.can_generate === true) && available.length > 0 && !pending && !refreshing
  return <WorkbenchDialog title={title} onClose={onClose} busy={pending} footer={<>
    <Button variant="ghost" onClick={onClose} disabled={pending}>取消</Button>
    {onRefresh && <Button disabled={pending || refreshing} onClick={() => { setRefreshing(true); void Promise.resolve(onRefresh()).finally(() => setRefreshing(false)) }}>{refreshing ? '读取中…' : '读取最新状态'}</Button>}
    <Button variant="primary" disabled={!canSubmit} onClick={() => onGenerate(available, key)}>{pending ? '提交中…' : '提交生成任务'}</Button>
  </>}>
    <p>只使用已保存且已确认的当前内容，继续调用原完整 Prompt。后台只接受所选、未锁定且未发生版本冲突的字段；不承诺费用按模块等比例减少。</p>
    <div className="wb-item-list">{choices.map((path) => {
      const blocked = Boolean(problem && !canGeneratePath(problem, path))
      return <label className="exam-checkbox" key={path}><input type="checkbox" checked={available.includes(path)} disabled={pending || blocked}
        onChange={(event) => setPaths((current) => event.target.checked ? [...current, path] : current.filter((item) => item !== path))} />
        {fieldLabel(path)}{blocked && '（已 Lock / 无可更新目标）'}
      </label>
    })}</div>
    <div className="wb-hint">根模块选择包含所有对应小问；小问 Lock 仅跳过该小问。所有可更新部分都被锁定时不会调用模型。任务完成仍是草稿，不会自动发布。</div>
    {!available.length && <div className="wb-lock-note">没有所选的可更新部分；不会提交收费请求。</div>}
    {(!allowed || problem && !problem.capabilities?.can_generate) && <div className="wb-lock-note">服务端当前未允许生成；请保存 / 确认内容，或等待活动任务结束后重新读取。</div>}
    {error && <div role="alert" className="exam-error">{error}</div>}
  </WorkbenchDialog>
}
