/**
 * 我的错题页面（用户）
 */

import { Link } from 'react-router-dom'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { redactSensitiveText } from '../api/client'
import { formatDateTime } from '../utils/time'
import {
  useMyWrongProblems,
  useRemoveWrongProblem,
  useReviewWrongProblem,
} from '../api/queries/userProblems'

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
          <h1 className="page-title">我的错题</h1>
          <p className="page-desc">
            {wrongProblems.data ? `共 ${wrongProblems.data.length} 道错题 · 时间 GMT+8` : '记录错题与复习进度'}
          </p>
        </div>
        <div className="page-actions">
          <Link to="/pick-problems" className="btn btn-primary">+ 添加错题</Link>
        </div>
      </div>

      {wrongProblems.isLoading && (
        <Card>
          <div className="loading-state" role="status">加载中…</div>
        </Card>
      )}

      {wrongProblems.isError && (
        <div className="alert alert-error" role="alert">
          {redactSensitiveText(wrongProblems.error.message)}
          <Button size="sm" variant="ghost" onClick={() => void wrongProblems.refetch()}>重试</Button>
        </div>
      )}

      {(removeProblem.error || reviewProblem.error) && (
        <div className="alert alert-error" role="alert">
          {redactSensitiveText((removeProblem.error || reviewProblem.error)!.message)}
        </div>
      )}

      {wrongProblems.data?.length === 0 && (
        <Card>
          <div className="empty">
            <div className="empty-title">还没有错题</div>
            <div className="empty-hint">
              从<Link to="/pick-problems">已发布题库</Link>中选择你做错的题目添加到错题本
            </div>
          </div>
        </Card>
      )}

      <div className="stack">
        {wrongProblems.data?.map((item) => (
          <Card key={item.id}>
            <div className="row row-start row-wrap">
              <div className="grow stack-sm">
                <div className="problem-title">
                  {truncate(item.problem.stem_text || item.problem.stem_latex, 200)}
                </div>
                <div className="problem-meta">
                  <span>来源：{item.problem.document_name || '未知'}</span>
                  <span>复习：{item.review_count} 次</span>
                  <span>上次复习：{formatDateTime(item.last_review_at)}</span>
                  <span>添加时间：{formatDateTime(item.created_at)}</span>
                </div>
                {item.note && (
                  <div className="problem-note">
                    📝 {item.note}
                  </div>
                )}
              </div>
              <div className="problem-actions">
                <Link to={`/problems/${item.problem_id}`} className="btn btn-sm btn-secondary">查看详情</Link>
                <Button size="sm" variant="ghost" onClick={() => handleReview(item.id)} disabled={reviewProblem.isPending}>
                  标记复习
                </Button>
                <Button size="sm" variant="ghost" onClick={() => handleRemove(item.id)} disabled={removeProblem.isPending}>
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
