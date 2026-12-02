import type { AnalysisPatch, ContentPartOut, ContentPatch, WorkflowProblemOut } from '../../api/queries/workflow'
import { requireRevision } from '../../api/queries/workflow'
import { asRecord, contentParts, emptyAnalysis, emptyContent } from '../exam/model'
import { affectedLockedPaths } from '../exam/locks'

/** UI edits are keyed by stable paths; no second editable DTO or array-position identity. */
export type ProblemDraft = {
  base: WorkflowProblemOut
  content: Record<string, unknown>
  analysis: Record<string, unknown>
  addedParts: ContentPartOut[]
  removedPartIds: string[]
}

export const newDraft = (base: WorkflowProblemOut): ProblemDraft => ({ base, content: {}, analysis: {}, addedParts: [], removedPartIds: [] })

export function draftDirty(draft: ProblemDraft): boolean {
  return Object.keys(draft.content).length > 0 || Object.keys(draft.analysis).length > 0 || draft.addedParts.length > 0 || draft.removedPartIds.length > 0
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

function splitPath(path: string) {
  const part = path.match(/^parts\/([A-Za-z0-9_-]+)\/(.+)$/)
  return { partId: part?.[1], field: part?.[2] ?? path }
}

export function readProblemPath(problem: WorkflowProblemOut, path: string): unknown {
  const { partId, field } = splitPath(path)
  const contentField = field.startsWith('content.')
  let value: unknown
  if (partId) {
    value = (contentField ? contentParts(problem.content) : problem.analysis?.parts)?.find((part) => part.part_id === partId)
  } else if (field === 'content.section') return problem.section
  else if (field === 'content.number') return problem.number
  else value = contentField ? problem.content : problem.analysis
  for (const token of (contentField ? field.slice('content.'.length) : field).split('.')) value = asRecord(value)?.[token]
  return value
}

export function editDraft(draft: ProblemDraft, path: string, value: unknown): ProblemDraft {
  const area = (splitPath(path).field.startsWith('content.') ? 'content' : 'analysis') as 'content' | 'analysis'
  const next = { ...draft[area] }
  if (JSON.stringify(value) === JSON.stringify(readProblemPath(draft.base, path))) delete next[path]
  else next[path] = value
  return { ...draft, [area]: next }
}

function setNested(target: Record<string, unknown>, field: string, value: unknown) {
  const tokens = field.split('.')
  let current = target
  for (const token of tokens.slice(0, -1)) {
    const object = asRecord(current[token])
    current[token] = object ?? {}
    current = current[token] as Record<string, unknown>
  }
  current[tokens[tokens.length - 1]] = clone(value)
}

function setPatchPath(target: Record<string, unknown>, path: string, content: boolean) {
  const { partId, field } = splitPath(path)
  const localField = content ? field.replace(/^content\./, '') : field
  let current = target
  if (partId) {
    const parts = (target.parts ?? []) as Record<string, unknown>[]
    target.parts = parts
    let part = parts.find((item) => item.part_id === partId)
    if (!part && content && 'schema_version' in target) part = contentParts(target as unknown as { parts: ContentPartOut[] }).find((item) => item.part_id === partId)
    if (!part) { part = { part_id: partId }; parts.push(part) }
    current = part
  }
  return { current, field: localField }
}

export function draftProblem(draft: ProblemDraft): WorkflowProblemOut {
  // Only editable JSON needs cloning. Read-only metadata/media stay shared, so
  // hundreds of small-question blocks do not recompute provenance per keystroke.
  const problem: WorkflowProblemOut = { ...draft.base, content: clone(draft.base.content ?? emptyContent()), analysis: clone(draft.base.analysis) }
  problem.content = { ...emptyContent(), ...problem.content }
  problem.content.parts = [...(problem.content.parts ?? []), ...clone(draft.addedParts)]
    .filter((part) => !draft.removedPartIds.includes(part.part_id))
  if (Object.keys(draft.analysis).length) problem.analysis = { ...emptyAnalysis(), ...problem.analysis }
  for (const [path, value] of Object.entries(draft.content)) {
    if (path === 'content.section' || path === 'content.number') {
      problem[path === 'content.section' ? 'section' : 'number'] = value as string
      continue
    }
    const { current, field } = setPatchPath(problem.content, path, true)
    setNested(current, field, value)
  }
  for (const [path, value] of Object.entries(draft.analysis)) {
    const { current, field } = setPatchPath(problem.analysis as NonNullable<WorkflowProblemOut['analysis']>, path, false)
    setNested(current, field, value)
  }
  return problem
}

const CONTENT_FIELD = /^(stem|options|title|letter|section|number)$/
const PART_CONTENT_FIELD = /^(stem|options|title|number)$/
const ANALYSIS_FIELD = /^(answer|steps|thinking(?:\.(key_conditions|problem_type|method|breakthrough))?|knowledge\.(direct|prerequisites)|methods|mistakes|difficulty(?:\.(level|reason))?|confidence)$/

export function contentPatch(draft: ProblemDraft, revision: number, confirmedPaths: string[] = []): ContentPatch | null {
  const target: Record<string, unknown> = { expected_revision: requireRevision(revision) }
  for (const [path, value] of Object.entries(draft.content)) {
    const { partId, field } = splitPath(path)
    if (!field.startsWith('content.') || !(partId ? PART_CONTENT_FIELD : CONTENT_FIELD).test(field.slice(8))) throw new Error('不支持的内容字段')
    if (partId && draft.removedPartIds.includes(partId)) continue
    const location = setPatchPath(target, path, true)
    setNested(location.current, location.field, value)
  }
  for (const part of draft.addedParts) {
    const location = setPatchPath(target, `parts/${part.part_id}/content.stem`, true)
    // Only known editable fields. The server assigns no replacement IDs.
    const edits = { ...location.current }
    Object.assign(location.current, { number: part.number, title: part.title, stem: part.stem, options: part.options ?? [] }, edits)
  }
  if (draft.removedPartIds.length) target.remove_part_ids = [...draft.removedPartIds]
  if (Object.keys(target).length === 1) return null
  if (confirmedPaths.length) target.confirmed_locked_paths = confirmedPaths
  return target as ContentPatch
}

export function analysisPatch(draft: ProblemDraft, revision: number, confirmedPaths: string[] = []): AnalysisPatch | null {
  const target: Record<string, unknown> = { expected_revision: requireRevision(revision) }
  for (const [path, value] of Object.entries(draft.analysis)) {
    const { partId, field } = splitPath(path)
    if (!ANALYSIS_FIELD.test(field)) throw new Error('不支持的解析字段')
    if (partId && draft.removedPartIds.includes(partId)) continue
    const location = setPatchPath(target, path, false)
    setNested(location.current, location.field, value)
  }
  if (Object.keys(target).length === 1) return null
  if (confirmedPaths.length) target.confirmed_locked_paths = confirmedPaths
  return target as AnalysisPatch
}

export function draftLockedPaths(draft: ProblemDraft): string[] {
  const paths = [...Object.keys(draft.content), ...Object.keys(draft.analysis)]
  if (draft.addedParts.length || draft.removedPartIds.length) paths.push('content.parts')
  for (const id of draft.removedPartIds) {
    for (const field of ['stem', 'options', 'title']) paths.push(`parts/${id}/content.${field}`)
  }
  return affectedLockedPaths(draft.base.field_meta, paths)
}

/** UI prototype for the future dedicated child-add DTO. Not wired to production PATCH. */
export function addDraftPart(draft: ProblemDraft, partId: string): ProblemDraft {
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(partId) || draftProblem(draft).content?.parts?.some((part) => part.part_id === partId)) throw new Error('小问 ID 无效或重复')
  return { ...draft, addedParts: [...draft.addedParts, { part_id: partId, number: '', stem: '', options: [], title: null }] }
}

