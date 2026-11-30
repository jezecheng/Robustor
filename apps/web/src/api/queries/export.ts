import { useMutation, useQuery } from '@tanstack/react-query'
import { API_BASE, postJSON } from '../client'

export interface ExportFilter {
  subject?: string
  tag_ids?: string[]
  weak_only?: boolean
}

export interface ExportConfig {
  front: ('stem' | 'images')[]
  back: ('answer' | 'wrong' | 'knowledge' | 'steps')[]
  group_by: 'subject' | 'knowledge' | 'document'
  include_tags: boolean
}

export interface ExportPreviewResponse {
  count: number
  sample: {
    front_html: string
    back_html: string
  } | null
}

export interface ExportPreviewParams {
  problem_ids?: string[]
  filter?: ExportFilter
  config?: ExportConfig
}

export interface ExportAnkiParams {
  problem_ids?: string[]
  filter?: ExportFilter
  config: ExportConfig
  deck_name?: string
}

export function previewExport(params: ExportPreviewParams) {
  return postJSON<ExportPreviewResponse>('/export/preview', params)
}

export function useExportPreview(params: ExportPreviewParams, enabled = true) {
  return useQuery({
    queryKey: ['export', 'preview', params],
    queryFn: () => previewExport(params),
    enabled,
    staleTime: 10_000,
  })
}

export function useExportAnki() {
  return useMutation({
    mutationFn: async (params: ExportAnkiParams) => {
      const res = await fetch(`${API_BASE}/export/anki`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(params),
      })
      if (!res.ok) {
        let detail = res.statusText || `HTTP ${res.status}`
        try {
          const data = await res.json()
          if (typeof data?.detail === 'string') detail = data.detail
        } catch {
          /* ignore */
        }
        throw new Error(detail)
      }
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `${params.deck_name || 'robustor-export'}.apkg`
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      URL.revokeObjectURL(url)
    },
  })
}
