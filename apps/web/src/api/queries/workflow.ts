import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { ApiError, apiFetch, patchJSON, postJSON, putJSON } from '../client'
import type { components } from '../types'

// OpenAPI is the only DTO source. SparsePatch reflects exclude_unset PATCH
// semantics, including older generated schemas that mark nullable defaults required.
export type SparsePatch<T> = T extends (infer Item)[]
  ? SparsePatch<Item>[]
  : T extends object
    ? { [Key in keyof T]?: SparsePatch<T[Key]> } & (T extends { part_id: string } ? Pick<T, 'part_id'> : unknown)
    : T
export type RevisionPatch<T extends { expected_revision: number }> =
  SparsePatch<Omit<T, 'expected_revision'>> & Pick<T, 'expected_revision'>

export type WorkflowDocumentOut = components['schemas']['WorkflowDocumentOut']
export type WorkflowDocumentListOut = components['schemas']['WorkflowDocumentListOut']
export type WorkflowProblemOut = components['schemas']['WorkflowProblemOut']
export type WorkflowProblemListOut = components['schemas']['WorkflowProblemListOut']
export type WorkflowImageOut = components['schemas']['WorkflowImageOut']
export type WorkflowPageOut = components['schemas']['WorkflowPageOut']
export type ProblemContentOut = components['schemas']['ProblemContentOut']
export type ContentPartOut = components['schemas']['ContentPartOut']
export type AnalysisPayloadOut = components['schemas']['AnalysisPayloadOut']
export type AnalysisPartOut = components['schemas']['AnalysisPartOut']
export type AnalysisFieldsOut = components['schemas']['AnalysisFieldsOut'] | AnalysisPayloadOut | AnalysisPartOut
export type AnalysisStepOut = components['schemas']['AnalysisStepOut']
export type AnalysisMistakeOut = components['schemas']['AnalysisMistakeOut']
export type FieldMetaOut = components['schemas']['FieldMetaOut']
export type PublishBlockerOut = components['schemas']['PublishBlockerOut']
export type ContentPatch = RevisionPatch<components['schemas']['ContentPatchIn']>
export type AnalysisPatch = RevisionPatch<components['schemas']['AnalysisPatchIn']>
export type DocumentPatch = RevisionPatch<components['schemas']['DocumentPatchIn']>
export type ConfirmContentIn = RevisionPatch<components['schemas']['ConfirmContentIn']>
export type ExpectedRevisionIn = components['schemas']['ExpectedRevisionIn']
export type LocksIn = components['schemas']['LocksIn']
export type PublishIn = components['schemas']['PublishIn']
export type WithdrawIn = RevisionPatch<components['schemas']['WithdrawIn']>
export type GenerateIn = RevisionPatch<components['schemas']['GenerateIn']>
export type GenerateOut = components['schemas']['GenerateOut']
export type GenerationTaskOut = components['schemas']['TaskOut']

export type WorkflowDocumentParams = {
  publication_status?: WorkflowDocumentOut['publication_status']
  subject?: string
  q?: string
  ready_only?: boolean
  page?: number
  size?: number
}
export type WorkflowDetailParams = { problem_page?: number; problem_size?: number }

export const workflowKeys = {
  documents: ['workflow-documents'] as const,
  document: (id: string) => ['workflow-document', id] as const,
  problems: (id: string) => ['workflow-problems', id] as const,
  problem: (id: string) => ['workflow-problem', id] as const,
}

function queryString(params: Record<string, string | number | boolean | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== '') search.set(key, String(value))
  }
  return search.size ? `?${search}` : ''
}

/** Never invent revision 0 or silently retry a conflicting write. */
export function requireRevision(revision: number): number {
  if (!Number.isSafeInteger(revision) || revision < 1) {
    throw new ApiError('缺少有效版本，请重新读取后再操作', 409)
  }
  return revision
}

