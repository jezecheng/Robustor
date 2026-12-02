import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import type { GenerateOut, StandardAnswerResultOut, WorkflowProblemOut } from '../api/queries/workflow'
import { useWorkflowDocument, useWorkflowDocumentActions, useWorkflowProblem, useWorkflowProblems } from '../api/queries/workflow'
import { Button } from '../ui/Button'
import { OriginalDocumentViewer } from '../components/exam/OriginalDocumentViewer'
import { examSubjectLabel } from '../components/exam/model'
import { ProblemDirectory } from '../components/review/ProblemDirectory'
import { ProblemEditor } from '../components/review/ProblemEditor'
import { PublishReadiness } from '../components/review/PublishReadiness'
import { PublishDialog } from '../components/review/PublishDialog'
import { CreateProblemDialog } from '../components/review/CreateProblemDialog'
import { GenerationDialog } from '../components/review/GenerationDialog'
import { GenerationStatus } from '../components/review/GenerationStatus'
import { WorkbenchDialog } from '../components/review/WorkbenchDialog'
import { StandardAnswerUploadDialog, StandardAnswerResultDialog } from '../components/review/StandardAnswerUploadDialog'
import { TextField } from '../components/review/Fields'
import { useUnsavedChanges } from '../components/review/useUnsavedChanges'
import { StructureDialog } from '../components/review/StructureDialog'
import { formatDateTime } from '../utils/time'
import '../components/review/review.css'

