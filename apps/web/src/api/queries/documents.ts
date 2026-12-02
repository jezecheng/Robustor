import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiFetch, apiFetchBlob, downloadApiFile, patchJSON, postJSON } from '../client'
import type { components } from '../types'

export type DocumentListItem = components['schemas']['DocumentListItem']
export type DocumentOut = components['schemas']['DocumentOut']
export type DocumentCreated = components['schemas']['DocumentCreated']
export type JobOut = components['schemas']['JobOut']
export type AnalyzeDocumentOut = components['schemas']['AnalyzeDocumentOut']

export function useDocuments() {
  return useQuery({
    queryKey: ['documents'],
    queryFn: () => apiFetch<DocumentListItem[]>('/documents'),
  })
}

export function useDocument(documentId: string | undefined) {
  return useQuery({
    queryKey: ['document', documentId],
    queryFn: () => apiFetch<DocumentOut>(`/documents/${documentId}`),
    enabled: Boolean(documentId),
  })
}

/** 旧任务入口兼容；V3 和 legacy 终态均停止轮询，不把 review 当作发布。 */
export function useJob(jobId: string | undefined, pollMs = 1000) {
  return useQuery({
    queryKey: ['job', jobId],
    queryFn: ({ signal }) => apiFetch<JobOut>(`/jobs/${jobId}`, { signal }),
    enabled: Boolean(jobId),
    retry: false,
    refetchInterval: (query) => {
      if (query.state.error) return false
      const job = query.state.data
      if (!job) return pollMs
      return ['done', 'review', 'succeeded', 'partial_failed', 'failed', 'cancelled', 'interrupted'].includes(job.status) ? false : pollMs
    },
    refetchIntervalInBackground: false,
  })
}

export function useUploadDocuments() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ files, subject }: { files: File[]; subject: string }) => {
      const form = new FormData()
      files.forEach((file) => form.append('files', file))
      form.append('subject', subject)
      return apiFetch<DocumentCreated>('/documents', { method: 'POST', body: form })
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['documents'] })
    },
  })
}

export function useRetryJob() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ jobId, fromStage = 'preprocess' }: { jobId: string; fromStage?: string }) =>
      postJSON<JobOut>(`/jobs/${jobId}/retry`, { from_stage: fromStage }),
    onSuccess: (job) => {
      queryClient.invalidateQueries({ queryKey: ['job', job.id] })
      queryClient.invalidateQueries({ queryKey: ['documents'] })
    },
  })
}

/** 旧入口兼容；新工作台使用带版本的 workflow metadata PATCH。 */
export function useRenameDocument() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ documentId, sourceName }: { documentId: string; sourceName: string }) =>
      patchJSON<DocumentListItem>(`/documents/${documentId}`, { source_name: sourceName }),
    onSuccess: (document) => {
      void queryClient.invalidateQueries({ queryKey: ['documents'] })
      void queryClient.invalidateQueries({ queryKey: ['document', document.id] })
    },
  })
}

/** 旧入口兼容；新工作台通过 workflow.generate 使用显式分块锁与版本。 */
export function useAnalyzeDocument() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (documentId: string) =>
      postJSON<AnalyzeDocumentOut>(`/documents/${documentId}/analyze`, {}),
    onSuccess: (_result, documentId) => {
      void queryClient.invalidateQueries({ queryKey: ['problems'] })
      void queryClient.invalidateQueries({ queryKey: ['document', documentId] })
      void queryClient.invalidateQueries({ queryKey: ['documents'] })
    },
  })
}

/** 删除一次上传；deleteProblems=false 时保留已入库错题。 */
export function useDeleteDocument() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      documentId,
      deleteProblems,
    }: {
      documentId: string
      deleteProblems: boolean
    }) =>
      apiFetch<void>(`/documents/${documentId}?delete_problems=${deleteProblems}`, {
        method: 'DELETE',
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['documents'] })
      void queryClient.invalidateQueries({ queryKey: ['problems'] })
      void queryClient.invalidateQueries({ queryKey: ['stats'] })
    },
  })
}

/** 导出文档为 LaTeX/PDF */
export type ExportFormat = 'pdf' | 'latex'

export type LatexStatus = {
  available: boolean
  xelatex_path: string | null
  version: string | null
  error: string | null
}

export async function checkLatexStatus(): Promise<LatexStatus> {
  return apiFetch<LatexStatus>('/export/latex/status')
}

export function useLatexStatus() {
  return useQuery({
    queryKey: ['latex-status'],
    queryFn: checkLatexStatus,
    staleTime: 60 * 60 * 1000, // 1 小时内不重新检查
  })
}

export async function exportDocumentToLatex(
  documentId: string,
  format: ExportFormat = 'pdf',
  title?: string
): Promise<Blob> {
  return apiFetchBlob('/export/latex', {
    method: 'POST',
    body: JSON.stringify({ document_id: documentId, format, title }),
  })
}

export function useExportDocument() {
  return useMutation({
    mutationFn: async ({
      documentId,
      format,
      title,
    }: {
      documentId: string
      format: ExportFormat
      title?: string
    }) => {
      await downloadApiFile('/export/latex', `${title || '试卷'}.${format === 'pdf' ? 'pdf' : 'zip'}`, {
        method: 'POST', body: JSON.stringify({ document_id: documentId, format, title }), notifyOnError: false,
      })
      return { success: true }
    },
  })
}
