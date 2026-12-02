import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiFetch, patchJSON, postJSON, putJSON } from '../client'
import type { components } from '../types'

export type ProblemOut = components['schemas']['ProblemOut']
export type ProblemListOut = components['schemas']['ProblemListOut']
export type ProblemTagOut = components['schemas']['ProblemTagOut']
export type ProblemPatch = components['schemas']['ProblemPatch']
export type ProblemTagsIn = components['schemas']['ProblemTagsIn']
export type ReviewOut = components['schemas']['ReviewOut']
export type AnalyzeProblemOut = components['schemas']['AnalyzeProblemOut']
export type TagOut = components['schemas']['TagOut']
export type TagType = TagOut['type']
export type Verdict = NonNullable<ProblemOut['marks']>[number]['verdict']

export type ProblemListParams = {
  subject?: string
  documentId?: string
  status?: 'draft' | 'confirmed' | 'all'
  /** 可重复传，后端语义为 AND。 */
  tagIds?: string[]
  verdict?: Verdict
  due?: 'today' | 'overdue'
  q?: string
  page?: number
  size?: number
}

export type TagListParams = {
  type?: TagType
  status?: 'approved' | 'pending'
  q?: string
}

export function listProblems(params: ProblemListParams = {}) {
  const search = new URLSearchParams()
  if (params.subject) search.set('subject', params.subject)
  if (params.documentId) search.set('document_id', params.documentId)
  if (params.status) search.set('status', params.status)
  for (const tagId of params.tagIds ?? []) search.append('tag_id', tagId)
  if (params.verdict) search.set('verdict', params.verdict)
  if (params.due) search.set('due', params.due)
  if (params.q?.trim()) search.set('q', params.q.trim())
  if (params.page) search.set('page', String(params.page))
  if (params.size) search.set('size', String(params.size))
  const qs = search.toString()
  return apiFetch<ProblemListOut>(`/problems${qs ? `?${qs}` : ''}`)
}

export function getProblem(problemId: string) {
  return apiFetch<ProblemOut>(`/problems/${problemId}`)
}

export function listTags(params: TagListParams = {}) {
  const search = new URLSearchParams()
  if (params.type) search.set('type', params.type)
  if (params.status) search.set('status', params.status)
  if (params.q?.trim()) search.set('q', params.q.trim())
  const qs = search.toString()
  return apiFetch<TagOut[]>(`/tags${qs ? `?${qs}` : ''}`)
}

export function putTags(problemId: string, body: ProblemTagsIn) {
  return putJSON<ProblemTagOut[]>(`/problems/${problemId}/tags`, body)
}

export function patchProblem(problemId: string, body: ProblemPatch) {
  return patchJSON<ProblemOut>(`/problems/${problemId}`, body)
}

/** 旧入口兼容；新工作台使用 sparse workflow.analysis PATCH，不重建 JSON。 */
export function putProblemAnalysis(problemId: string, body: Record<string, unknown>) {
  return putJSON<ProblemOut>(`/problems/${problemId}/analysis`, body)
}

/** Legacy global schedule. Personal review belongs to /user/wrong-problems/{item_id}/review. */
export function reviewProblem(problemId: string, grade: number) {
  return postJSON<ReviewOut>(`/problems/${problemId}/review`, { grade })
}

/** 旧入口兼容；force 不得绕过服务端 Lock，新工作台不使用这个入口。 */
export function analyzeProblem(problemId: string, force = false) {
  return postJSON<AnalyzeProblemOut>(`/problems/${problemId}/analyze`, { force })
}

// ---------------------------------------------------------------- hooks

export function useProblems(
  params: ProblemListParams,
  enabled = true,
  options: { refetchInterval?: number | false } = {},
) {
  return useQuery({
    queryKey: ['problems', params],
    queryFn: () => listProblems(params),
    placeholderData: keepPreviousData,
    enabled,
    refetchInterval: options.refetchInterval,
  })
}

export function useProblem(problemId: string | undefined) {
  return useQuery({
    queryKey: ['problem', problemId],
    queryFn: () => getProblem(problemId as string),
    enabled: Boolean(problemId),
  })
}

/** 标签下拉 / 搜索；搜索场景传 q，启用条件由调用方用 enabled 控制。 */
export function useTags(params: TagListParams, enabled = true) {
  return useQuery({
    queryKey: ['tags', params.type ?? 'all', params.status ?? 'all', params.q ?? ''],
    queryFn: () => listTags(params),
    enabled,
    staleTime: 30_000,
  })
}

export function usePutTags(problemId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: ProblemTagsIn) => putTags(problemId, body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['problem', problemId] })
      void queryClient.invalidateQueries({ queryKey: ['problems'] })
      void queryClient.invalidateQueries({ queryKey: ['stats'] })
    },
  })
}

export function usePatchProblem(problemId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: ProblemPatch) => patchProblem(problemId, body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['problem', problemId] })
      void queryClient.invalidateQueries({ queryKey: ['problems'] })
    },
  })
}

export function usePutProblemAnalysis(problemId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: Record<string, unknown>) => putProblemAnalysis(problemId, body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['problem', problemId] })
      void queryClient.invalidateQueries({ queryKey: ['problems'] })
    },
  })
}

export function useReviewProblem(problemId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (grade: number) => reviewProblem(problemId, grade),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['problems'] })
      void queryClient.invalidateQueries({ queryKey: ['stats'] })
    },
  })
}

export function useAnalyzeProblem(problemId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (force: boolean) => analyzeProblem(problemId, force),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['problem', problemId] })
      void queryClient.invalidateQueries({ queryKey: ['problems'] })
    },
  })
}

// ---------------------------------------------------------------- 合并题目

export type ProblemMergeIn = components['schemas']['ProblemMergeIn']

export function mergeProblems(body: ProblemMergeIn) {
  return postJSON<ProblemOut>('/problems/merge', body)
}

export function useMergeProblems() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: ProblemMergeIn) => mergeProblems(body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['problems'] })
    },
  })
}

// ---------------------------------------------------------------- 题目配图

export type ProblemImageIn = components['schemas']['ProblemImageIn']
export type ProblemImageOut = components['schemas']['ProblemImageOut']

export function addProblemImage(problemId: string, body: ProblemImageIn) {
  return postJSON<ProblemImageOut>(`/problems/${problemId}/images`, body)
}

export function deleteProblemImage(problemId: string, imageId: string) {
  return apiFetch<void>(`/problems/${problemId}/images/${imageId}`, { method: 'DELETE' })
}

export function useAddProblemImage(problemId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: ProblemImageIn) => addProblemImage(problemId, body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['problem', problemId] })
      void queryClient.invalidateQueries({ queryKey: ['problems'] })
    },
  })
}

export function useDeleteProblemImage(problemId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (imageId: string) => deleteProblemImage(problemId, imageId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: problemId ? ['problem', problemId] : ['problems'] })
      void queryClient.invalidateQueries({ queryKey: ['problems'] })
    },
  })
}

// ---------------------------------------------------------------- 批量更新题目顺序

export type ProblemOrderItem = components['schemas']['ProblemOrderItem']
export type ProblemReorderIn = components['schemas']['ProblemReorderIn']

export function reorderProblems(body: ProblemReorderIn) {
  return postJSON<ProblemOut[]>('/problems/reorder', body)
}

export function useReorderProblems() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: ProblemReorderIn) => reorderProblems(body),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['problems'] })
    },
  })
}
