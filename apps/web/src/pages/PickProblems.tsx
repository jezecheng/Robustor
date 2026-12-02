/**
 * 从题库选题页面（用户）
 */

import { useState, useMemo, useEffect } from 'react'
import { Link } from 'react-router-dom'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { useAddWrongProblem, useMyWrongProblems } from '../api/queries/userProblems'
import { useDocuments } from '../api/queries/documents'
import { useProblems } from '../api/queries/problems'
import { redactSensitiveText } from '../api/client'
import { formatDate } from '../utils/time'

const DOCUMENT_PAGE_SIZE = 12
const PROBLEM_PAGE_SIZE = 20

function truncate(text: string, maxLen: number) {
  if (text.length <= maxLen) return text
  return text.slice(0, maxLen) + '...'
}

type PaginationProps = {
  label: string
  page: number
  size: number
  total: number
  onPageChange: (page: number) => void
  disabled?: boolean
  compact?: boolean
}

function Pagination({ label, page, size, total, onPageChange, disabled, compact }: PaginationProps) {
  const pages = Math.max(1, Math.ceil(total / size))
  return (
    <nav className={`pagination${compact ? ' pagination-compact' : ''}`} aria-label={`${label}分页`}>
      <span className="pagination-summary">第 {page} / {pages} 页 · 共 {total} {label === '试卷' ? '份试卷' : '道题'}</span>
      <Button size="sm" aria-label={`${label}上一页`} onClick={() => onPageChange(page - 1)} disabled={disabled || page <= 1}>
        上一页
      </Button>
      <Button size="sm" aria-label={`${label}下一页`} onClick={() => onPageChange(page + 1)} disabled={disabled || page >= pages}>
        下一页
      </Button>
    </nav>
  )
}

