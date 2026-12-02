import { useEffect, useMemo, useRef, useState } from 'react'
import { useTaskEvents, type TaskEvent } from '../../api/queries/logs'
import { formatDateTime } from '../../utils/time'
import { shortId } from './format'
import { ObservationEmpty, ObservationError, ObservationLoading } from './ObservationState'
import { eventMetadata, safeObservationText } from './redaction'
import { SafeJsonViewer } from './SafeJsonViewer'
import './observability.css'

export type EventLogViewerProps = { jobId: string; active?: boolean }
export type EventLogContentProps = {
  events: TaskEvent[]
  active?: boolean
  loading?: boolean
  fetching?: boolean
  error?: unknown
  hasMore?: boolean
  onReadMore?: () => void
}

const EVENT_LABELS: Record<string, string> = {
  message: '阶段消息', queued: '等待处理', started: '开始处理', start: '开始处理',
  stage: '处理阶段', progress: '工作量更新', heartbeat: '任务仍在运行',
  succeeded: '处理完成', finish: '处理结果', failed: '处理失败',
  cancelled: '已取消', interrupted: '任务中断', retry: '重试', warning: '需要注意',
}
const STAGE_LABELS: Record<string, string> = {
  upload: '上传', render: '页面渲染', detect: '科目识别', clean: '手写清理',
  extract: '题目提取', draft: '保存草稿', generate: '答案生成', analyze: '答案生成',
  ocr: '图片答案识别', verify: '答案校验', apply: '应用结果', complete: '完成',
}

function isWarning(event: TaskEvent) { return ['warn', 'warning', 'error'].includes(event.level ?? 'info') }
function eventMessage(event: TaskEvent): string {
  return /(?:vlm|raw_response|model_response|response_snapshot)/i.test(event.event_type ?? '')
    ? '模型响应已留存，请到模型请求的调试页查看。'
    : safeObservationText(event.message).slice(0, 2000)
}

/** Pure teacher-facing log view. Reading history disables automatic following. */
export function EventLogContent({ events, active = false, loading = false, fetching = false, error, hasMore = false, onReadMore }: EventLogContentProps) {
  const [search, setSearch] = useState('')
  const [warningsOnly, setWarningsOnly] = useState(false)
  const [follow, setFollow] = useState(true)
  const [seenId, setSeenId] = useState(0)
  const [copyState, setCopyState] = useState('')
  const scroller = useRef<HTMLDivElement>(null)
  const lastId = events.reduce((last, event) => Math.max(last, event.id), 0)
  const multipleJobs = new Set(events.map((event) => event.job_id)).size > 1
  const visible = useMemo(() => events.filter((event) =>
    (!warningsOnly || isWarning(event)) && eventMessage(event).toLocaleLowerCase().includes(search.trim().toLocaleLowerCase())), [events, search, warningsOnly])
  const unread = follow ? 0 : events.filter((event) => event.id > seenId).length

  useEffect(() => {
    if (follow && scroller.current) {
      scroller.current.scrollTop = scroller.current.scrollHeight
      setSeenId(lastId)
    }
  }, [follow, lastId, visible.length])

  function jumpToLatest() {
    setFollow(true)
    setSeenId(lastId)
    if (scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(visible.map((event) => `${formatDateTime(event.created_at)} [${event.level || 'info'}] ${eventMessage(event)}`).join('\n'))
      setCopyState('已复制当前显示的脱敏日志')
    } catch { setCopyState('复制失败，请手动选择日志文本') }
  }

  return <section className="card" aria-busy={fetching}>
    <header className="card-head obs-wrap"><div className="grow"><h2 className="card-title">任务事件日志</h2><p className="card-sub">{active ? '活跃任务增量更新' : '任务历史，自动更新已停止'} · GMT+8 · 已读取 {events.length} 条</p></div>
      <label className="obs-search">搜索日志<input className="input" type="search" value={search} onChange={(event) => { setSearch(event.target.value); setFollow(false) }} placeholder="阶段、原因或下一步" /></label>
      <label className="obs-checkbox"><input type="checkbox" checked={warningsOnly} onChange={(event) => setWarningsOnly(event.target.checked)} />只看提醒与错误</label>
      <button className="btn btn-secondary btn-sm" type="button" disabled={visible.length === 0} onClick={() => void copy()}>复制当前日志</button>
    </header>
    {Boolean(error) && <ObservationError title={events.length ? '日志更新失败，历史记录仍保留' : '事件日志读取失败'} error={error} onRetry={onReadMore} />}
    {loading && events.length === 0 && !error && <ObservationLoading>正在读取任务事件…</ObservationLoading>}
    {!loading && !error && events.length === 0 && <ObservationEmpty title="暂无任务事件">任务开始处理后会记录阶段和结果；不会以原始模型响应替代进度。</ObservationEmpty>}
    {events.length > 0 && <div className="obs-events" ref={scroller} role="region" aria-label="任务事件历史" tabIndex={0} onScroll={() => {
      const element = scroller.current
      if (!element) return
      const bottom = element.scrollHeight - element.scrollTop - element.clientHeight < 40
      setFollow(bottom)
      if (bottom) setSeenId(lastId)
    }}>
      {visible.length === 0 && <ObservationEmpty title="没有匹配的日志" />}
      {visible.map((event) => {
        const data = event.data as Record<string, unknown> | undefined
        const metadata = eventMetadata(data)
        const stage = typeof data?.stage === 'string' ? STAGE_LABELS[data.stage] : undefined
        const nextStep = typeof data?.next_step === 'string' ? safeObservationText(data.next_step) : undefined
        return <article className="obs-event" data-level={event.level ?? 'info'} key={event.id}>
          <div className="obs-event-head"><time>{formatDateTime(event.created_at)}</time><span>#{event.id}</span>{multipleJobs && <span>任务 {shortId(event.job_id, 12)}</span>}<span>{stage || EVENT_LABELS[event.event_type ?? 'message'] || '任务事件'}</span>{isWarning(event) && <strong>{event.level === 'error' ? '错误' : '提醒'}</strong>}</div>
          <p className="obs-event-message">{eventMessage(event)}</p>
          {nextStep && <p className="obs-event-next">下一步：{nextStep}</p>}
          {metadata !== null && typeof metadata === 'object' && Object.keys(metadata).length > 0 && <details><summary>事件补充信息</summary><SafeJsonViewer value={metadata} title={`事件 ${event.id} 脱敏信息`} /></details>}
        </article>
      })}
    </div>}
    <footer className="obs-pagination"><span className="obs-note" role="status">{copyState || (follow ? '正在跟随最新事件；向上滚动即可暂停跟随。' : `已暂停跟随${unread ? `，有 ${unread} 条新事件` : '，可安心查看历史'}`)}</span>
      {!follow && <button className="btn btn-secondary btn-sm" type="button" onClick={jumpToLatest}>查看最新事件{unread > 0 ? `（${unread}）` : ''}</button>}
      {onReadMore && <button className="btn btn-secondary btn-sm" type="button" disabled={fetching} onClick={onReadMore}>{fetching ? '读取中…' : hasMore ? '继续读取剩余事件' : '刷新日志'}</button>}
    </footer>
  </section>
}

export function EventLogViewer({ jobId, active = false }: EventLogViewerProps) {
  const query = useTaskEvents(jobId, active)
  return <EventLogContent key={jobId} events={query.data?.events ?? []} active={active}
    loading={query.isPending} fetching={query.isFetching} error={query.error}
    hasMore={query.data?.hasMore} onReadMore={() => void query.refetch()} />
}