const idPath = (id: string) => encodeURIComponent(id)
const quiet = { notifyOnError: false }

function requireIdentity<T extends { id: string }>(id: string, value: T): T {
  if (value.id !== id) throw new ApiError('服务端返回了不同的稳定 ID；本地输入未重新绑定，请停止编辑并重新读取', 409, { code: 'IDENTITY_MISMATCH' })
  return value
}

export function listWorkflowDocuments(params: WorkflowDocumentParams = {}, signal?: AbortSignal) {
  return apiFetch<WorkflowDocumentListOut>(`/workflow/documents${queryString(params)}`, { signal, ...quiet })
}

export function getWorkflowDocument(id: string, params: WorkflowDetailParams = {}, signal?: AbortSignal) {
  return apiFetch<WorkflowDocumentOut>(`/workflow/documents/${idPath(id)}${queryString(params)}`, { signal, ...quiet }).then((value) => requireIdentity(id, value))
}

export function listWorkflowProblems(id: string, page = 1, size = 30, signal?: AbortSignal) {
  return apiFetch<WorkflowProblemListOut>(`/workflow/documents/${idPath(id)}/problems${queryString({ page, size })}`, { signal, ...quiet })
}

/** Explicit, bounded pagination for structural editing; never silently use only 200 IDs. */
export async function readCompleteWorkflowProblems(id: string, signal?: AbortSignal): Promise<WorkflowProblemOut[]> {
  const rows: WorkflowProblemOut[] = []
  const ids = new Set<string>()
  let total: number | undefined
  for (let page = 1; ; page++) {
    signal?.throwIfAborted()
    const result = await listWorkflowProblems(id, page, 200, signal)
    if (!Number.isSafeInteger(result.total) || result.total < 0 || result.page !== page || !Number.isSafeInteger(result.size) || result.size < 1 || total !== undefined && result.total !== total) throw new Error('目录在读取期间发生变化；请重新读取，不会提交部分排序')
    total = result.total
    for (const problem of result.items ?? []) {
      if (problem.document_id !== id || ids.has(problem.id)) throw new Error('目录身份发生变化；请重新读取，不会按位置猜测题目')
      ids.add(problem.id); rows.push(problem)
    }
    if (rows.length === total) return rows
    if (rows.length > total || !result.items?.length) throw new Error('目录分页不完整；请重新读取，不会静默截断')
  }
}

export function getWorkflowProblem(id: string, signal?: AbortSignal) {
  return apiFetch<WorkflowProblemOut>(`/workflow/problems/${idPath(id)}`, { signal, ...quiet }).then((value) => requireIdentity(id, value))
}

export function patchWorkflowContent(id: string, body: ContentPatch) {
  requireRevision(body.expected_revision)
  return patchJSON<WorkflowProblemOut>(`/workflow/problems/${idPath(id)}/content`, body, quiet).then((value) => requireIdentity(id, value))
}

export function patchWorkflowAnalysis(id: string, body: AnalysisPatch) {
  requireRevision(body.expected_revision)
  return patchJSON<WorkflowProblemOut>(`/workflow/problems/${idPath(id)}/analysis`, body, quiet).then((value) => requireIdentity(id, value))
}

export function setWorkflowLocks(id: string, body: LocksIn) {
  requireRevision(body.expected_revision)
  return putJSON<WorkflowProblemOut>(`/workflow/problems/${idPath(id)}/locks`, body, quiet).then((value) => requireIdentity(id, value))
}

export function confirmWorkflowProblem(id: string, body: ExpectedRevisionIn) {
  requireRevision(body.expected_revision)
  return postJSON<WorkflowProblemOut>(`/workflow/problems/${idPath(id)}/confirm-content`, body, quiet).then((value) => requireIdentity(id, value))
}

export function patchWorkflowDocument(id: string, body: DocumentPatch) {
  requireRevision(body.expected_revision)
  return patchJSON<WorkflowDocumentOut>(`/workflow/documents/${idPath(id)}`, body, quiet).then((value) => requireIdentity(id, value))
}

