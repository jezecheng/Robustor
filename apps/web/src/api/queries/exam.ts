import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiFetch } from '../client'

export type ExamFileRole = {
  name: string
  kind: 'paper' | 'answer' | null
  confidence?: number
  pages?: number
}

export type ExamImportResult = {
  document_id: string
  job_id: string
  files: Pick<ExamFileRole, 'name'>[]
}

export type ExamJobItem = {
  id: string
  document_id: string
  source_name: string
  status: 'queued' | 'running' | 'done' | 'failed' | 'cancelled'
  stage: string
  progress: number
  error: string | null
  paper_pages: number
  answer_pages: number
  files: ExamFileRole[]
  created_at: string
  updated_at: string
}

export type ExamLogLine = {
  seq: number
  level: string
  message: string
  created_at: string
}

export type ExamImportInput = {
  files: File[]
  subject: string
  skipSolutions: boolean
}

function importExam(input: ExamImportInput) {
  const form = new FormData()
  for (const file of input.files) form.append('files', file)
  form.append('subject', input.subject)
  form.append('skip_solutions', String(input.skipSolutions))
  return apiFetch<ExamImportResult>('/exam/import', { method: 'POST', body: form })
}

export function useImportExam() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: importExam,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['documents'] })
      void queryClient.invalidateQueries({ queryKey: ['exam-jobs'] })
    },
  })
}

/** 最近任务列表：页面离开后回来仍能看到正在跑/已完成的导入任务。 */
export function useExamJobs() {
  return useQuery({
    queryKey: ['exam-jobs'],
    queryFn: () => apiFetch<ExamJobItem[]>('/exam/jobs'),
    refetchInterval: (query) =>
      query.state.data?.some((job) => job.status === 'queued' || job.status === 'running')
        ? 1000
        : 5000,
    refetchIntervalInBackground: true,
  })
}

/** 任务日志：任务未结束时每 1.5s 刷新一次，结束后停止轮询。 */
export function useExamJobLogs(jobId: string | undefined, active: boolean) {
  return useQuery({
    queryKey: ['exam-job-logs', jobId],
    queryFn: () => apiFetch<{ logs: ExamLogLine[] }>(`/exam/jobs/${jobId}/logs`),
    enabled: Boolean(jobId),
    refetchInterval: active ? 1500 : false,
  })
}

/** 取消任务 */
export function useCancelExamJob() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (jobId: string) =>
      apiFetch<{ success: boolean; job: ExamJobItem; message: string }>(
        `/exam/jobs/${jobId}/cancel`,
        { method: 'POST' }
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['exam-jobs'] })
    },
  })
}

/** 队列状态 */
export type QueueStatus = {
  queue_size: number
  worker_alive: boolean
  cancelled_count: number
  exam_worker_alive?: boolean
  ingest_worker_alive?: boolean
  selective_worker_alive?: boolean
}

export function useQueueStatus() {
  return useQuery({
    queryKey: ['exam-queue-status'],
    queryFn: () => apiFetch<QueueStatus>('/exam/queue/status'),
    refetchInterval: 2000,
    refetchIntervalInBackground: true,
  })
}
