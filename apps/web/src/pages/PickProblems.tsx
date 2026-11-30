/**
 * 从题库选题页面（用户）
 */

import { useState, useMemo } from 'react'
import { Link } from 'react-router-dom'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { Chip } from '../ui/Chip'
import { useAddWrongProblem, useMyWrongProblems } from '../api/queries/userProblems'
import { apiFetch } from '../api/client'
import { useQuery } from '@tanstack/react-query'

interface ProblemItem {
  id: string
  stem_text: string
  stem_latex: string
  subject: string
  document_id: string
  document_name: string
  analysis_status: string
  created_at: string
}

interface DocumentItem {
  id: string
  source_name: string
  subject: string
  page_count: number
  problem_count: number
  created_at: string
}

function truncate(text: string, maxLen: number) {
  if (text.length <= maxLen) return text
  return text.slice(0, maxLen) + '...'
}

function formatTime(isoString: string) {
  return new Date(isoString).toLocaleString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: '2-digit',
    day: '2-digit',
  })
}

export default function PickProblems() {
  const [selectedDoc, setSelectedDoc] = useState<string | null>(null)
  const [addingId, setAddingId] = useState<string | null>(null)

  const addWrongProblem = useAddWrongProblem()
  const myWrongProblems = useMyWrongProblems()

  // 获取文档列表
  const documents = useQuery({
    queryKey: ['documents-for-pick'],
    queryFn: () => apiFetch<DocumentItem[]>('/api/documents'),
  })

  // 获取选中文档的题目
  const problems = useQuery({
    queryKey: ['problems-for-pick', selectedDoc],
    queryFn: () => apiFetch<ProblemItem[]>(`/api/problems?document_id=${selectedDoc}`),
    enabled: !!selectedDoc,
  })

  // 已添加的题目 ID 集合
  const addedProblemIds = useMemo(() => {
    return new Set(myWrongProblems.data?.map((p) => p.problem_id) || [])
  }, [myWrongProblems.data])

  const handleAdd = (problemId: string) => {
    setAddingId(problemId)
    addWrongProblem.mutate(
      { problemId },
      {
        onSettled: () => setAddingId(null),
      }
    )
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1 className="page-title">📖 从题库选题</h1>
          <p className="page-desc">选择你做错的题目添加到错题本</p>
        </div>
        <Link to="/my-problems">
          <Button variant="ghost">← 返回错题本</Button>
        </Link>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: '280px 1fr', gap: 'var(--space-4)' }}>
        {/* 左侧：文档列表 */}
        <Card title="选择试卷">
          <div className="stack" style={{ gap: 'var(--space-2)' }}>
            {documents.isLoading && (
              <div style={{ padding: 'var(--space-2)', color: 'var(--fg-3)', fontSize: 13 }}>
                加载中...
              </div>
            )}
            {documents.data?.length === 0 && (
              <div style={{ padding: 'var(--space-2)', color: 'var(--fg-3)', fontSize: 13 }}>
                暂无试卷
              </div>
            )}
            {documents.data?.map((doc) => (
              <div
                key={doc.id}
                onClick={() => setSelectedDoc(doc.id)}
                style={{
                  padding: 'var(--space-2)',
                  borderRadius: 'var(--radius-sm)',
                  cursor: 'pointer',
                  background: selectedDoc === doc.id ? 'var(--accent-soft)' : 'transparent',
                  border: selectedDoc === doc.id ? '1px solid var(--accent)' : '1px solid transparent',
                }}
              >
                <div style={{ fontSize: 13, fontWeight: 500, marginBottom: 2 }}>
                  {doc.source_name}
                </div>
                <div style={{ fontSize: 11, color: 'var(--fg-3)' }}>
                  {doc.problem_count} 道题 · {formatTime(doc.created_at)}
                </div>
              </div>
            ))}
          </div>
        </Card>

        {/* 右侧：题目列表 */}
        <div>
          {!selectedDoc && (
            <Card>
              <div className="empty">
                <div className="empty-title">请先选择试卷</div>
                <div className="empty-hint">从左侧选择一份试卷，然后选择你做错的题目</div>
              </div>
            </Card>
          )}

          {selectedDoc && problems.isLoading && (
            <Card>
              <div style={{ padding: 'var(--space-4)', textAlign: 'center', color: 'var(--fg-3)' }}>
                加载中...
              </div>
            </Card>
          )}

          {selectedDoc && problems.data?.length === 0 && (
            <Card>
              <div className="empty">
                <div className="empty-title">该试卷暂无题目</div>
              </div>
            </Card>
          )}

          {selectedDoc && problems.data && problems.data.length > 0 && (
            <div className="stack" style={{ gap: 'var(--space-2)' }}>
              {problems.data.map((problem) => {
                const isAdded = addedProblemIds.has(problem.id)
                const isAdding = addingId === problem.id

                return (
                  <Card key={problem.id}>
                    <div style={{ display: 'flex', gap: 'var(--space-3)', alignItems: 'flex-start' }}>
                      <div style={{ flex: 1 }}>
                        <div style={{ fontSize: 14, marginBottom: 'var(--space-1)' }}>
                          {truncate(problem.stem_text || problem.stem_latex, 300)}
                        </div>
                        <div style={{ display: 'flex', gap: 'var(--space-2)', alignItems: 'center' }}>
                          {problem.analysis_status === 'done' && (
                            <Chip active>有解析</Chip>
                          )}
                          {problem.analysis_status === 'pending' && (
                            <Chip>待分析</Chip>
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
                            disabled={isAdding}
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
        </div>
      </div>
    </div>
  )
}
