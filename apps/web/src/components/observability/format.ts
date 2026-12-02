import type { AiRequest } from '../../api/queries/aiUsage'

export const REQUEST_STATUS_LABELS = {
  pending: '待发送',
  started: '请求中',
  succeeded: 'HTTP 成功',
  failed: '请求失败',
  unknown: '结果未知',
  interrupted: '请求中断',
} as const

export const OPERATION_STATUS_LABELS = {
  queued: '排队中', running: '处理中', succeeded: '已完成',
  partial_failed: '部分失败', failed: '失败', cancel_requested: '取消中',
  cancelled: '已取消', interrupted: '已中断',
} as const

export const SCENE_LABELS: Record<string, string> = {
  subject_detect: '科目识别',
  exam_extract: '题目提取',
  exam_page_extract: '逐页题目提取',
  exam_analysis: '答案与解析生成',
  exam_solution: '标准答案生成',
  exam_file_classify: '文件分类',
  exam_answer_read: '答题内容识别',
  exam_answer_compare: '答案比对',
  answer_ocr: '图片答案识别',
  answer_verify: 'AI 答案校验',
  '连接测试': '连接测试',
}

const OPERATION_LABELS: Record<string, string> = {
  upload: '上传并提取试卷', generate: '生成答案与解析',
  recognize: '图片答案识别', verify: 'AI 答案校验', retry: '手动重试',
}

const BUSINESS_LABELS: Record<string, string> = {
  pending: '业务待处理', running: '业务处理中', succeeded: '业务完成', success: '业务完成',
  completed: '业务完成', done: '业务完成', failed: '业务失败',
  applied: '已应用', saved: '已保存', parsed: '已解析', skipped: '已跳过',
  partial: '部分应用', partial_applied: '部分应用', partial_failed: '部分失败',
  parse_failed: '解析失败', application_failed: '应用失败',
  conflict: '版本冲突', locked: '锁定未应用', stale: '结果已过期',
  cancelled: '已取消', interrupted: '已中断', unknown: '业务结果未知',
}

export function formatCount(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0
    ? value.toLocaleString('zh-CN') : '—'
}

export function formatCost(value: number | string | null | undefined, currency?: string | null): string {
  if (value === null || value === undefined || (typeof value === 'string' && !value.trim()) || !currency || !/^[A-Z]{3}$/.test(currency)) return '—'
  const amount = Number(value)
  if (!Number.isFinite(amount) || amount < 0) return '—'
  const formatted = amount > 0 && amount < 0.000001 ? '<0.000001'
    : amount.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 6 })
  return `${currency} ${formatted}`
}

export function requestToken(request: AiRequest, field: 'total_tokens' | 'prompt_tokens' | 'completion_tokens' | 'cached_tokens' | 'reasoning_tokens'): string {
  return request.usage_known === true ? formatCount(request[field]) : '—'
}

export function requestCost(request: AiRequest): string {
  return request.usage_known === true && request.pricing_snapshot
    ? formatCost(request.estimated_cost, request.cost_currency) : '—'
}

export function attemptLabel(request: AiRequest): string {
  if (request.record_kind !== 'http_attempt') return '历史逻辑记录 · 尝试次数未知'
  return typeof request.attempt_no === 'number' && Number.isInteger(request.attempt_no) && request.attempt_no > 0
    ? `第 ${request.attempt_no} 次尝试` : '尝试序号未知'
}

export function sceneLabel(scene?: string | null): string {
  return scene ? SCENE_LABELS[scene] ?? scene : '未记录场景'
}

export function operationLabel(request: AiRequest): string {
  return (request.operation_kind && OPERATION_LABELS[request.operation_kind]) ||
    (request.scene && SCENE_LABELS[request.scene]) || '其他模型调用'
}

export function businessStatusLabel(value?: string | null): string {
  return value ? BUSINESS_LABELS[value] ?? value : '业务状态未记录'
}

export function statusTone(value?: string | null): 'ok' | 'danger' | 'warn' | 'neutral' {
  if (value && ['succeeded', 'success', 'completed', 'done', 'applied', 'saved', 'parsed', 'passed'].includes(value)) return 'ok'
  if (value && ['failed', 'parse_failed', 'application_failed', 'error'].includes(value)) return 'danger'
  if (value && ['unknown', 'interrupted', 'partial_failed', 'partial_applied', 'conflict', 'stale', 'warning', 'warn'].includes(value)) return 'warn'
  return 'neutral'
}

export function shortId(id: string, max = 18): string {
  return id.length > max ? `${id.slice(0, max)}…` : id
}
