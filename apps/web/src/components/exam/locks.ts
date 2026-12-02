import type { FieldMetaOut, WorkflowProblemOut } from '../../api/queries/workflow'

export type FieldMetadata = NonNullable<WorkflowProblemOut['field_meta']>

function tokens(path: string): string[] {
  const result = path.replaceAll('/', '.').split('.')
  if (result[0] === 'content' && result[1] === 'parts' && result.length >= 4) {
    return ['parts', result[2], 'content', ...result.slice(3)]
  }
  return result
}

function startsWith(child: string[], parent: string[]) {
  return parent.length <= child.length && parent.every((token, index) => token === child[index])
}

/** Root module locks cover every corresponding small question; never siblings. */
export function lockCovers(lock: string, field: string): boolean {
  const left = tokens(lock)
  const right = tokens(field)
  if (left.length === 2 && left[0] === 'content' && left[1] === 'parts') {
    return right[0] === 'parts' && right[2] === 'content' || startsWith(right, left)
  }
  if (startsWith(right, left)) return true
  return left[0] !== 'parts' && right[0] === 'parts' && startsWith(right.slice(2), left)
}

export function lockedByPaths(meta: FieldMetadata | undefined, path: string): string[] {
  return Object.entries(meta ?? {})
    .filter(([key, value]) => value?.locked && lockCovers(key, path))
    .map(([key]) => key)
}

/** Editing a whole block also requires confirmation for locked descendants. */
export function affectedLockedPaths(meta: FieldMetadata | undefined, paths: string[]): string[] {
  return Object.entries(meta ?? {})
    .filter(([key, value]) => value?.locked && paths.some((path) => lockCovers(key, path) || lockCovers(path, key)))
    .map(([key]) => key)
    .sort()
}

export function fieldMetadata(meta: FieldMetadata | undefined, path: string): FieldMetaOut | undefined {
  if (meta?.[path]) return meta[path]
  return Object.entries(meta ?? {})
    .filter(([key]) => lockCovers(key, path))
    .sort(([a], [b]) => b.length - a.length)[0]?.[1]
}

export const ANALYSIS_MODULES = [
  { path: 'answer', label: '答案' },
  { path: 'steps', label: '解题步骤' },
  { path: 'thinking', label: '解题思路' },
  { path: 'knowledge.direct', label: '直接知识点' },
  { path: 'knowledge.prerequisites', label: '前置知识' },
  { path: 'methods', label: '方法' },
  { path: 'mistakes', label: '易错点' },
  { path: 'difficulty', label: '难度' },
] as const

export function analysisPath(path: string, partId?: string) {
  return partId ? `parts/${partId}/${path}` : path
}

/** Multipart root answers are a derived summary, not an independent AI target. */
export function canGeneratePath(problem: WorkflowProblemOut, path: string): boolean {
  const partId = path.match(/^parts\/([^/]+)\//)?.[1]
  if (partId && !problem.content?.parts?.some((part) => part.part_id === partId)) return false
  if (lockedByPaths(problem.field_meta, path).length) return false
  const expand = (target: string) => target.endsWith('/thinking') || target === 'thinking'
    ? ['key_conditions', 'problem_type', 'method', 'breakthrough'].map((field) => `${target}.${field}`)
    : target.endsWith('/difficulty') || target === 'difficulty'
      ? ['level', 'reason'].map((field) => `${target}.${field}`) : [target]
  if (!partId && problem.content?.parts?.length) {
    // B1 rejects raw root summaries/overviews when child dependencies are locked.
    // An unlocked sibling is still a real target; a purely derived root is not.
    return problem.content.parts.some((part) => expand(analysisPath(path, part.part_id)).some((field) => lockedByPaths(problem.field_meta, field).length === 0))
  }
  return expand(path).some((field) => lockedByPaths(problem.field_meta, field).length === 0)
}

export function fieldLabel(path: string): string {
  const part = path.match(/^parts\/([^/]+)\/(.*)$/)
  const field = part?.[2] ?? path
  const label = ANALYSIS_MODULES.find((item) => item.path === field)?.label ?? {
    'content.stem': '题干',
    'content.options': '选项',
    'content.title': '标题',
    'content.letter': '题组字母',
    'content.section': '大题名称',
    'content.number': '印刷题号',
    'content.parts': '小问结构',
    images: '题干配图',
    confidence: '信心指数',
  }[field] ?? field
  return part ? `小问 ${part[1]} · ${label}` : label
}
