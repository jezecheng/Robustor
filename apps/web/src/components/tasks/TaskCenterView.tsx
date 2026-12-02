import { Button } from '../../ui/Button'
import { Card } from '../../ui/Card'
import { TaskCard } from './TaskCard'
import type { TaskCardView, TaskFiltersView, TaskFormatters, TaskPageView } from './taskView'

export type TaskCenterViewProps = {
  data?: TaskPageView
  loading?: boolean
  refreshing?: boolean
  error?: string | null
  filters: TaskFiltersView
  onFiltersChange: (filters: TaskFiltersView) => void
  onRefresh?: () => void
  onOpenUpload: () => void
  onViewDetail: (taskId: string) => void
  onAction: (task: TaskCardView, action: 'cancel' | 'retry') => void
  onDelete?: (task: TaskCardView) => void
  formatters: TaskFormatters
  serverNowMs: number | null
  highlightedOperationId?: string | null
  highlightedTaskId?: string | null
  actionPendingTaskId?: string | null
}

export function TaskCenterView({ data, loading, refreshing, error, filters, onFiltersChange, onRefresh, onOpenUpload,
  onViewDetail, onAction, onDelete, formatters, serverNowMs, highlightedOperationId, highlightedTaskId, actionPendingTaskId }: TaskCenterViewProps) {
  const pageTasks = data?.groups.flatMap((group) => group.tasks)
  const complete = pageTasks?.filter((task) => task.status === 'succeeded').length
  const attention = pageTasks?.filter((task) => ['partial_failed', 'failed', 'interrupted'].includes(task.status)).length
  const metrics = [
    ['排队中 · 服务端队列', data?.queueCounts?.queued],
    ['处理中 · 服务端队列', data?.queueCounts?.running],
    ['已完成 · 当前页', complete],
    ['需处理 · 当前页', attention],
  ] as const

  return <div className="stack">
    <div className="task-summary" aria-label="任务状态汇总">
      {metrics.map(([label, value]) => <Card key={label}>
        <div className="muted" style={{ fontSize: 12 }}>{label}</div>
        <div style={{ fontSize: 24, fontWeight: 600 }}>{value ?? '—'}</div>
      </Card>)}
    </div>
    <Card title="处理任务" actions={<Button variant="primary" onClick={onOpenUpload}>上传试卷</Button>}>
      <div className="stack">
        <div className="row-wrap" aria-label="任务筛选">
          <label>状态 <select className="input" style={{ width: 'auto' }} aria-label="任务状态" value={filters.status}
            onChange={(event) => onFiltersChange({ ...filters, status: event.target.value as TaskFiltersView['status'], page: 1 })}>
            <option value="all">全部状态</option><option value="queued">排队中</option><option value="running">处理中</option>
            <option value="cancel_requested">正在取消</option><option value="succeeded">已完成</option>
            <option value="partial_failed">部分失败</option><option value="failed">失败</option><option value="interrupted">中断</option>
            <option value="cancelled">已取消</option><option value="active">本页：排队 / 处理中</option>
            <option value="attention">本页：失败 / 部分失败 / 中断</option>
          </select></label>
          <label>本页类型 <select className="input" style={{ width: 'auto' }} aria-label="任务类型" value={filters.kind}
            onChange={(event) => onFiltersChange({ ...filters, kind: event.target.value as TaskFiltersView['kind'], page: 1 })}>
            <option value="all">全部类型</option><option value="ingest">试卷提取</option><option value="generate">答案生成</option>
            <option value="answer_ocr">图片答案识别</option><option value="verify">答案校验</option>
            <option value="map_standard">标准答案匹配</option><option value="other">其他处理</option>
          </select></label>
          <label className="grow">本页搜索 <input className="input" type="search" aria-label="搜索文件名" placeholder="文件名"
            value={filters.search} onChange={(event) => onFiltersChange({ ...filters, search: event.target.value, page: 1 })} /></label>
          {onRefresh && <Button size="sm" disabled={refreshing} onClick={onRefresh}>{refreshing ? '刷新中…' : '刷新'}</Button>}
        </div>
        <div className="row-wrap" aria-label="任务日期筛选">
          <label>开始日期 <input className="input" type="date" aria-label="任务开始日期" value={filters.startDate ?? ''}
            onChange={(event) => onFiltersChange({ ...filters, startDate: event.target.value || undefined, page: 1 })} /></label>
          <label>结束日期 <input className="input" type="date" aria-label="任务结束日期" value={filters.endDate ?? ''}
            onChange={(event) => onFiltersChange({ ...filters, endDate: event.target.value || undefined, page: 1 })} /></label>
          {(filters.startDate || filters.endDate) && <Button size="sm" variant="ghost"
            onClick={() => onFiltersChange({ ...filters, startDate: undefined, endDate: undefined, page: 1 })}>清除日期</Button>}
          <span className="muted" style={{ fontSize: 12 }}>{filters.operationId && !filters.startDate && !filters.endDate
            ? '当前操作不限日期。' : '按操作开始日期筛选；未指定日期时默认最近 7 个 GMT+8 自然日。'}</span>
        </div>
        <div className="muted" style={{ fontSize: 12 }}>每个 PDF 独立处理，按操作批次分组。百分比为估算，实际页数与题数单独展示。所有时间为 GMT+8。</div>
        {data?.pageLocalFilters && <div role="status" style={{ fontSize: 12, color: 'var(--warn)' }}>
          状态组、类型与文件名只筛选当前页，不代表全部匹配结果。服务器总数仍为筛选前列表总数；单个状态与日期筛选由服务器分页处理。
        </div>}
        {error && <div role="alert" style={{ color: 'var(--danger)' }}>{error} {onRefresh && <Button size="sm" onClick={onRefresh}>重新加载</Button>}</div>}
        {loading && !data ? <div role="status">正在读取任务…</div> : data && !data.groups.length ? <div className="empty">
          <div className="empty-title">{data.pageLocalFilters ? '本页没有符合条件的任务' : '暂无符合条件的任务'}</div><div>上传试卷后可在这里查看排队与处理状态。</div>
        </div> : <div className="stack">
          {data?.groups.map((group) => {
            const highlighted = Boolean(highlightedOperationId && group.operationIds.includes(highlightedOperationId))
            return <section className="stack" key={group.key} aria-label={group.operationId ? `批次 ${group.operationId}` : group.label}
              style={{ padding: 'var(--space-3)', border: '1px solid var(--line)', borderRadius: 'var(--radius-sm)', background: 'var(--surface-2)',
                borderColor: highlighted ? 'var(--accent)' : undefined }}>
              <div className="row-wrap">
                <strong>{group.label}</strong>
                {highlighted && <span className="tag">本次上传</span>}
                <span className="muted" style={{ fontSize: 12 }}>本页 {group.tasks.length} 个文件 / 任务</span>
                {group.operationId && <details className="muted" style={{ fontSize: 12 }}><summary>批次编号</summary><span style={{ overflowWrap: 'anywhere' }}>{group.operationId}</span></details>}
              </div>
              {group.tasks.map((task) => <TaskCard key={task.id} task={task} serverNowMs={serverNowMs} formatters={formatters}
                onViewDetail={onViewDetail} onAction={onAction} onDelete={onDelete}
                highlighted={highlighted || highlightedTaskId === task.id}
                actionPending={actionPendingTaskId === task.id} />)}
            </section>
          })}
        </div>}
        {data && <div className="row-wrap">
          <span className="grow muted" style={{ fontSize: 12 }}>{data.pageLocalFilters ? '服务器列表' : ''}共 {data.totalTasks} 个任务{data.pageLocalFilters ? '（本页筛选前）' : ''} · 第 {data.page} / {Math.max(1, Math.ceil(data.totalTasks / data.size))} 页。批次可能跨页，不静默截断。</span>
          <Button size="sm" disabled={loading || data.page <= 1} onClick={() => onFiltersChange({ ...filters, page: data.page - 1 })}>上一页</Button>
          <Button size="sm" disabled={loading || data.page * data.size >= data.totalTasks} onClick={() => onFiltersChange({ ...filters, page: data.page + 1 })}>下一页</Button>
        </div>}
      </div>
    </Card>
  </div>
}
