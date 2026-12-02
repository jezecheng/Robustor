import { useEffect, useState } from 'react'
import type { WorkflowDocumentOut } from '../../api/queries/workflow'
import { useWorkflowProblems } from '../../api/queries/workflow'
import { Button } from '../../ui/Button'
import { ProblemViewer } from '../exam/ProblemViewer'
import { Pagination } from '../exam/Pagination'
import { PublishReadiness } from './PublishReadiness'
import { WorkbenchDialog } from './WorkbenchDialog'

export function PublishDialog({ document, onClose, onPublish, pending, error }: {
  document: WorkflowDocumentOut; onClose: () => void; onPublish: () => void; pending?: boolean; error?: string
}) {
  const [page, setPage] = useState(1)
  const [confirmed, setConfirmed] = useState(false)
  const problems = useWorkflowProblems(document.id, page, 10)
  const allowed = document.capabilities?.can_publish === true && !document.publish_blockers?.length && (document.counts?.problem_count ?? 0) > 0
  useEffect(() => setConfirmed(false), [document.revision])
  return <WorkbenchDialog title="整卷预览与发布" onClose={onClose} busy={pending} wide footer={<>
    <Button variant="ghost" onClick={onClose} disabled={pending}>返回校验，不发布</Button>
    <Button variant="primary" onClick={onPublish} disabled={!allowed || !confirmed || pending}>{pending ? '发布中…' : '发布整卷'}</Button>
  </>}>
    <PublishReadiness document={document} />
    <div className="wb-hint">预览按真实分页读取全部题目，不限最近 50 条或前 100 题。保存、内容确认、生成成功都不等于发布。</div>
    {problems.isLoading && <div role="status">读取预览中…</div>}
    {problems.error && <div role="alert" className="exam-error">{problems.error.message}</div>}
    {problems.data?.items?.map((problem) => <div className="card wb-preview-problem" key={problem.id}><ProblemViewer problem={problem} /></div>)}
    {problems.data && <Pagination label="整卷预览" page={problems.data.page} size={problems.data.size} total={problems.data.total} disabled={problems.isFetching} onPage={setPage} />}
    <label className="wb-final-confirm"><input type="checkbox" checked={confirmed} disabled={!allowed || pending} onChange={(event) => setConfirmed(event.target.checked)} />
      我已核对整卷及全部保留小问的最终答案，并确认发布。可以跳过 AI 校验；Lock 不是发布条件。
    </label>
    <div className="wb-hint">已发布内容在题库只读。任何修改、排序、合并或生成前都必须整卷退回校验台。</div>
    {error && <div role="alert" className="exam-error">{error}</div>}
  </WorkbenchDialog>
}
