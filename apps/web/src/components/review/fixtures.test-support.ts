import type { ProblemOut } from '../../api/queries/problems'
import type { AnalysisPayloadOut, WorkflowDocumentOut, WorkflowProblemOut } from '../../api/queries/workflow'
import { emptyAnalysis, emptyContent } from '../exam/model'

/** Test-only DTO fixtures. Production never imports or falls back to this file. */
export function fixtureAnalysis(patch: Partial<AnalysisPayloadOut> = {}): AnalysisPayloadOut {
  return { ...emptyAnalysis(), answer: '原答案', steps: [{ step: 1, content: '原步骤', reason: '原依据', legacy_step_note: 'preserve' }],
    thinking: { key_conditions: ['条件'], problem_type: '方程', method: '代入', breakthrough: '化简', compat_thinking: 'preserve' },
    knowledge: { direct: ['方程'], prerequisites: ['有理数'], compat_knowledge: 'preserve' }, methods: ['代入法'],
    mistakes: [{ error: '漏解', reason: '未检验', legacy_mistake_note: 'preserve' }], difficulty: { level: 'medium', reason: '多步', compat_difficulty: 'preserve' }, confidence: .8,
    compat_root: { keep: true }, ...patch }
}

export function fixtureProblem(patch: Partial<WorkflowProblemOut> = {}): WorkflowProblemOut {
  return {
    id: 'problem-one', document_id: 'document-one', subject: 'math', section: '一、解答题', number: '7', source_key: 'source-one', order_index: 0,
    publication_status: 'draft', revision: 5, content_revision: 3, confirmed_content_revision: 3,
    content: { ...emptyContent(), stem: '求解 $x+1=2$。', compat_content: { keep: true } }, analysis: fixtureAnalysis(), field_meta: {}, images: [], reference_answer: '原答案',
    tags: [{ id: 'tag-one', type: 'knowledge', name: '方程', source: 'ai', weight: 1 }], content_confirmed: true, answer_complete: true,
    verification_status: 'not_requested', verification: null,
    capabilities: { can_edit: true, can_confirm_content: true, can_generate: true, can_publish: false, can_withdraw: false, can_manage_images: true },
    deleted_at: null, deleted_by: null, merged_into_id: null, created_at: '2026-12-01T17:00:00Z', updated_at: null, ...patch,
  }
}

export function fixtureMultipart(patch: Partial<WorkflowProblemOut> = {}): WorkflowProblemOut {
  return fixtureProblem({
    content: { ...emptyContent(), stem: 'Read the passage.', text_mode: 'plain', title: 'The Story', letter: 'A', parts: [
      { part_id: 'part-a', number: '1', stem: 'First __1__', options: ['A. one', 'B. two'], title: null, compat_part: 'preserve-a' },
      { part_id: 'part-b', number: '1', stem: 'Second __2__', options: ['A. three', 'B. four'], title: null, compat_part: 'preserve-b' },
    ] },
    analysis: fixtureAnalysis({ parts: [
      { ...fixtureAnalysis(), part_id: 'part-b', number: '1', answer: 'B', compat_part_analysis: 'preserve-b' },
      { ...fixtureAnalysis(), part_id: 'part-a', number: '1', answer: 'A', compat_part_analysis: 'preserve-a' },
    ] }), subject: 'english', ...patch,
  })
}

export function fixtureDocument(patch: Partial<WorkflowDocumentOut> = {}): WorkflowDocumentOut {
  return {
    id: 'document-one', subject: 'math', source_name: '测试试卷.pdf', page_count: 1, publication_status: 'draft', revision: 9, created_by: 'teacher-one',
    created_at: '2026-12-01T17:00:00Z', updated_at: null, published_at: null, withdrawn_at: null, import_mode: 'full', source_ingest_job_id: 'ingest-one',
    original_file_asset_id: null, original_file_url: null, extraction_ready: true,
    counts: { problem_count: 1, confirmed_content_count: 1, answer_complete_count: 1, active_task_count: 0, deleted_problem_count: 0 },
    capabilities: { can_edit: true, can_confirm_content: true, can_generate: true, can_publish: true, can_withdraw: false, can_manage_images: true }, publish_blockers: [], warnings: [],
    pages: [], problems: { items: [fixtureProblem()], total: 1, page: 1, size: 30 }, ...patch,
  }
}

export function fixtureLegacyProblem(patch: Partial<ProblemOut> = {}): ProblemOut {
  return { id: 'problem-one', document_id: 'document-one', subject: 'math', section: '一、解答题', number: '7', stem_latex: '求解 $x+1=2$。', stem_text: '', status: 'confirmed',
    created_at: '2026-12-01T17:00:00Z', analysis_status: 'done', analysis_source: 'manual', images: [], marks: [],
    solutions: [{ id: 'solution-one', problem_id: 'problem-one', kind: 'analysis', latex: JSON.stringify(fixtureAnalysis()), confidence: .8, ink_role: 'print' }],
    tags: [{ id: 'tag-one', type: 'knowledge', name: '方程', source: 'ai', weight: 1 }], ...patch }
}