export function confirmWorkflowDocument(id: string, body: ConfirmContentIn) {
  requireRevision(body.expected_revision)
  body.problems?.forEach((item) => requireRevision(item.expected_revision as number))
  return postJSON<WorkflowDocumentOut>(`/workflow/documents/${idPath(id)}/confirm-content`, body, quiet).then((value) => requireIdentity(id, value))
}

export function publishWorkflowDocument(id: string, body: PublishIn) {
  requireRevision(body.expected_revision)
  if (body.confirm_final_answers !== true) throw new ApiError('请先明确确认最终答案', 422)
  return postJSON<WorkflowDocumentOut>(`/workflow/documents/${idPath(id)}/publish`, body, quiet).then((value) => requireIdentity(id, value))
}

export function withdrawWorkflowDocument(id: string, body: WithdrawIn) {
  requireRevision(body.expected_revision)
  return postJSON<WorkflowDocumentOut>(`/workflow/documents/${idPath(id)}/withdraw`, body, quiet).then((value) => requireIdentity(id, value))
}

export function generateWorkflowDocument(id: string, body: GenerateIn) {
  requireRevision(body.expected_revision)
  return postJSON<GenerateOut>(`/workflow/documents/${idPath(id)}/generate`, body, quiet)
}

export function generateWorkflowProblem(id: string, body: GenerateIn) {
  requireRevision(body.expected_revision)
  return postJSON<GenerateOut>(`/workflow/problems/${idPath(id)}/generate`, body, quiet)
}

/** B1 reuses ContentPatchIn; expected_revision belongs to the document here. */
export function createWorkflowProblem(id: string, body: ContentPatch, orderIndex?: number) {
  requireRevision(body.expected_revision)
  return postJSON<WorkflowProblemOut>(`/workflow/documents/${idPath(id)}/problems${queryString({ order_index: orderIndex })}`, body, quiet).then((value) => {
    if (value.document_id !== id) throw new ApiError('补录回执不属于当前试卷；没有重新绑定输入', 409, { code: 'IDENTITY_MISMATCH' })
    return value
  })
}

export type WorkflowImageInput = {
  body: components['schemas']['ProblemImageIn']
  expected_revision: number
  confirmed_locked_paths?: string[]
}

function guardedQuery(revision: number, confirmedPaths: string[] = [], extra: Record<string, string> = {}) {
  const search = new URLSearchParams({ ...extra, expected_revision: String(requireRevision(revision)) })
  confirmedPaths.forEach((path) => search.append('confirmed_locked_paths', path))
  return `?${search}`
}

export function addWorkflowImage(id: string, input: WorkflowImageInput) {
  return postJSON<WorkflowImageOut>(`/workflow/problems/${idPath(id)}/images${guardedQuery(input.expected_revision, input.confirmed_locked_paths)}`, input.body, quiet)
}

export function deleteWorkflowImage(id: string, imageId: string, input: Omit<WorkflowImageInput, 'body'>) {
  return apiFetch<void>(`/workflow/problems/${idPath(id)}/images/${idPath(imageId)}${guardedQuery(input.expected_revision, input.confirmed_locked_paths)}`, { method: 'DELETE', ...quiet })
}

export type WorkflowMergeInput = {
  body: components['schemas']['ProblemMergeIn']
  expected_revision: number
  confirmed_locked_paths?: string[]
}

export function mergeWorkflowProblems(input: WorkflowMergeInput) {
  return postJSON<WorkflowProblemOut>(`/workflow/problems/merge${guardedQuery(input.expected_revision, input.confirmed_locked_paths)}`, input.body, quiet).then((value) => requireIdentity(input.body.target_id, value))
}

export type WorkflowReorderInput = {
  document_id: string
  expected_revision: number
  items: components['schemas']['ProblemReorderIn']['items']
}

