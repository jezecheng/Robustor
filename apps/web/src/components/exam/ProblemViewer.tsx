import type { ProblemOut } from '../../api/queries/problems'
import type { WorkflowProblemOut } from '../../api/queries/workflow'
import { ContentViewer } from './ContentViewer'
import { AnalysisViewer } from './AnalysisViewer'
import { ProtectedImage } from './ProtectedAsset'
import { isWorkflowProblem, problemAnalysis, problemContent, problemTitle, resourcePath } from './model'
import './exam.css'

export type ProblemViewerProps = {
  problem: ProblemOut | WorkflowProblemOut
  showAnalysis?: boolean
  showHeading?: boolean
  showTags?: boolean
}

/** Shared read-only renderer: no edit, tag mutation, generation or raw media URLs. */
export function ProblemViewer({ problem, showAnalysis = true, showHeading = true, showTags = true }: ProblemViewerProps) {
  const workflow = isWorkflowProblem(problem)
  const content = problemContent(problem)
  return <article className="exam-problem" data-problem-id={problem.id}>
    {showHeading && <h3>{problemTitle(problem)}</h3>}
    <ContentViewer content={content} section={problem.section} />
    {!!problem.images?.length && <section className="exam-analysis-block">
      <h4>题干配图</h4>
      {problem.images.map((image) => <ProtectedImage key={image.id}
        path={'image_path' in image ? image.image_path : resourcePath(image.asset_id, image.image_url)}
        alt={image.caption || '题干附图'} caption={image.caption} />)}
    </section>}
    {showAnalysis && <AnalysisViewer analysis={problemAnalysis(problem)} parts={workflow ? content.parts : undefined} meta={workflow ? problem.field_meta : undefined} />}
    {showTags && !!problem.tags?.length && <section className="exam-analysis-block">
      <h4>题目标签（只读）</h4>
      <div className="exam-chips">{problem.tags.map((tag) => <span key={`${tag.type}:${tag.id}`} className="chip chip-static" title={tag.type === 'knowledge' ? '知识点' : '方法'}>{tag.name}</span>)}</div>
    </section>}
  </article>
}
