/**
 * 统一任务类型定义
 * 被 exam.ts, selective.ts, Jobs.tsx 共同引用
 */

/** 任务状态 */
export type JobStatus = 'queued' | 'running' | 'review' | 'done' | 'failed' | 'cancelled'

/** 基础任务接口 */
export interface BaseJob {
  id: string
  status: JobStatus
  stage: string
  progress: number
  error: string | null
  created_at: string
  updated_at: string
}

/** 试卷导入任务 */
export interface ExamJob extends BaseJob {
  type: 'exam'
  document_id: string
  source_name: string
  paper_pages: number
  answer_pages: number
  files: Array<{
    name: string
    kind: 'paper' | 'answer' | null
    confidence?: number
    pages?: number
  }>
}

/** 定位到的题目 */
export interface LocatedProblem {
  page: number
  number: string
  section: string
  bbox: [number, number, number, number]
  has_figure: boolean
  brief: string
}

/** 指定错题任务详情 */
export interface SelectiveJobDetail {
  type?: 'locate' | 'extract' | 'import' | 'analyze'
  source_name?: string
  // locate 结果
  page_count?: number
  problem_count?: number
  page_images?: string[]
  problems?: LocatedProblem[]
  errors?: string[]
  // import 结果
  document_id?: string
  imported_count?: number
  analysis_count?: number
  tags_matched?: number
  selected_count?: number
}

/** 指定错题任务 */
export interface SelectiveJob extends BaseJob {
  type: 'selective'
  source_name: string
  detail: SelectiveJobDetail
}

/** 统一任务类型 */
export type UnifiedJob = 
  | (ExamJob & { selective_type?: never; problem_count?: never; imported_count?: never })
  | (Omit<SelectiveJob, 'type'> & { 
      type: 'selective'
      selective_type?: 'locate' | 'extract' | 'import' | 'analyze'
      document_id?: string
      paper_pages?: never
      answer_pages?: never
      problem_count?: number
      imported_count?: number
    })
