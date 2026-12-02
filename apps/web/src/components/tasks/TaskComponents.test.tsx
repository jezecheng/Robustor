import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import { TaskCard } from './TaskCard'
import { TaskCenterView } from './TaskCenterView'
import { TaskDetailPanel } from './TaskDetailPanel'
import { TaskActionDialog } from './TaskActionDialog'
import { DEFAULT_TASK_FILTERS } from './taskView'
import { FIXTURE_SERVER_NOW, fixtureDetail, fixtureFormatters, fixturePage, fixtureTask } from './taskFixtures.test-support'

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks() })

describe('task presentation components (no API data)', () => {
  it('shows measured pages/questions, actual elapsed, historical ETA and explicitly estimated progress', () => {
    render(<MemoryRouter><TaskCard task={fixtureTask()} serverNowMs={FIXTURE_SERVER_NOW} formatters={fixtureFormatters} /></MemoryRouter>)
    expect(screen.getByText('已处理 6 / 10 页（实际工作量）')).toBeInTheDocument()
    expect(screen.getByText('已提取题目：27 道')).toBeInTheDocument()
    expect(screen.getByText('已处理耗时：60 秒')).toBeInTheDocument()
    expect(screen.getByText(/预计还需：120 秒 – 240 秒/)).toBeInTheDocument()
    expect(screen.getByText(/基于历史样本/)).toBeInTheDocument()
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '64')
    expect(screen.getByText(/估算进度 64%/)).toHaveTextContent('非实际完成比例')
  })

  it('shows unknown estimates without a numeric percentage, but retains known real units', () => {
    const task = fixtureTask()
    render(<MemoryRouter><TaskCard task={{ ...task, estimate: { ...task.estimate, quality: 'unknown', displayProgress: null } }}
      serverNowMs={FIXTURE_SERVER_NOW} formatters={fixtureFormatters} /></MemoryRouter>)
    expect(screen.getByRole('progressbar')).not.toHaveAttribute('aria-valuenow')
    expect(screen.getByText('已处理 6 / 10 页（实际工作量）')).toBeInTheDocument()
    expect(screen.getByText(/暂无可靠历史样本/)).toBeInTheDocument()
    expect(screen.queryByText(/\d+%/)).not.toBeInTheDocument()
  })

  it('labels fallback ETA as coarse and queued execution as 0%, displaying only a real queue position', () => {
    const task = fixtureTask()
    render(<MemoryRouter><TaskCard task={{ ...task, status: 'queued', queuePosition: 3,
      timing: { ...task.timing, startedAtMs: null }, estimate: { ...task.estimate, quality: 'fallback' } }}
      serverNowMs={FIXTURE_SERVER_NOW} formatters={fixtureFormatters} /></MemoryRouter>)
    expect(screen.getByText('排队第 3 位')).toBeInTheDocument()
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '0')
    expect(screen.getByText(/粗略预估，历史样本不足/)).toBeInTheDocument()
    expect(screen.getByText('已等待：120 秒')).toBeInTheDocument()
  })

  it('never holds an expired ETA at a fabricated one second remaining', () => {
    const task = fixtureTask()
    render(<MemoryRouter><TaskCard task={{ ...task, estimate: { ...task.estimate, estimatedFinishAtMs: FIXTURE_SERVER_NOW - 1 } }}
      serverNowMs={FIXTURE_SERVER_NOW} formatters={fixtureFormatters} /></MemoryRouter>)
    expect(screen.getByText(/比预期稍慢，正在更新预估/)).toBeInTheDocument()
    expect(screen.queryByText(/预计还需/)).not.toBeInTheDocument()
  })

  it('links completed draft extraction directly to /review/:documentId, never /upload validation', () => {
    render(<MemoryRouter><TaskCard task={fixtureTask({ status: 'succeeded', reviewReady: true })}
      serverNowMs={FIXTURE_SERVER_NOW} formatters={fixtureFormatters} /></MemoryRouter>)
    expect(screen.getByText('提取完成 · 待发布')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '进入校验台' })).toHaveAttribute('href', '/review/document-fixture')
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '100')
  })

  it('keeps partial failure distinct from success and offers only a failed-part retry', () => {
    const onAction = vi.fn()
    render(<MemoryRouter><TaskCard task={fixtureTask({ status: 'partial_failed', canCancel: false, canRetry: true })}
      serverNowMs={FIXTURE_SERVER_NOW} formatters={fixtureFormatters} onAction={onAction} /></MemoryRouter>)
    expect(screen.getByText('部分失败')).toBeInTheDocument()
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
    expect(screen.queryByText(/100%/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '重试失败部分' }))
    expect(onAction.mock.calls[0][1]).toBe('retry')
    expect(screen.queryByRole('button', { name: '取消任务' })).not.toBeInTheDocument()
  })

  it('trusts explicit review_ready for a usable partial draft instead of guessing readiness from success alone', () => {
    render(<MemoryRouter><TaskCard task={fixtureTask({ status: 'partial_failed', reviewReady: true, canRetry: true })}
      serverNowMs={FIXTURE_SERVER_NOW} formatters={fixtureFormatters} /></MemoryRouter>)
    expect(screen.getByRole('link', { name: '进入校验台' })).toHaveAttribute('href', '/review/document-fixture')
    expect(screen.getByText('部分失败')).toBeInTheDocument()
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
  })

  it('does not show cancel_requested as cancelled or expose another cancellation button', () => {
    render(<MemoryRouter><TaskCard task={fixtureTask({ status: 'cancel_requested' })} onAction={vi.fn()}
      serverNowMs={FIXTURE_SERVER_NOW} formatters={fixtureFormatters} /></MemoryRouter>)
    expect(screen.getByText('正在取消')).toBeInTheDocument()
    expect(screen.getByText(/当前还不是已取消/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '取消任务' })).not.toBeInTheDocument()
  })

  it('highlights operation batches, uses page-local completion counts and controlled server filters/pagination', () => {
    const onFiltersChange = vi.fn()
    const data = { ...fixturePage([fixtureTask(), fixtureTask({ id: 'done', status: 'succeeded', sourceName: '物理-fixture.pdf' })]), totalTasks: 46 }
    render(<MemoryRouter><TaskCenterView data={data} filters={DEFAULT_TASK_FILTERS} onFiltersChange={onFiltersChange}
      onOpenUpload={vi.fn()} onViewDetail={vi.fn()} onAction={vi.fn()} serverNowMs={FIXTURE_SERVER_NOW}
      formatters={fixtureFormatters} highlightedOperationId="operation-fixture" /></MemoryRouter>)
    expect(screen.getAllByLabelText('批次 operation-fixture')).toHaveLength(1)
    expect(screen.getByText('本次上传')).toBeInTheDocument()
    expect(screen.getByText('已完成 · 当前页')).toBeInTheDocument()
    expect(screen.getByText(/共 46 个任务/)).toHaveTextContent('批次可能跨页')
    fireEvent.change(screen.getByLabelText('任务状态'), { target: { value: 'attention' } })
    expect(onFiltersChange).toHaveBeenLastCalledWith({ ...DEFAULT_TASK_FILTERS, status: 'attention', page: 1 })
    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    expect(onFiltersChange).toHaveBeenLastCalledWith({ ...DEFAULT_TASK_FILTERS, page: 2 })
    expect(screen.queryByText(/Worker|rawdebug/)).not.toBeInTheDocument()
  })

  it('does not manufacture zero counts in an unconnected/loading view', () => {
    render(<TaskCenterView loading filters={DEFAULT_TASK_FILTERS} onFiltersChange={vi.fn()} onOpenUpload={vi.fn()}
      onViewDetail={vi.fn()} onAction={vi.fn()} serverNowMs={FIXTURE_SERVER_NOW} formatters={fixtureFormatters} />)
    expect(screen.getAllByText('—')).toHaveLength(4)
    expect(screen.getByRole('status')).toHaveTextContent('正在读取任务')
  })

  it('labels page-local filters without claiming a global filtered total or a globally empty list', () => {
    render(<TaskCenterView data={{ ...fixturePage([]), totalTasks: 80, pageLocalFilters: true }} filters={{ ...DEFAULT_TASK_FILTERS, kind: 'verify' }}
      onFiltersChange={vi.fn()} onOpenUpload={vi.fn()} onViewDetail={vi.fn()} onAction={vi.fn()}
      serverNowMs={FIXTURE_SERVER_NOW} formatters={fixtureFormatters} />)
    expect(screen.getByRole('status')).toHaveTextContent('只筛选当前页，不代表全部匹配结果')
    expect(screen.getByText('本页没有符合条件的任务')).toBeInTheDocument()
    expect(screen.getByText(/服务器列表共 80 个任务/)).toHaveTextContent('本页筛选前')
  })

  it('loads F3 slots only on the active detail tab and gives them one shared, descendant-aware scope', () => {
    const events = vi.fn(() => <div>F3 event fixture</div>)
    const requests = vi.fn(() => <div>F3 request fixture</div>)
    const view = render(<MemoryRouter><TaskDetailPanel open taskId="task-fixture" detail={fixtureDetail()} onClose={vi.fn()}
      formatters={fixtureFormatters} serverNowMs={FIXTURE_SERVER_NOW} slots={{ events, requests }} /></MemoryRouter>)
    expect(events).not.toHaveBeenCalled(); expect(requests).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('tab', { name: '日志' }))
    expect(events).toHaveBeenCalledWith({ jobId: 'task-fixture', operationId: 'operation-fixture', documentId: 'document-fixture', includeDescendants: true, poll: true })
    expect(requests).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('tab', { name: '模型请求' }))
    expect(screen.getByText('F3 request fixture')).toBeInTheDocument()
    expect(screen.queryByText('F3 event fixture')).not.toBeInTheDocument()
    view.rerender(<MemoryRouter><TaskDetailPanel open taskId="task-fixture" detail={fixtureDetail(fixtureTask({ status: 'succeeded' }))}
      onClose={vi.fn()} formatters={fixtureFormatters} serverNowMs={FIXTURE_SERVER_NOW} slots={{ events, requests }} /></MemoryRouter>)
    expect(requests).toHaveBeenLastCalledWith(expect.objectContaining({ poll: false }))
  })

  it('keeps F3 descendant request slots live when the parent has ended but a child is still active', () => {
    const requests = vi.fn(() => <div>F3 live descendant fixture</div>)
    const detail = fixtureDetail(fixtureTask({ status: 'succeeded', hasActiveDescendants: true }))
    render(<MemoryRouter><TaskDetailPanel open taskId="task-fixture" detail={detail} onClose={vi.fn()}
      formatters={fixtureFormatters} serverNowMs={FIXTURE_SERVER_NOW} slots={{ requests }} /></MemoryRouter>)
    fireEvent.click(screen.getByRole('tab', { name: '模型请求' }))
    expect(requests).toHaveBeenCalledWith(expect.objectContaining({ includeDescendants: true, poll: true }))
  })

  it('requires explicit possible-charge acknowledgement and preserves the retry key without native randomUUID', () => {
    const crypto = globalThis.crypto
    vi.stubGlobal('crypto', { getRandomValues: crypto.getRandomValues.bind(crypto) })
    const onConfirm = vi.fn()
    render(<TaskActionDialog task={fixtureTask({ status: 'interrupted', canRetry: true })} action="retry" onClose={vi.fn()} onConfirm={onConfirm} />)
    const button = screen.getByRole('button', { name: '仅重试失败部分' })
    expect(button).toBeDisabled()
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(button); fireEvent.click(button)
    expect(onConfirm).toHaveBeenCalledTimes(2)
    expect(onConfirm.mock.calls[0][0]).toMatchObject({ action: 'retry', taskId: 'task-fixture', failedUnitsOnly: true, acknowledgePossibleCharge: true })
    expect(onConfirm.mock.calls[0][0].clientIdempotencyKey).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
    expect(onConfirm.mock.calls[0][0].clientIdempotencyKey).toBe(onConfirm.mock.calls[1][0].clientIdempotencyKey)
  })

  it('also requires acknowledgement after an explicit backend possible-charge rejection for a failed task', () => {
    render(<TaskActionDialog task={fixtureTask({ status: 'failed', canRetry: true })} action="retry"
      requireChargeAcknowledgement onClose={vi.fn()} onConfirm={vi.fn()} />)
    expect(screen.getByRole('checkbox')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '仅重试失败部分' })).toBeDisabled()
    fireEvent.click(screen.getByRole('checkbox'))
    expect(screen.getByRole('button', { name: '仅重试失败部分' })).toBeEnabled()
  })
})