export default function PickProblems() {
  const [selectedDoc, setSelectedDoc] = useState<string | null>(null)
  const [documentPage, setDocumentPage] = useState(1)
  const [problemPage, setProblemPage] = useState(1)
  const [recentlyAddedIds, setRecentlyAddedIds] = useState<Set<string>>(new Set())

  const addWrongProblem = useAddWrongProblem()
  const myWrongProblems = useMyWrongProblems()

  // 现有试卷 API 返回完整数组，复用 hook 后做本地分页；不偷偷取最近 N 份。
  // 题目 API 是服务器分页信封，必须使用 items/total/page/size 而不是数组长度。
  const documents = useDocuments()
  const problemParams = useMemo(() => ({
    documentId: selectedDoc || undefined,
    status: 'confirmed' as const,
    page: problemPage,
    size: PROBLEM_PAGE_SIZE,
  }), [selectedDoc, problemPage])
  const problems = useProblems(problemParams, Boolean(selectedDoc))

  const allDocuments = documents.data ?? []
  const documentTotal = allDocuments.length
  const documentPages = Math.max(1, Math.ceil(documentTotal / DOCUMENT_PAGE_SIZE))
  const visibleDocumentPage = Math.min(documentPage, documentPages)
  const visibleDocuments = allDocuments.slice(
    (visibleDocumentPage - 1) * DOCUMENT_PAGE_SIZE,
    visibleDocumentPage * DOCUMENT_PAGE_SIZE,
  )
  const selectedDocument = allDocuments.find((document) => document.id === selectedDoc)
  // keepPreviousData 在换卷/翻页时保留旧响应，不能把旧卷试题呈现在新卷标题下。
  const currentProblemData = problems.isPlaceholderData ? undefined : problems.data
  const items = currentProblemData?.items ?? []
  const problemTotal = currentProblemData?.total ?? 0
  const responsePage = currentProblemData?.page ?? problemPage
  const responseSize = currentProblemData?.size || PROBLEM_PAGE_SIZE
  const problemPages = Math.max(1, Math.ceil(problemTotal / responseSize))

  useEffect(() => {
    if (documents.isSuccess && selectedDoc && !allDocuments.some((document) => document.id === selectedDoc)) {
      setSelectedDoc(null)
      setProblemPage(1)
    }
  }, [documents.data, documents.isSuccess, selectedDoc])

  useEffect(() => {
    if (currentProblemData && problemPage > problemPages) setProblemPage(problemPages)
  }, [currentProblemData, problemPage, problemPages])

  // 已添加的题目 ID 集合
  const addedProblemIds = useMemo(() => {
    return new Set([...(myWrongProblems.data?.map((problem) => problem.problem_id) ?? []), ...recentlyAddedIds])
  }, [myWrongProblems.data, recentlyAddedIds])

  const handleAdd = (problemId: string) => {
    if (addWrongProblem.isPending || addedProblemIds.has(problemId)) return
    addWrongProblem.mutate(
      { problemId },
      {
        onSuccess: () => {
          // 只在服务器成功后标记，避免 invalidate 的短暂窗口允许重复添加。
          setRecentlyAddedIds((previous) => new Set([...previous, problemId]))
        },
      }
    )
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1 className="page-title">从题库选题</h1>
          <p className="page-desc">浏览已发布试卷，选择做错的题目添加到错题本 · 日期 GMT+8</p>
        </div>
        <div className="page-actions">
          <Link to="/my-problems" className="btn btn-ghost">← 返回错题本</Link>
        </div>
      </div>

      {myWrongProblems.isError && (
        <div className="alert alert-error" role="alert">
          已添加题目读取失败：{redactSensitiveText(myWrongProblems.error.message)}
          <Button size="sm" variant="ghost" onClick={() => void myWrongProblems.refetch()}>重试</Button>
        </div>
      )}
      {addWrongProblem.isError && (
        <div className="alert alert-error" role="alert">添加失败：{redactSensitiveText(addWrongProblem.error.message)}</div>
      )}

      <div className="list-detail-layout">
        {/* 左侧：文档列表 */}
        <Card
          className="list-sidebar"
          title="选择已发布试卷"
          subtitle={documents.data ? `共 ${documentTotal} 份试卷` : undefined}
          footer={documentTotal > 0 && (
            <Pagination
              label="试卷"
              page={visibleDocumentPage}
              size={DOCUMENT_PAGE_SIZE}
              total={documentTotal}
              onPageChange={setDocumentPage}
              disabled={documents.isFetching}
              compact
            />
          )}
        >
          <div className="stack-sm">
            {documents.isLoading && (
              <div className="loading-state" role="status">加载中…</div>
            )}
            {documents.isError && (
              <div className="alert alert-error" role="alert">
                {redactSensitiveText(documents.error.message)}
                <Button size="sm" variant="ghost" onClick={() => void documents.refetch()}>重试</Button>
              </div>
            )}
            {documents.data?.length === 0 && <div className="loading-state">暂无已发布试卷</div>}
            {visibleDocuments.map((doc) => (
              <button
                key={doc.id}
                type="button"
                className="list-option"
                aria-pressed={selectedDoc === doc.id}
                onClick={() => {
                  setSelectedDoc(doc.id)
                  setProblemPage(1)
                }}
              >
                <span className="list-option-title">{doc.source_name || '未命名试卷'}</span>
                <span className="list-option-meta">{doc.problem_count} 道题 · {formatDate(doc.created_at)}</span>
              </button>
            ))}
          </div>
        </Card>

        {/* 右侧：题目列表 */}
        <div className="stack">
          {selectedDoc && (
            <div className="row-wrap row-between">
              <h2 className="card-title">{selectedDocument?.source_name || '试卷题目'}</h2>
              <span className="muted text-sm">
                {problems.isError ? '题目读取失败' : currentProblemData ? `共 ${problemTotal} 道题` : '正在读取题目…'}
              </span>
            </div>
          )}
          {!selectedDoc && (
            <Card>
              <div className="empty">
                <div className="empty-title">请先选择试卷</div>
                <div className="empty-hint">选择一份已发布试卷，然后添加你做错的题目</div>
              </div>
            </Card>
          )}

          {selectedDoc && (problems.isLoading || problems.isPlaceholderData) && (
            <Card>
              <div className="loading-state" role="status">加载中…</div>
            </Card>
          )}

          {selectedDoc && problems.isError && (
            <div className="alert alert-error" role="alert">
              {redactSensitiveText(problems.error.message)}
              <Button size="sm" variant="ghost" onClick={() => void problems.refetch()}>重试</Button>
            </div>
          )}

          {selectedDoc && currentProblemData && !problems.isError && items.length === 0 && (
            <Card>
              <div className="empty">
                <div className="empty-title">该试卷暂无题目</div>
              </div>
            </Card>
          )}

          {selectedDoc && !problems.isError && items.length > 0 && (
            <div className="stack-sm">
              {items.map((problem) => {
                const isAdded = addedProblemIds.has(problem.id)
                const isAdding = addWrongProblem.isPending && addWrongProblem.variables?.problemId === problem.id

                return (
                  <Card key={problem.id}>
                    <div className="row row-start row-wrap">
                      <div className="grow stack-sm">
                        <Link className="problem-title" to={`/problems/${problem.id}`}>
                          {truncate(problem.stem_text || problem.stem_latex || '（暂无题干）', 300)}
                        </Link>
                        <div className="row-wrap">
                          {problem.analysis_status === 'done' && (
                            <span className="status status-success">有解析</span>
                          )}
                          {problem.analysis_status === 'pending' && (
                            <span className="status status-neutral">待分析</span>
                          )}
                        </div>
                      </div>
                      <div>
                        {isAdded ? (
                          <Button size="sm" variant="ghost" disabled>
                            ✓ 已添加
                          </Button>
                        ) : (
                          <Button
                            size="sm"
                            variant="primary"
                            onClick={() => handleAdd(problem.id)}
                            disabled={addWrongProblem.isPending || problems.isFetching || !myWrongProblems.isSuccess}
                          >
                            {isAdding ? '添加中...' : '+ 添加'}
                          </Button>
                        )}
                      </div>
                    </div>
                  </Card>
                )
              })}
            </div>
          )}
          {selectedDoc && currentProblemData && !problems.isError && (
            <Pagination
              label="题目"
              page={responsePage}
              size={responseSize}
              total={problemTotal}
              onPageChange={setProblemPage}
              disabled={problems.isFetching}
            />
          )}
        </div>
      </div>
    </div>
  )
}