/** Route: /review/:documentId. No Upload or transient ingest preview editing source. */
export default function ReviewDetail() {
  const { documentId } = useParams<{ documentId: string }>()
  const [search] = useSearchParams()
  const requestedProblem = search.get('problem')
  const navigate = useNavigate()
  const scope = useRef(documentId)
  scope.current = documentId
  const [selectedId, setSelectedId] = useState<string | null>(search.get('problem'))
  const [directoryPage, setDirectoryPage] = useState(1)
  const [selection, setSelection] = useState<Map<string, WorkflowProblemOut>>(new Map())
  const [editorDirty, setEditorDirty] = useState(false)
  const [dialogDirty, setDialogDirty] = useState(false)
  const [panel, setPanel] = useState('current')
  const [originalOpen, setOriginalOpen] = useState(false)
  const [publishOpen, setPublishOpen] = useState(false)
  const [createOpen, setCreateOpen] = useState(false)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [standardAnswerOpen, setStandardAnswerOpen] = useState(false)
  const [standardAnswerResult, setStandardAnswerResult] = useState<StandardAnswerResultOut | null>(null)
  const [metadata, setMetadata] = useState<{ name: string; revision: number } | null>(null)
  const [generateScope, setGenerateScope] = useState<'all' | 'selected' | null>(null)
  const [structureMode, setStructureMode] = useState<'merge' | 'reorder' | null>(null)
  const [generation, setGeneration] = useState<GenerateOut | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const documentQuery = useWorkflowDocument(documentId, { problem_size: 1 })
  const directory = useWorkflowProblems(documentId, directoryPage, 30)
  const document = documentQuery.data
  const current = useWorkflowProblem(selectedId ?? undefined, (document?.counts?.active_task_count ?? 0) > 0)
  const actions = useWorkflowDocumentActions(documentId ?? '')
  const metadataDirty = Boolean(metadata && metadata.name !== document?.source_name)
  const dirty = editorDirty || dialogDirty || metadataDirty
  const blocker = useUnsavedChanges(dirty)
  const canEdit = document?.capabilities?.can_edit === true
  const pending = actions.publish.isPending || actions.confirm.isPending || actions.metadata.isPending || actions.create.isPending || actions.generate.isPending || actions.merge.isPending || actions.reorder.isPending || actions.standardAnswers.isPending
  useEffect(() => {
    setSelectedId(requestedProblem); setDirectoryPage(1); setSelection(new Map()); setEditorDirty(false); setDialogDirty(false)
    setMetadata(null); setPublishOpen(false); setCreateOpen(false); setConfirmOpen(false); setGenerateScope(null); setStructureMode(null)
    setGeneration(null); setError(''); setNotice(''); setStandardAnswerOpen(false); setStandardAnswerResult(null)
  }, [documentId, requestedProblem])
  useEffect(() => { if (!selectedId && directory.data?.items?.[0]) setSelectedId(directory.data.items[0].id) }, [selectedId, directory.data])
  useEffect(() => {
    setSelection((old) => {
      if (!old.size) return old
      const next = new Map(old)
      for (const problem of [...(directory.data?.items ?? []), ...(current.data ? [current.data] : [])]) if (next.has(problem.id)) next.set(problem.id, problem)
      return next
    })
  }, [directory.data, current.data])
  // Esc 快捷键：收起原卷预览面板
  useEffect(() => {
    if (!originalOpen) return
    const handler = (e: KeyboardEvent) => { if (e.key === 'Escape') setOriginalOpen(false) }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [originalOpen])
  const refreshDocument = useCallback(() => { void documentQuery.refetch() }, [documentQuery.refetch])
  const select = (id: string) => {
    if (id === selectedId) { setPanel('current'); return }
    if (editorDirty && !window.confirm('当前题有未保存输入。放弃这些输入并切换题目？')) return
    setEditorDirty(false); setSelectedId(id); setPanel('current')
  }
  const failure = (error: unknown) => { if (scope.current === documentId) setError(error instanceof Error ? error.message : '操作失败，请重新读取后重试') }
  if (!documentId) return <div className="page empty"><h3>缺少试卷 ID</h3><Link to="/review">返回草稿列表</Link></div>
  if (documentQuery.isLoading) return <div className="page empty" role="status">正在读取工作台…</div>
  if (!document) return <div className="page empty" role="alert"><h3>工作台读取失败</h3><p>{documentQuery.error?.message ?? '试卷不存在或不可查看'}</p><Button onClick={() => void documentQuery.refetch()}>重试</Button><Link to="/review">返回草稿列表</Link></div>
  const caps = document.capabilities
  return <div className="page wb-page">
    <div className="page-head"><div><h1 className="page-title">{document.source_name}</h1><p className="page-desc">{examSubjectLabel(document.subject)} · {document.publication_status === 'draft' ? '草稿 / 待发布' : '已发布 / 只读'} · v{document.revision} · 创建 {formatDateTime(document.created_at)}（GMT+8）</p></div>
      <Link to="/review" className="btn btn-ghost">返回草稿列表</Link>
    </div>
    <div className="wb-action-row">
      <Button size="sm" disabled={!canEdit || dirty || pending} onClick={() => { setError(''); setMetadata({ name: document.source_name, revision: document.revision }) }}>试卷名称</Button>
      <Button size="sm" disabled={!caps?.can_confirm_content || dirty || pending} onClick={() => { setError(''); setConfirmOpen(true) }}>确认整卷内容</Button>
      <Button size="sm" disabled={!canEdit || dirty || pending} onClick={() => { setError(''); setStandardAnswerOpen(true) }}>上传标准答案</Button>
      <Button size="sm" disabled={!caps?.can_generate || dirty || pending} onClick={() => { setError(''); setGenerateScope('all') }}>AI 生成整卷</Button>
      <Button size="sm" disabled={!canEdit || dirty || pending || !selection.size || [...selection.values()].some((problem) => !problem.capabilities?.can_generate)} onClick={() => { setError(''); setGenerateScope('selected') }}>AI 生成所选 {selection.size} 题</Button>
      <Button size="sm" disabled={!canEdit || dirty || pending} onClick={() => { setError(''); setCreateOpen(true) }}>补录漏题</Button>
      <Button size="sm" variant="ghost" disabled={!canEdit || dirty || pending || (document.counts?.problem_count ?? 0) < 2} onClick={() => { setError(''); setStructureMode('reorder') }}>调整题目顺序</Button>
      <Button size="sm" variant="ghost" disabled={!canEdit || dirty || pending || !selectedId || (document.counts?.problem_count ?? 0) < 2} onClick={() => { setError(''); setStructureMode('merge') }}>合并当前题</Button>
      <Button size="sm" variant="ghost" disabled title="专用稳定 ID / 小问移动 / 答案证据绑定 DTO 尚未实现，不调用假接口">拆分题目（暂不支持）</Button>
      <Button size="sm" variant="ghost" disabled={dirty || pending} onClick={() => { setError(''); setPublishOpen(true) }}>整卷预览 / 发布检查</Button>
      <Button size="sm" variant="primary" disabled={!caps?.can_publish || dirty || pending || Boolean(document.publish_blockers?.length)} onClick={() => { setError(''); setPublishOpen(true) }}>发布整卷</Button>
      <Button size="sm" variant="ghost" onClick={refreshDocument} disabled={documentQuery.isFetching}>刷新检查</Button>
    </div>
    {!!selection.size && <div className="wb-hint">已选择 {selection.size} 题（跨目录分页保留稳定 ID）。<Button size="sm" variant="ghost" onClick={() => setSelection(new Map())}>清除选择</Button></div>}
    {!document.extraction_ready && <div className="wb-lock-note">提取尚未就绪，请先在任务中心核对源任务；不会跳回上传页校验。</div>}
    {dirty && <div className="wb-lock-note">有未保存输入。先保存或明确放弃，再确认内容、生成或发布。</div>}
    {notice && <div role="status" className="wb-success">{notice}</div>}
    {error && !publishOpen && !confirmOpen && !createOpen && !metadata && !generateScope && !structureMode && <div role="alert" className="exam-error">{error}</div>}
    {generation && <GenerationStatus result={generation} onSettled={refreshDocument} />}
    <details className="wb-readiness-details"><summary>发布条件与阻塞 · {document.publish_blockers?.length ?? 0} 项</summary><PublishReadiness document={document} onProblem={select} /></details>
    <div className="wb-panel-tabs" role="group" aria-label="工作台面板">
      <Button size="sm" onClick={() => setPanel('directory')} aria-pressed={panel === 'directory'}>题目目录</Button>
      <Button size="sm" onClick={() => setPanel('current')} aria-pressed={panel === 'current'}>当前题</Button>
      <Button size="sm" variant="ghost" onClick={() => setOriginalOpen((v) => !v)} aria-pressed={originalOpen}>
        {originalOpen ? '收起原卷预览 »' : '展开原卷预览 »'}
      </Button>
    </div>
    <div className={`wb-main-wrap${originalOpen ? ' wb-original-open' : ''}`}>
      <div className="wb-grid">
        <aside className="card wb-panel" data-active={panel === 'directory'}><ProblemDirectory data={directory.data} loading={directory.isFetching} error={directory.error?.message} selectedId={selectedId} selection={new Set(selection.keys())} onPage={setDirectoryPage}
          onSelect={(problem) => select(problem.id)} onCheck={canEdit ? (problem, checked) => setSelection((old) => { const next = new Map(old); if (checked) next.set(problem.id, problem); else next.delete(problem.id); return next }) : undefined} /></aside>
        <div className="card wb-panel" data-active={panel === 'current'}>
          {current.isLoading && <div role="status">读取当前题中…</div>}
          {current.error && <div role="alert" className="exam-error">{current.error.message}<Button size="sm" onClick={() => void current.refetch()}>重试</Button></div>}
          {current.data && current.data.document_id === document.id && <ProblemEditor key={current.data.id} problem={current.data} onDirtyChange={setEditorDirty} onSaved={refreshDocument} answersEnabled />}
          {current.data && current.data.document_id !== document.id && <div role="alert" className="exam-error">该题不属于当前试卷；请从目录重新选择，不会修改其他试卷。</div>}
          {!selectedId && !current.isLoading && <div className="muted">从目录选择题目，或补录漏题。</div>}
        </div>
      </div>
      <aside className={`card wb-original-panel${originalOpen ? ' is-open' : ''}`} aria-label="原卷预览">
        <OriginalDocumentViewer document={document} pageNumber={current.data?.content?.page_start} />
      </aside>
      <button
        type="button"
        className="wb-original-rail"
        onClick={() => setOriginalOpen((v) => !v)}
        aria-label={originalOpen ? '收起原卷预览' : '展开原卷预览'}
        aria-expanded={originalOpen}
        title={originalOpen ? '收起原卷预览 (Esc)' : '展开原卷预览 (Esc)'}
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><polyline points="9 18 15 12 9 6"></polyline></svg>
        <span>{originalOpen ? '收起' : '原卷'}</span>
      </button>
    </div>
    {metadata && <WorkbenchDialog title="修改草稿试卷名称" busy={actions.metadata.isPending} onClose={() => { if (!metadataDirty || window.confirm('放弃未保存的试卷名称？')) setMetadata(null) }} footer={<>
      <Button variant="primary" disabled={actions.metadata.isPending || !metadata.name.trim()} onClick={() => {
        setError(''); void actions.metadata.mutateAsync({ expected_revision: metadata.revision, source_name: metadata.name.trim() }).then(() => { if (scope.current !== document.id) return; setMetadata(null); setNotice('草稿名称已保存，未发布。') }).catch(failure)
      }}>保存名称</Button>
    </>}><TextField label="草稿试卷名称" value={metadata.name} onChange={(name) => setMetadata({ ...metadata, name })} /><div className="wb-hint">只修改显示名，不改物理原卷文件。学科只读：{examSubjectLabel(document.subject)}。</div>{error && <div role="alert" className="exam-error">{error}</div>}</WorkbenchDialog>}
    {createOpen && <CreateProblemDialog document={document} pending={actions.create.isPending} error={error} onDirtyChange={setDialogDirty} onClose={() => setCreateOpen(false)} onCreate={(body) => {
      setError(''); void actions.create.mutateAsync(body).then((problem) => { if (scope.current !== document.id) return; setCreateOpen(false); setDialogDirty(false); select(problem.id); setNotice('漏题已补录为草稿；请核对并单独确认内容。') }).catch(failure)
    }} />}
    {confirmOpen && <WorkbenchDialog title="确认整卷当前内容" busy={actions.confirm.isPending} onClose={() => setConfirmOpen(false)} footer={<>
      <Button variant="ghost" onClick={() => setConfirmOpen(false)} disabled={actions.confirm.isPending}>取消</Button>
      <Button variant="primary" disabled={actions.confirm.isPending || dirty} onClick={() => {
        setError(''); void actions.confirm.mutateAsync({ expected_revision: document.revision }).then(() => { if (scope.current !== document.id) return; setConfirmOpen(false); setNotice('整卷内容已确认；没有生成答案或发布。') }).catch(failure)
      }}>确认内容（不发布）</Button>
    </>}><p>确认所有保留题目的当前题干、选项、题号、配图与小问内容。后续内容修改会使对应确认失效。</p><p>这不会生成答案，也不会把草稿放入题库。</p>{error && <div role="alert" className="exam-error">{error}</div>}</WorkbenchDialog>}
    {generateScope && <GenerationDialog title={generateScope === 'all' ? '整卷生成（保持原 Prompt）' : `生成所选 ${selection.size} 题（保持原 Prompt）`} pending={actions.generate.isPending} error={error}
      allowed={!dirty && (generateScope === 'all' ? caps?.can_generate === true : canEdit && selection.size > 0 && [...selection.values()].every((problem) => problem.capabilities?.can_generate))}
      onRefresh={() => documentQuery.refetch().then(() => {})} onClose={() => setGenerateScope(null)} onGenerate={(paths, key) => {
      setError(''); void actions.generate.mutateAsync({ expected_revision: document.revision, ...(generateScope === 'selected' ? { problem_ids: [...selection.keys()] } : {}), update_paths: paths, client_idempotency_key: key }).then((result) => { if (scope.current !== document.id) return; setGeneration(result); setGenerateScope(null) }).catch(failure)
    }} />}
    {structureMode && <StructureDialog document={document} mode={structureMode} sourceId={selectedId} pending={actions.merge.isPending || actions.reorder.isPending} error={error} onDirtyChange={setDialogDirty} onClose={() => setStructureMode(null)}
      onReorder={(input) => { setError(''); void actions.reorder.mutateAsync(input).then(() => { if (scope.current !== document.id) return; setStructureMode(null); setDialogDirty(false); setNotice('题目顺序已保存；稳定 ID 与印刷题号不变。') }).catch(failure) }}
      onMerge={(input) => { setError(''); void actions.merge.mutateAsync(input).then((target) => { if (scope.current !== document.id) return; setStructureMode(null); setDialogDirty(false); setSelection(new Map()); select(target.id); setNotice('内容已合并到目标题。来源答案与用户关联保留；请重新核对答案与内容确认。') }).catch(failure) }} />}
    {standardAnswerOpen && <StandardAnswerUploadDialog document={document} pending={actions.standardAnswers.isPending} error={error} onClose={() => setStandardAnswerOpen(false)} onUpload={(file) => {
      setError(''); void actions.standardAnswers.mutateAsync({ file, expected_revision: document.revision }).then((result) => { if (scope.current !== document.id) return; setStandardAnswerOpen(false); setStandardAnswerResult(result); setNotice(`标准答案已上传：识别 ${result.total_recognized} 个，匹配 ${result.total_matched} 个，锁定 ${result.total_locked} 个`) }).catch(failure)
    }} />}
    {standardAnswerResult && <StandardAnswerResultDialog result={standardAnswerResult} onClose={() => setStandardAnswerResult(null)} />}
    {publishOpen && <PublishDialog document={document} pending={actions.publish.isPending} error={error} onClose={() => setPublishOpen(false)} onPublish={() => {
      if (dirty) return
      setError(''); void actions.publish.mutateAsync({ expected_revision: document.revision, confirm_final_answers: true }).then((published) => { if (scope.current !== document.id) return; setPublishOpen(false); navigate(`/library?document=${encodeURIComponent(published.id)}`) }).catch(failure)
    }} />}
    {blocker.state === 'blocked' && <WorkbenchDialog title="未保存输入：确认离开？" onClose={() => blocker.reset()} footer={<>
      <Button variant="primary" onClick={() => blocker.reset()}>留在工作台</Button><Button variant="danger" onClick={() => blocker.proceed()}>放弃未保存输入并离开</Button>
    </>}><p>未保存的题干、解析、配图或漏题输入会丢失。已保存内容、ID 与 Lock 不受影响。</p></WorkbenchDialog>}
  </div>
}
