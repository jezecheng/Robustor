/**
 * 我的错题页面（用户）
 */

import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import {
  useMyWrongProblems,
  useRemoveWrongProblem,
  useReviewWrongProblem,
} from '../api/queries/userProblems'

function formatTime(isoString: string | null) {
  if (!isoString) return '-'
  return new Date(isoString).toLocaleString('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function truncate(text: string, maxLen: number) {
  if (text.length <= maxLen) return text
  return text.slice(0, maxLen) + '...'
}

export default function MyProblems() {
  const wrongProblems = useMyWrongProblems()
  const removeProblem = useRemoveWrongProblem()
  const reviewProblem = useReviewWrongProblem()

  const handleRemove = (id: string) => {
    if (!confirm('确定要从错题本移除这道题吗？')) return
    removeProblem.mutate(id)
  }

  const handleReview = (id: string) => {
    reviewProblem.mutate(id)
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1 className="page-title">📚 我的错题</h1>
          <p className="page-desc">
            共 {wrongProblems.data?.length || 0} 道错题
          </p>
        </div>
        <Link to="/pick-problems">
          <Button variant="primary">+ 添加错题</Button>
        </Link>
      </div>

      {wrongProblems.isLoading && (
        <Card>
          <div style={{ padding: 'var(--space-4)', textAlign: 'center', color: 'var(--fg-3)' }}>
            加载中...
          </div>
        </Card>
      )}

      {wrongProblems.data?.length === 0 && (
        <Card>
          <div className="empty">
            <div className="empty-title">还没有错题</div>
            <div className="empty-hint">
              从<Link to="/pick-problems" style={{ color: 'var(--accent)' }}>题库</Link>中选择你做错的题目添加到错题本
            </div>
          </div>
        </Card>
      )}

      <div className="stack" style={{ gap: 'var(--space-3)' }}>
        {wrongProblems.data?.map((item) => (
          <Card key={item.id}>
            <div style={{ display: 'flex', gap: 'var(--space-3)' }}>
              <div style={{ flex: 1 }}>
                <div style={{ fontSize: 14, marginBottom: 'var(--space-2)' }}>
                  {truncate(item.problem.stem_text || item.problem.stem_latex, 200)}
                </div>
                <div style={{ display: 'flex', gap: 'var(--space-3)', fontSize: 12, color: 'var(--fg-3)' }}>
                  <span>来源：{item.problem.document_name || '未知'}</span>
                  <span>复习：{item.review_count} 次</span>
                  <span>上次复习：{formatTime(item.last_review_at)}</span>
                  <span>添加时间：{formatTime(item.created_at)}</span>
                </div>
                {item.note && (
                  <div
                    style={{
                      marginTop: 'var(--space-2)',
                      padding: 'var(--space-2)',
                      background: 'var(--surface-2)',
                      borderRadius: 'var(--radius-sm)',
                      fontSize: 13,
                      color: 'var(--fg-2)',
                    }}
                  >
                    📝 {item.note}
                  </div>
                )}
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-1)' }}>
                <Link to={`/problems/${item.problem_id}`}>
                  <Button size="sm" variant="secondary">
                    查看详情
                  </Button>
                </Link>
                <Button size="sm" variant="ghost" onClick={() => handleReview(item.id)}>
                  标记复习
                </Button>
                <Button size="sm" variant="ghost" onClick={() => handleRemove(item.id)}>
                  移除
                </Button>
              </div>
            </div>
          </Card>
        ))}
      </div>
    </div>
  )
}