/** Send unchanged printed numbers. The server changes only order_index. */
export function reorderWorkflowProblems(input: WorkflowReorderInput) {
  return postJSON<WorkflowProblemListOut>(`/workflow/problems/reorder${guardedQuery(input.expected_revision, [], { document_id: input.document_id })}`, { items: input.items }, quiet)
}

export function invalidateWorkflow(client: QueryClient, documentId: string, problem?: WorkflowProblemOut) {
  if (problem) client.setQueryData(workflowKeys.problem(problem.id), problem)
  void client.invalidateQueries({ queryKey: workflowKeys.documents })
  void client.invalidateQueries({ queryKey: workflowKeys.document(documentId) })
  void client.invalidateQueries({ queryKey: workflowKeys.problems(documentId) })
  if (!problem) void client.invalidateQueries({ queryKey: ['workflow-problem'] })
  void client.invalidateQueries({ queryKey: ['documents'] })
  void client.invalidateQueries({ queryKey: ['problems'] })
  void client.invalidateQueries({ queryKey: ['problem'] })
  void client.invalidateQueries({ queryKey: ['user-wrong-problems'] })
  void client.invalidateQueries({ queryKey: ['stats'] })
}

export function useWorkflowDocuments(params: WorkflowDocumentParams) {
  return useQuery({
    queryKey: [...workflowKeys.documents, params],
    queryFn: ({ signal }) => listWorkflowDocuments(params, signal),
    placeholderData: keepPreviousData,
    retry: false,
  })
}

export function useWorkflowDocument(id: string | undefined, params: WorkflowDetailParams = {}) {
  return useQuery({
    queryKey: [...workflowKeys.document(id ?? ''), params],
    queryFn: ({ signal }) => getWorkflowDocument(id as string, params, signal),
    enabled: Boolean(id),
    retry: false,
    refetchInterval: (query) => (query.state.data?.counts?.active_task_count ?? 0) > 0 ? 3000 : false,
    refetchIntervalInBackground: false,
  })
}

export function useWorkflowProblems(id: string | undefined, page = 1, size = 30) {
  return useQuery({
    queryKey: [...workflowKeys.problems(id ?? ''), { page, size }],
    queryFn: ({ signal }) => listWorkflowProblems(id as string, page, size, signal),
    enabled: Boolean(id),
    placeholderData: (previous, query) => query?.queryKey[1] === (id ?? '') ? previous : undefined,
    retry: false,
  })
}

export function useWorkflowProblem(id: string | undefined, active = false) {
  return useQuery({
    queryKey: workflowKeys.problem(id ?? ''),
    queryFn: ({ signal }) => getWorkflowProblem(id as string, signal),
    enabled: Boolean(id),
    retry: false,
    refetchInterval: active ? 3000 : false,
    refetchIntervalInBackground: false,
  })
}

/** Small in-place status read; the full queue/detail UI remains owned by F1. */
export function useGenerationTask(id: string | undefined) {
  return useQuery({
    queryKey: ['workflow-generation-task', id],
    queryFn: ({ signal }) => apiFetch<GenerationTaskOut>(`/tasks/${idPath(id as string)}`, { signal, ...quiet }),
    enabled: Boolean(id),
    retry: false,
    refetchInterval: (query) => {
      if (query.state.error) return false
      const status = query.state.data?.status
      return !status || ['queued', 'running', 'cancel_requested'].includes(status) ? 3000 : false
    },
    refetchIntervalInBackground: false,
  })
}

