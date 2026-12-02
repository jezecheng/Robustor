import { ApiError } from '../../api/client'
import { safeObservationText } from './redaction'
import './observability.css'

export function ObservationLoading({ children = '正在加载…' }: { children?: string }) {
  return <div className="obs-state" role="status">{children}</div>
}

export function ObservationEmpty({ title, children }: { title: string; children?: string }) {
  return <div className="obs-state obs-empty"><strong>{title}</strong>{children && <p>{children}</p>}</div>
}

export function observationErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return '登录已过期，请重新登录后查看。'
    if (error.status === 403) return '仅老师可查看用量、请求调试与价格配置。'
    if (error.status === 404) return '记录不存在、不可见或尚未生成调试快照。'
    if (error.status === 409) return '记录版本已变化，请重新读取后核对；本地输入未被覆盖。'
  }
  return safeObservationText(error instanceof Error ? error.message : '读取失败，请稍后重试。')
}

export function ObservationError({ error, title = '加载失败', onRetry }: {
  error: unknown; title?: string; onRetry?: () => void
}) {
  return <div className="obs-error" role="alert">
    <div><strong>{title}</strong><p>{observationErrorMessage(error)}</p></div>
    {onRetry && <button className="btn btn-secondary btn-sm" type="button" onClick={onRetry}>重试</button>}
  </div>
}
