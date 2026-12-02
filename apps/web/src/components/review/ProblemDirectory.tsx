import type { WorkflowProblemListOut, WorkflowProblemOut } from '../../api/queries/workflow'
import { Pagination } from '../exam/Pagination'
import { problemTitle } from '../exam/model'

export function ProblemDirectory({ data, loading, error, selectedId, selection, onSelect, onCheck, onPage }: {
  data?: WorkflowProblemListOut; loading?: boolean; error?: string
  selectedId?: string | null; selection?: Set<string>
  onSelect: (problem: WorkflowProblemOut) => void; onCheck?: (problem: WorkflowProblemOut, selected: boolean) => void; onPage: (page: number) => void
}) {
  const items = data?.items ?? []
  const numbers = new Map<string, number>()
  items.forEach((problem) => { if (problem.number) { const key = `${problem.section} · ${problem.number}`; numbers.set(key, (numbers.get(key) ?? 0) + 1) } })
  const duplicates = [...numbers].filter(([, count]) => count > 1).map(([number]) => number)
  return <section className="wb-directory" aria-label="题目目录">
    <h3>题目目录{data && <span className="wb-hint"> · {data.total} 题</span>}</h3>
    {loading && <div className="muted" role="status">读取目录中…</div>}
    {error && <div className="exam-error" role="alert">{error}</div>}
    {!!duplicates.length && <div className="wb-lock-note">本页存在印刷重号：{duplicates.join('、')}。仅作提醒，仍按稳定 ID 区分，不自动改号。</div>}
    {!loading && !error && !items.length && <div className="muted">暂无题目；可以在草稿补录漏题。</div>}
    <div className="wb-directory-items">{items.map((problem) => <div key={problem.id} className="wb-directory-row" data-active={problem.id === selectedId}>
      {onCheck && <input type="checkbox" checked={selection?.has(problem.id) ?? false} aria-label={`选择${problemTitle(problem)}`} onChange={(event) => onCheck(problem, event.target.checked)} />}
      <button type="button" onClick={() => onSelect(problem)} aria-current={problem.id === selectedId ? 'true' : undefined}>
        <strong>{problemTitle(problem)}</strong>
        <span className="wb-directory-summary">{problem.content?.title || problem.content?.stem || '（空题干）'}</span>
        <span className="wb-hint">{problem.content_confirmed ? '内容已确认' : '内容待确认'} · {problem.answer_complete ? '答案完整' : '答案待补齐'}</span>
      </button>
    </div>)}</div>
    {data && <Pagination label="题目目录" page={data.page} size={data.size} total={data.total} onPage={onPage} disabled={loading} />}
    <div className="wb-hint">目录按服务端 order_index 排列；不会自动重写印刷题号。</div>
  </section>
}
