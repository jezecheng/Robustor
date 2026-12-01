/**
 * 统一导入 API hooks
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiFetch, ApiError, API_BASE } from '../client'

// ==================== Types ====================

export type IngestMode = 'full' | 'wrong'

export interface IngestResponse {
  job_id: string
  source_name: string
  status: string
}

export interface IngestPreviewProblem {
  page: number
  number: string
  section: string
  stem: string
  letter?: string | null
  title?: string | null
  sub_questions?: Array<{
    number: string
    stem: string
    options?: string[]
  }>
  has_figure: boolean
  figure_desc: string | null
}

export interface IngestPreviewResponse {
  job_id: string
  source_name: string
  subject: string
  page_count: number
  page_images: string[]
  problems: IngestPreviewProblem[]
  errors: string[]
}

export interface IngestConfirmProblem {
  page: number
  number: string
  section: string
  stem: string
  letter?: string | null
  title?: string | null
  sub_questions?: Array<{
    number: string
    stem: string
    options?: string[]
  }>
  has_figure?: boolean
  figure_desc?: string | null
}

export interface IngestConfirmRequest {
  problems: IngestConfirmProblem[]
  figures: Record<string, string[]>
  absorbed_numbers: string[]
  selected_as_wrong?: string[]
}

export interface IngestConfirmResponse {
  job_id: string
  document_id: string
  imported_count: number
  analysis_job_id: string | null
}

export interface IngestJobBrief {
  id: string
  kind: string
  status: string
  stage: string
  progress: number
  source_name: string
  created_at: string
  updated_at: string
  error: string | null
}

export interface IngestJobDetail extends IngestJobBrief {
  document_id: string | null
  page_count: number
  problem_count: number
  token_input: number
  token_output: number
  children_summary: {
    total: number
    done: number
    failed: number
  } | null
}

export interface IngestLogLine {
  seq: number
  level: string
  message: string
  created_at: string
}

// ==================== Hooks ====================

/** 上传文件并创建导入任务 */
export function useIngest() {
  const queryClient = useQueryClient()
  return useMutation<IngestResponse, ApiError, { file: File; mode?: IngestMode; subject?: string }>({
    mutationFn: async ({ file, mode = 'full', subject }) => {
      const formData = new FormData()
      formData.append('file', file)
      formData.append('mode', mode)
      if (subject) formData.append('subject', subject)

      const response = await fetch(`${API_BASE}/exam/ingest`, {
        method: 'POST',
        body: formData,
      })

      if (!response.ok) {
        const data = await response.json().catch(() => ({}))
        throw new ApiError(data.detail || `HTTP ${response.status}`, response.status)
      }

      return response.json() as Promise<IngestResponse>
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['ingest-jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['exam-queue-status'] })
    },
  })
}

/** 获取任务列表 */
export function useIngestJobs(limit = 20) {
  return useQuery<IngestJobBrief[], ApiError>({
    queryKey: ['ingest-jobs', limit],
    queryFn: () => apiFetch<IngestJobBrief[]>(`/exam/ingest/jobs?limit=${limit}`),
    refetchInterval: (query) =>
      query.state.data?.some((job) => job.status === 'queued' || job.status === 'running')
        ? 1000
        : 5000,
    refetchIntervalInBackground: true,
  })
}

/** 获取任务详情（轮询） */
export function useIngestJob(jobId: string | undefined, enabled = true) {
  const isActive = (status?: string) => status === 'queued' || status === 'running'
  return useQuery<IngestJobDetail, ApiError>({
    queryKey: ['ingest-job', jobId],
    queryFn: () => apiFetch<IngestJobDetail>(`/exam/ingest/jobs/${jobId}`),
    enabled: enabled && Boolean(jobId),
    refetchInterval: (query) => isActive(query.state.data?.status) ? 1000 : false,
  })
}

/** 获取校对预览 */
export function useIngestPreview(jobId: string | undefined) {
  return useQuery<IngestPreviewResponse, ApiError>({
    queryKey: ['ingest-preview', jobId],
    queryFn: () => apiFetch<IngestPreviewResponse>(`/exam/ingest/jobs/${jobId}/preview`),
    enabled: Boolean(jobId),
    staleTime: Infinity,  // 预览数据不自动刷新
  })
}

/** 确认入库 */
export function useIngestConfirm() {
  const queryClient = useQueryClient()
  return useMutation<IngestConfirmResponse, ApiError, { jobId: string; request: IngestConfirmRequest }>({
    mutationFn: ({ jobId, request }) =>
      apiFetch<IngestConfirmResponse>(`/exam/ingest/jobs/${jobId}/confirm`, {
        method: 'POST',
        body: JSON.stringify(request),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['ingest-jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['problems'] })
    },
  })
}

/** 取消任务 */
export function useIngestCancel() {
  const queryClient = useQueryClient()
  return useMutation<{ success: boolean }, ApiError, string>({
    mutationFn: (jobId) =>
      apiFetch<{ success: boolean }>(`/exam/ingest/jobs/${jobId}/cancel`, { method: 'POST' }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['ingest-jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['exam-queue-status'] })
    },
  })
}

/** 删除任务 */
export function useIngestDelete() {
  const queryClient = useQueryClient()
  return useMutation<{ deleted: object }, ApiError, { jobId: string; cascade?: boolean }>({
    mutationFn: ({ jobId, cascade = false }) =>
      apiFetch<{ deleted: object }>(`/exam/ingest/jobs/${jobId}?cascade=${cascade}`, {
        method: 'DELETE',
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['ingest-jobs'] })
      void queryClient.invalidateQueries({ queryKey: ['exam-queue-status'] })
    },
  })
}

/** 获取任务日志（增量） */
export function useIngestLogs(jobId: string | undefined, enabled = true) {
  return useQuery<{ logs: IngestLogLine[] }, ApiError>({
    queryKey: ['ingest-logs', jobId],
    queryFn: () => apiFetch<{ logs: IngestLogLine[] }>(`/exam/ingest/jobs/${jobId}/logs`),
    enabled: enabled && Boolean(jobId),
    refetchInterval: enabled ? 1000 : false,
  })
}

/** 获取子任务列表 */
export function useIngestChildren(jobId: string | undefined) {
  return useQuery<IngestJobBrief[], ApiError>({
    queryKey: ['ingest-children', jobId],
    queryFn: () => apiFetch<IngestJobBrief[]>(`/exam/ingest/jobs/${jobId}/children`),
    enabled: Boolean(jobId),
    refetchInterval: 3000,
  })
}

// ==================== Helper ====================

/** 从任务详情中提取预览数据（兼容旧格式） */
export function extractPreviewFromJob(job: IngestJobDetail | null): IngestPreviewResponse | null {
  if (!job || job.status !== 'review') return null
  // 从 detail_json 中解析，具体实现取决于后端返回格式
  return null  // TODO: 实现
}

// 兼容旧类型名（供 ProblemExtractor 等组件使用）
export type ExtractedProblem = IngestPreviewProblem

// 重新导出类型
export type { ApiError }