export function useWorkflowProblemActions(id: string, documentId: string) {
  const client = useQueryClient()
  const updated = (problem: WorkflowProblemOut) => invalidateWorkflow(client, documentId, problem)
  const changed = () => {
    invalidateWorkflow(client, documentId)
    void client.invalidateQueries({ queryKey: workflowKeys.problem(id) })
  }
  const content = useMutation({ mutationFn: (body: ContentPatch) => patchWorkflowContent(id, body), onSuccess: updated })
  const analysis = useMutation({ mutationFn: (body: AnalysisPatch) => patchWorkflowAnalysis(id, body), onSuccess: updated })
  const locks = useMutation({ mutationFn: (body: LocksIn) => setWorkflowLocks(id, body), onSuccess: updated })
  const confirm = useMutation({ mutationFn: (body: ExpectedRevisionIn) => confirmWorkflowProblem(id, body), onSuccess: updated })
  const generate = useMutation({ mutationFn: (body: GenerateIn) => generateWorkflowProblem(id, body), onSuccess: changed })
  const addImage = useMutation({ mutationFn: (input: WorkflowImageInput) => addWorkflowImage(id, input), onSuccess: changed })
  const deleteImage = useMutation({ mutationFn: ({ imageId, ...input }: Omit<WorkflowImageInput, 'body'> & { imageId: string }) => deleteWorkflowImage(id, imageId, input), onSuccess: changed })
  return { content, analysis, locks, confirm, generate, addImage, deleteImage }
}

// ========== 标准答案上传 ==========

// 在 OpenAPI 类型生成之前使用手动定义
export type StandardAnswerMatchOut = {
  problem_id: string
  problem_number: string
  matched: boolean
  answer?: string | null
  source_number?: string | null
  locked: boolean
  error?: string | null
}

export type StandardAnswerResultOut = {
  total_recognized: number
  total_matched: number
  total_locked: number
  matches: StandardAnswerMatchOut[]
  unmatched_count: number
  errors: string[]
}

export type StandardAnswerUploadInput = {
  file: File
  expected_revision: number
}

export async function uploadStandardAnswers(documentId: string, input: StandardAnswerUploadInput): Promise<StandardAnswerResultOut> {
  requireRevision(input.expected_revision)
  const formData = new FormData()
  formData.append('file', input.file)
  const response = await fetch(`/api/workflow/documents/${idPath(documentId)}/standard-answers?expected_revision=${input.expected_revision}`, {
    method: 'POST',
    body: formData,
    credentials: 'include',
  })
  if (!response.ok) {
    const error = await response.json().catch(() => ({}))
    throw new ApiError(error.detail || '标准答案上传失败', response.status, error)
  }
  return response.json()
}

export function useWorkflowDocumentActions(id: string) {
  const client = useQueryClient()
  const changed = () => invalidateWorkflow(client, id)
  const metadata = useMutation({ mutationFn: (body: DocumentPatch) => patchWorkflowDocument(id, body), onSuccess: changed })
  const confirm = useMutation({ mutationFn: (body: ConfirmContentIn) => confirmWorkflowDocument(id, body), onSuccess: changed })
  const publish = useMutation({ mutationFn: (body: PublishIn) => publishWorkflowDocument(id, body), onSuccess: changed })
  const withdraw = useMutation({ mutationFn: (body: WithdrawIn) => withdrawWorkflowDocument(id, body), onSuccess: changed })
  const generate = useMutation({ mutationFn: (body: GenerateIn) => generateWorkflowDocument(id, body), onSuccess: changed })
  const create = useMutation({ mutationFn: (body: ContentPatch) => createWorkflowProblem(id, body), onSuccess: (problem) => invalidateWorkflow(client, id, problem) })
  const merge = useMutation({ mutationFn: mergeWorkflowProblems, onSuccess: (problem) => invalidateWorkflow(client, id, problem) })
  const reorder = useMutation({ mutationFn: reorderWorkflowProblems, onSuccess: changed })
  const standardAnswers = useMutation({ mutationFn: (input: StandardAnswerUploadInput) => uploadStandardAnswers(id, input), onSuccess: changed })
  return { metadata, confirm, publish, withdraw, generate, create, merge, reorder, standardAnswers }
}
