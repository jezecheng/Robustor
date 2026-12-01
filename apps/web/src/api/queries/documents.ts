import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiFetch, patchJSON, postJSON } from '../client'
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

/** 任务进度：未结束前每 1s 轮询，done/failed 自动停止。 */
export function useJob(jobId: string | undefined, pollMs = 1000) {
  return useQuery({
    queryKey: ['job', jobId],
    queryFn: () => apiFetch<JobOut>(`/jobs/${jobId}`),
    enabled: Boolean(jobId),
    refetchInterval: (query) => {
      const job = query.state.data
      if (!job) return pollMs
      return job.status === 'done' || job.status === 'failed' ? false : pollMs
    },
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

/** 重命名已入库的试卷。 */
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

/** 整卷重新用 AI 生成解答；后端自动跳过人工校正与分析中的题目。 */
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
  const response = await fetch(`/api/export/latex`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ document_id: documentId, format, title }),
  })
  
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: '导出失败' }))
    throw new Error(error.detail || '导出失败')
  }
  
  return response.blob()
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
      const blob = await exportDocumentToLatex(documentId, format, title)
      
      // 从响应头获取文件名
      const contentDisposition = '' // 这里无法获取，使用默认名
      let filename = `试卷.${format === 'pdf' ? 'pdf' : 'zip'}`
      if (title) {
        filename = `${title}.${format === 'pdf' ? 'pdf' : 'zip'}`
      }
      
      // 触发下载
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      URL.revokeObjectURL(url)
      
      return { success: true }
    },
  })
}
