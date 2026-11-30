/**
 * 指定错题模式 API hooks V2
 * 
 * V2: 纯文字提取 + 用户手动配图
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiFetch, API_BASE } from '../client'
import type { JobStatus } from '../../types/job'

/** 提取的题目（V2：纯文字，无 bbox） */
export interface ExtractedProblem {
  page: number
  number: string
  section: string
  stem: string  // 完整题干 LaTeX
  has_figure: boolean
  figure_desc: string | null
}

/** 任务详情 */
export interface SelectiveJobDetail {
  type?: 'extract' | 'locate' | 'import' | 'analyze'
  source_name?: string
  page_count?: number
  problem_count?: number
  page_images?: string[]
  problems?: ExtractedProblem[]  // V2 用这个
  errors?: string[]
  // import 结果
  document_id?: string
  imported_count?: number
  analysis_count?: number
  tags_matched?: number
  selected_count?: number
  // token 统计
  token_input?: number
  token_output?: number
  // analyze 类型
  total_problems?: number
  completed_problems?: number
}

/** 任务响应 */
export interface SelectiveJobResponse {
  id: string
  type: 'extract' | 'locate' | 'import' | 'analyze'
  source_name: string
  status: JobStatus
  stage: string
  progress: number
  error: string | null
  detail: SelectiveJobDetail
  created_at: string
  updated_at: string
  // token 统计（从数据库直接返回）
  token_input?: number
  token_output?: number
  job_kind?: string
}

/** 提取结果（供组件使用） */
export interface ExtractResult {
  page_images: string[]
  problems: ExtractedProblem[]
  source_name: string
}

/** 创建提取任务（V2） */
export function useExtractProblems() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (params: { file: File }) => {
      const formData = new FormData()
      formData.append('file', params.file)
      // 不再传递 subject，后端自动识别

      const response = await fetch(`${API_BASE}/exam/extract`, {
        method: 'POST',
        body: formData,
      })

      if (!response.ok) {
        const data = await response.json().catch(() => ({}))
        throw new Error(data.detail || `HTTP ${response.status}`)
      }

      return response.json() as Promise<{ job_id: string; source_name: string; status: string }>
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['selective-jobs'] })
    },
  })
}

/** 获取指定错题任务列表 */
export function useSelectiveJobs() {
  return useQuery({
    queryKey: ['selective-jobs'],
    queryFn: () => apiFetch<SelectiveJobResponse[]>('/exam/selective/jobs'),
    refetchInterval: 3000,
  })
}

/** 获取单个任务详情 */
export function useSelectiveJob(jobId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: ['selective-job', jobId],
    queryFn: () => apiFetch<SelectiveJobResponse>(`/exam/selective/jobs/${jobId}`),
    enabled: Boolean(jobId) && enabled,
    refetchInterval: (query) => {
      const data = query.state.data
      if (data?.status === 'done' || data?.status === 'failed' || data?.status === 'cancelled') {
        return false
      }
      return 1500
    },
  })
}

/** 从任务详情提取结果 */
export function extractResult(job: SelectiveJobResponse | undefined): ExtractResult | null {
  if (!job) return null
  if (job.status !== 'done') return null
  if (!job.detail?.problems || !job.detail?.page_images) return null
  
  return {
    page_images: job.detail.page_images,
    problems: job.detail.problems,
    source_name: job.source_name,
  }
}

/** 上传配图 */
export function useUploadFigure() {
  return useMutation({
    mutationFn: async (params: {
      jobId: string
      problemNumber: string
      imageBlob: Blob
    }) => {
      const formData = new FormData()
      formData.append('problem_number', params.problemNumber)
      formData.append('figure', params.imageBlob, 'figure.png')

      const response = await fetch(`${API_BASE}/exam/selective/jobs/${params.jobId}/figures`, {
        method: 'POST',
        body: formData,
      })

      if (!response.ok) {
        const data = await response.json().catch(() => ({}))
        throw new Error(data.detail || `HTTP ${response.status}`)
      }

      return response.json() as Promise<{
        success: boolean
        problem_number: string
        figure_path: string
        filename: string
      }>
    },
  })
}

/** 删除配图 */
export function useDeleteFigure() {
  return useMutation({
    mutationFn: async (params: { jobId: string; filename: string }) => {
      return apiFetch(`/exam/selective/jobs/${params.jobId}/figures/${params.filename}`, {
        method: 'DELETE',
      })
    },
  })
}

/** 导入选中题目（带配图） */
export function useImportSelected() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (params: {
      job_id: string
      selected_numbers: string[]
      figures?: Record<string, string[]>  // 题号 -> 配图路径数组
      with_analysis?: boolean
    }) => {
      return apiFetch<{ job_id: string; source_name: string; status: string }>('/exam/import-selected', {
        method: 'POST',
        body: JSON.stringify({
          job_id: params.job_id,
          selected_numbers: params.selected_numbers,
          figures: params.figures || {},
          with_analysis: params.with_analysis ?? true,
        }),
      })
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['selective-jobs'] })
    },
  })
}

/** 取消任务 */
export function useCancelSelectiveJob() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (jobId: string) =>
      apiFetch<{ success: boolean; job: SelectiveJobResponse }>(
        `/exam/selective/jobs/${jobId}/cancel`,
        { method: 'POST' }
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['selective-jobs'] })
    },
  })
}

// ============ 兼容旧版 V1 API ============

/** 创建定位任务（V1 兼容） */
export function useLocateProblems() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (params: { file: File; subject?: string }) => {
      const formData = new FormData()
      formData.append('file', params.file)
      formData.append('subject', params.subject || 'math')

      const response = await fetch(`${API_BASE}/exam/locate`, {
        method: 'POST',
        body: formData,
      })

      if (!response.ok) {
        const data = await response.json().catch(() => ({}))
        throw new Error(data.detail || `HTTP ${response.status}`)
      }

      return response.json() as Promise<{ job_id: string; source_name: string; status: string }>
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['selective-jobs'] })
    },
  })
}

/** 子任务类型 */
export interface JobChild {
  id: string
  status: string
  progress: number
  error: string | null
  token_input: number
  token_output: number
  problem_id: string
  problem_stem: string
  created_at: string
  updated_at: string
}

/** 获取子任务列表 */
export function useJobChildren(jobId: string | undefined) {
  return useQuery({
    queryKey: ['job-children', jobId],
    queryFn: () => apiFetch<JobChild[]>(`/exam/jobs/${jobId}/children`),
    enabled: Boolean(jobId),
    refetchInterval: (query) => {
      const data = query.state.data
      if (!data || data.length === 0) return false
      const allDone = data.every(c => c.status === 'done' || c.status === 'failed')
      return allDone ? false : 2000
    },
  })
}

// 重新导出类型
export type { JobStatus }
