import { Link, useParams } from 'react-router-dom'
import { ApiError } from '../api/client'
import { useProblem } from '../api/queries/problems'
import type { ProblemOut, Verdict } from '../api/queries/problems'
import { useProblemPath } from '../api/queries/taxonomy'
import { Card } from '../ui/Card'
import Latex from '../components/common/Latex'
import { AnalysisViewer } from '../components/exam/AnalysisViewer'
import { ProblemViewer } from '../components/exam/ProblemViewer'
import { examSubjectLabel, legacyAnalysis } from '../components/exam/model'
import { formatDateTime } from '../utils/time'
import '../components/review/review.css'

const VERDICT_LABEL: Record<Verdict, string> = { right: '判定：对', wrong: '判定：错', partial: '判定：部分对', unknown: '判定：未知' }

function StudentSolutions({ problem, kind }: { problem: ProblemOut; kind: 'student' | 'correction' }) {
  const items = problem.solutions?.filter((solution) => solution.kind === kind) ?? []
  if (!items.length) return <span className="muted">{kind === 'student' ? '没有识别到学生解法' : '没有识别到订正'}</span>
  return <div className="exam-analysis">{items.map((solution) => <div key={solution.id}><Latex value={solution.latex} mixed block /><span className="wb-hint">置信度 {solution.confidence.toFixed(2)}</span></div>)}</div>
}

/** Student-safe detail: global content, labels and legacy global review schedules are read-only. */
export default function ProblemDetail() {
  const { problemId } = useParams<{ problemId: string }>()
  const problemQuery = useProblem(problemId)
  const taxonomy = useProblemPath(problemId)
  const problem = problemQuery.data
  if (!problemId) return <div className="page empty"><h3>缺少题目 ID</h3><Link to="/my-problems">返回我的错题</Link></div>
  if (problemQuery.isLoading) return <div className="page empty" role="status">读取题目中…</div>
  if (!problem || problemQuery.error) {
    const unavailable = problemQuery.error instanceof ApiError && problemQuery.error.status === 404
    return <div className="page empty" role="alert"><h3>{unavailable ? '原题暂时不可查看' : '详情读取失败'}</h3><p>{unavailable ? '题目可能暂时下架；已有错题关联与笔记保留，不展示正在修改的草稿。' : problemQuery.error?.message}</p><Link to="/my-problems">返回我的错题</Link></div>
  }
  const verdict = problem.marks?.[0]?.verdict ?? 'unknown'
  return <div className="page wb-student-detail">
    <div className="page-head"><div><h1 className="page-title">题目详情</h1><p className="page-desc">{examSubjectLabel(problem.subject)} · 只读详情 · {formatDateTime(problem.created_at)}（GMT+8）</p></div><Link to="/my-problems" className="btn btn-ghost">返回我的错题</Link></div>
    <div className="wb-student-grid"><Card title="题干"><ProblemViewer problem={problem} showAnalysis={false} showHeading={false} showTags={false} /></Card>
      <Card title="学生错解" subtitle={VERDICT_LABEL[verdict]}><StudentSolutions problem={problem} kind="student" /></Card>
      <Card title="订正"><StudentSolutions problem={problem} kind="correction" /></Card>
    </div>
    <Card title="答案与结构化解析" subtitle="规范答案与小问解析；不会把 JSON 原文交给公式渲染器"><AnalysisViewer analysis={legacyAnalysis(problem)} /></Card>
    <div className="wb-student-grid"><Card title="题目标签" subtitle="全局知识点与方法标签只读；个人笔记请在我的错题中管理">
      <div className="exam-chips">{problem.tags?.map((tag) => <span key={`${tag.type}:${tag.id}`} className="chip chip-static" title={tag.type === 'knowledge' ? '知识点' : '方法'}>{tag.name}</span>)}</div>
      {!problem.tags?.length && <span className="muted">暂无题目标签</span>}
    </Card>
      <Card title="前置知识" subtitle="只读先修关系，不提供无权限的词表编辑链接">
        {taxonomy.isLoading && <span className="muted">读取中…</span>}
        <div className="exam-chips">{taxonomy.data?.prerequisites?.map((topic) => <span className="chip chip-static" key={topic.id}>{topic.name}</span>)}</div>
        {!taxonomy.isLoading && !taxonomy.data?.prerequisites?.length && <span className="muted">暂无可展示的先修关系</span>}
      </Card>
      <Card title="个人复习与笔记" subtitle="在个人错题关联上操作，不修改全局题库或排期">
        <p className="muted">从“我的错题”记录个人复习、维护笔记或移除自己的关联。原题内容与标签始终只读。</p>
        <Link className="btn btn-secondary" to="/my-problems">管理我的错题与复习</Link>
      </Card>
    </div>
  </div>
}
