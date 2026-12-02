import type { PublishBlockerOut, WorkflowDocumentOut } from '../../api/queries/workflow'
import { Button } from '../../ui/Button'

function Reasons({ items, onProblem }: { items: PublishBlockerOut[]; onProblem?: (id: string) => void }) {
  return <ul className="wb-readiness-list">{items.map((item, index) => <li key={`${item.code}:${item.problem_id}:${item.path}:${index}`}>
    {item.detail}{item.path && <span className="wb-hint"> · {item.path}</span>}
    {item.problem_id && onProblem && <Button type="button" variant="ghost" size="sm" onClick={() => onProblem(item.problem_id as string)}>定位题目</Button>}
  </li>)}</ul>
}

export function PublishReadiness({ document, onProblem }: { document: WorkflowDocumentOut; onProblem?: (id: string) => void }) {
  const counts = document.counts
  return <section className="wb-readiness" aria-label="发布检查">
    <h3>发布检查</h3>
    <div className="wb-counts"><span>保留题目 {counts?.problem_count ?? 0}</span><span>内容确认 {counts?.confirmed_content_count ?? 0}</span><span>答案完整 {counts?.answer_complete_count ?? 0}</span><span>活动写入任务 {counts?.active_task_count ?? 0}</span></div>
    {document.publish_blockers?.length ? <><strong className="exam-error">尚不可发布</strong><Reasons items={document.publish_blockers} onProblem={onProblem} /></>
      : <div className="wb-hint">{document.capabilities?.can_publish ? '硬性检查通过；仍需老师确认整卷最终答案。' : '服务端未允许发布；请重新读取检查或等待任务结束。'}</div>}
    {!!document.warnings?.length && <details><summary>复核提醒（不强制调用 AI） · {document.warnings.length}</summary><Reasons items={document.warnings} onProblem={onProblem} /></details>}
  </section>
}