export function removeDraftPart(draft: ProblemDraft, partId: string): ProblemDraft {
  const without = (edits: Record<string, unknown>) => Object.fromEntries(Object.entries(edits).filter(([path]) => !path.startsWith(`parts/${partId}/`)))
   const existed = contentParts(draft.base.content).some((part) => part.part_id === partId)
  return {
    ...draft, content: without(draft.content), analysis: without(draft.analysis),
    addedParts: draft.addedParts.filter((part) => part.part_id !== partId),
    removedPartIds: existed ? [...new Set([...draft.removedPartIds, partId])] : draft.removedPartIds,
  }
}

/** Explicit user rebase only. It does not happen on polling or on a 409. */
export function rebaseDraft(draft: ProblemDraft, base: WorkflowProblemOut): ProblemDraft {
  if (base.id !== draft.base.id) throw new Error('不能将输入绑定到另一道题')
   const known = new Set([...contentParts(base.content).map((part) => part.part_id), ...draft.addedParts.map((part) => part.part_id)])
  for (const path of [...Object.keys(draft.content), ...Object.keys(draft.analysis)]) {
    const { partId } = splitPath(path)
    if (partId && !known.has(partId)) throw new Error(`小问 ${partId} 已被移除；请先复制本地输入再处理结构冲突`)
  }
  return { ...draft, base }
}

/** Clear only the successfully saved area; a later failure keeps remaining inputs. */
export function acceptSavedDraft(draft: ProblemDraft, base: WorkflowProblemOut, area: 'content' | 'analysis'): ProblemDraft {
  if (base.id !== draft.base.id || base.document_id !== draft.base.document_id) throw new Error('保存回执的稳定身份不匹配；本地输入没有重新绑定')
  return area === 'content'
    ? { ...draft, base, content: {}, addedParts: [], removedPartIds: [] }
    : { ...draft, base, analysis: {} }
}
