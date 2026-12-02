import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { useWorkflowDocument, useWorkflowDocumentActions, useWorkflowDocuments, useWorkflowProblem, useWorkflowProblems } from '../api/queries/workflow'
import { useExportDocument, useLatexStatus } from '../api/queries/documents'
import type { ExportFormat } from '../api/queries/documents'
import { Button } from '../ui/Button'
import { OriginalDocumentViewer } from '../components/exam/OriginalDocumentViewer'
import { Pagination } from '../components/exam/Pagination'
import { ProblemViewer } from '../components/exam/ProblemViewer'
import { examSubjectLabel } from '../components/exam/model'
import { ProblemDirectory } from '../components/review/ProblemDirectory'
import { WorkbenchDialog } from '../components/review/WorkbenchDialog'
import { TextField } from '../components/review/Fields'
import { formatDateTime } from '../utils/time'
import '../components/review/review.css'

/** Published library: browsing, protected downloads and whole-document withdrawal only. */
export default function Library() {
  const [search] = useSearchParams()
  const navigate = useNavigate()
  const [page, setPage] = useState(1)
  const [subject, setSubject] = useState('')
  const [name, setName] = useState('')
  const [query, setQuery] = useState('')
  const [documentId, setDocumentId] = useState<string | null>(search.get('document'))
  const requestedDocument = search.get('document')
  const scope = useRef(documentId)
  scope.current = documentId
  const [problemId, setProblemId] = useState<string | null>(null)
  const [problemPage, setProblemPage] = useState(1)
  const [original, setOriginal] = useState(false)
  const [withdrawOpen, setWithdrawOpen] = useState(false)
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const documents = useWorkflowDocuments({ publication_status: 'published', page, size: 20, subject: subject || undefined, q: query || undefined })
  const detail = useWorkflowDocument(documentId ?? undefined, { problem_size: 1 })
  const problems = useWorkflowProblems(documentId ?? undefined, problemPage, 20)
  const current = useWorkflowProblem(problemId ?? undefined)
  const actions = useWorkflowDocumentActions(documentId ?? '')
  const exportDocument = useExportDocument()
  const latex = useLatexStatus()
  const document = detail.data
  useEffect(() => { if (requestedDocument) setDocumentId(requestedDocument) }, [requestedDocument])
  useEffect(() => { if (!documentId && !documents.isPlaceholderData && documents.data?.items?.[0]) setDocumentId(documents.data.items[0].id) }, [documentId, documents.data, documents.isPlaceholderData])
  useEffect(() => { setProblemId(null); setProblemPage(1); setOriginal(false); setWithdrawOpen(false); setError('') }, [documentId])
  useEffect(() => { if (!problemId && problems.data?.items?.[0]) setProblemId(problems.data.items[0].id) }, [problemId, problems.data])
  const download = async (format: ExportFormat) => {
    if (!document || document.publication_status !== 'published') return
    setError('')
    try { await exportDocument.mutateAsync({ documentId: document.id, format, title: document.source_name.replace(/\.pdf$/i, '') }) }
    catch (failure) { setError(failure instanceof Error ? failure.message : '导出失败') }
  }
  return <div className="page wb-library">
    <div className="page-head"><div><h1 className="page-title">已发布题库</h1><p className="page-desc">只读浏览、查看原卷与导出。修改、排序、合并或 AI 生成必须先整卷退回校验台。</p></div><Link to="/review" className="btn btn-ghost">校验台草稿</Link></div>
    <form className="wb-filters" onSubmit={(event) => { event.preventDefault(); setQuery(name.trim()); setPage(1); setDocumentId(null) }}>
      <label>学科 <select className="input" aria-label="题库学科" value={subject} onChange={(event) => { setSubject(event.target.value); setPage(1); setDocumentId(null) }}>
        <option value="">全部学科</option><option value="math">数学</option><option value="phy">物理</option><option value="physics">物理（旧数据）</option><option value="english">英语</option>
      </select></label>
      <input className="input" aria-label="已发布试卷名称" placeholder="搜索试卷名称" value={name} onChange={(event) => setName(event.target.value)} />
      <Button type="submit" size="sm">筛选</Button><span className="muted">时间：GMT+8</span>
    </form>
    {documents.error && <div role="alert" className="exam-error">{documents.error.message}<Button size="sm" onClick={() => void documents.refetch()}>重试</Button></div>}
    <div className="wb-library-grid">
      <aside className="card wb-panel wb-library-documents" aria-label="已发布试卷">
        <h3>试卷 · {documents.data?.total ?? 0}</h3>
        {documents.isLoading && <div role="status">读取试卷中…</div>}
        {!documents.isLoading && !documents.error && !documents.data?.items?.length && <div className="empty">暂无已发布试卷；请先在校验台核对并正式发布。</div>}
        {documents.data?.items?.map((item) => <button key={item.id} className="wb-library-document" data-active={item.id === documentId} onClick={() => setDocumentId(item.id)}>
          <strong>{item.source_name}</strong><span>{examSubjectLabel(item.subject)} · {item.counts?.problem_count ?? 0} 题</span><span className="wb-hint">发布 {formatDateTime(item.published_at)}（GMT+8）</span>
        </button>)}
        {documents.data && <Pagination label="已发布试卷" page={documents.data.page} size={documents.data.size} total={documents.data.total} disabled={documents.isFetching} onPage={setPage} />}
      </aside>
      <section className="wb-library-content">
        {detail.isLoading && <div role="status">读取试卷详情中…</div>}
        {detail.error && <div role="alert" className="exam-error">{detail.error.message}<Button size="sm" onClick={() => void detail.refetch()}>重试</Button></div>}
        {document && document.publication_status !== 'published' && <div className="card wb-panel"><h3>试卷已退回校验台</h3><p>题库不展示正在修改的草稿；已有 ID、答案、图片、Lock 与用户关联保留。</p><Link to={`/review/${encodeURIComponent(document.id)}`}>进入校验台 →</Link></div>}
        {document?.publication_status === 'published' && <>
          <header className="card wb-panel"><h2>{document.source_name}</h2><div className="wb-hint">{examSubjectLabel(document.subject)} · {document.page_count} 页 · {document.counts?.problem_count ?? 0} 题 · 已发布，只读 · v{document.revision}</div>
            <div className="wb-action-row">
              <Button size="sm" onClick={() => setOriginal((value) => !value)} aria-pressed={original}>{original ? '收起原卷' : '查看原卷'}</Button>
              <Button size="sm" disabled={exportDocument.isPending || !latex.data?.available} title={!latex.data?.available ? '服务器未提供 PDF 编译能力；可下载 LaTeX 源码' : undefined} onClick={() => void download('pdf')}>导出 PDF</Button>
              <Button size="sm" disabled={exportDocument.isPending} onClick={() => void download('latex')}>导出 LaTeX</Button>
              <Button size="sm" variant="ghost" disabled={!document.capabilities?.can_withdraw || actions.withdraw.isPending} onClick={() => { setError(''); setReason(''); setWithdrawOpen(true) }}>整卷退回校验台</Button>
            </div>
            {error && !withdrawOpen && <div role="alert" className="exam-error">{error}</div>}
          </header>
          {original && <div className="card wb-panel"><OriginalDocumentViewer document={document} pageNumber={current.data?.content?.page_start} /></div>}
          <div className="wb-library-problems"><aside className="card wb-panel"><ProblemDirectory data={problems.data} loading={problems.isFetching} error={problems.error?.message} selectedId={problemId} onPage={setProblemPage} onSelect={(problem) => setProblemId(problem.id)} /></aside>
            <div className="card wb-panel">
              {current.isLoading && <div role="status">读取题目中…</div>}
              {current.error && <div className="exam-error" role="alert">{current.error.message}</div>}
              {current.data && current.data.document_id === document.id && current.data.publication_status === 'published' && <ProblemViewer problem={current.data} />}
              {!problemId && <div className="muted">从目录选择题目查看。</div>}
            </div>
          </div>
        </>}
      </section>
    </div>
    {withdrawOpen && document && <WorkbenchDialog title="整卷退回校验台" onClose={() => setWithdrawOpen(false)} busy={actions.withdraw.isPending} footer={<>
      <Button variant="ghost" disabled={actions.withdraw.isPending} onClick={() => setWithdrawOpen(false)}>继续保留发布</Button>
      <Button variant="primary" disabled={actions.withdraw.isPending || !document.capabilities?.can_withdraw} onClick={() => {
        setError(''); void actions.withdraw.mutateAsync({ expected_revision: document.revision, reason: reason || undefined }).then((draft) => { if (scope.current !== document.id) return; setWithdrawOpen(false); navigate(`/review/${encodeURIComponent(draft.id)}`) }).catch((failure) => { if (scope.current === document.id) setError(failure instanceof Error ? failure.message : '退回失败') })
      }}>{actions.withdraw.isPending ? '退回中…' : '确认整卷退回'}</Button>
    </>}><p>退回保留内容、答案、图片、Lock、稳定 ID 与已有用户关联，不会清空或重建题目。</p><p>退回后学生不能新选题、公开查看或导出这份试卷；原错题关联与笔记保留，并显示原题暂时下架。</p><TextField label="退回原因（可选）" value={reason} multiline onChange={setReason} />
      {error && <div role="alert" className="exam-error">{error}<Button size="sm" onClick={() => void detail.refetch()}>读取最新发布状态</Button></div>}
    </WorkbenchDialog>}
  </div>
}
