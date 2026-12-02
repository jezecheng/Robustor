import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useWorkflowDocuments } from '../api/queries/workflow'
import { Button } from '../ui/Button'
import { Pagination } from '../components/exam/Pagination'
import { examSubjectLabel } from '../components/exam/model'
import { formatDateTime } from '../utils/time'
import '../components/review/review.css'

export default function Review() {
  const [page, setPage] = useState(1)
  const [subject, setSubject] = useState('')
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const documents = useWorkflowDocuments({ publication_status: 'draft', ready_only: true, page, size: 20, subject: subject || undefined, q: query || undefined })
  return <div className="page wb-list-page">
    <div className="page-head"><div><h1 className="page-title">校验台</h1><p className="page-desc">提取就绪的持久草稿列表。保存、确认内容、生成答案、正式发布是四个不同事件。</p></div><Link to="/jobs" className="btn btn-ghost">任务中心</Link></div>
    <form className="wb-filters" onSubmit={(event) => { event.preventDefault(); setQuery(search.trim()); setPage(1) }}>
      <label>学科 <select className="input" aria-label="草稿学科" value={subject} onChange={(event) => { setSubject(event.target.value); setPage(1) }}>
        <option value="">全部学科</option><option value="math">数学</option><option value="phy">物理</option><option value="physics">物理（旧数据）</option><option value="english">英语</option>
      </select></label>
      <input className="input" aria-label="草稿试卷名称" placeholder="搜索试卷名称" value={search} onChange={(event) => setSearch(event.target.value)} />
      <Button type="submit" size="sm">筛选</Button><Button type="button" size="sm" variant="ghost" onClick={() => void documents.refetch()} disabled={documents.isFetching}>刷新</Button>
      <span className="muted">时间：GMT+8</span>
    </form>
    {documents.isLoading && <div className="empty" role="status">读取草稿中…</div>}
    {documents.error && <div className="empty" role="alert"><h3>草稿列表加载失败</h3><p>{documents.error.message}</p><Button onClick={() => void documents.refetch()}>重试</Button></div>}
    {!documents.isLoading && !documents.error && !documents.data?.items?.length && <div className="empty"><h3>暂无提取就绪的草稿</h3><p>上传与失败任务请到任务中心查看。提取完成的试卷会保留在这里，不因任务历史条数而消失。</p><Link to="/jobs">查看任务中心 →</Link></div>}
    <div className="wb-document-list">{documents.data?.items?.map((document) => <article className="card wb-document-card" key={document.id}>
      <div><h3>{document.source_name}</h3><div className="wb-document-meta"><span>{examSubjectLabel(document.subject)} · {document.page_count} 页</span><span>{document.counts?.problem_count ?? 0} 题</span><span>内容确认 {document.counts?.confirmed_content_count ?? 0}</span><span>答案完整 {document.counts?.answer_complete_count ?? 0}</span></div>
        <div className="wb-hint">创建 {formatDateTime(document.created_at)}（GMT+8） · 草稿 / 待发布</div>
        {!!document.publish_blockers?.length && <div className="wb-hint">发布前待处理 {document.publish_blockers.length} 项；在工作台查看完整清单。</div>}
      </div>
      <Link className="btn btn-primary" to={`/review/${encodeURIComponent(document.id)}`}>进入校验台</Link>
    </article>)}</div>
    {documents.data && <Pagination label="草稿试卷" page={documents.data.page} size={documents.data.size} total={documents.data.total} onPage={setPage} disabled={documents.isFetching} />}
  </div>
}
