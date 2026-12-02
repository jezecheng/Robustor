import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { EventLogContent } from './EventLogViewer'
import { eventFixture } from './__tests__/fixtures'

afterEach(cleanup)
describe('teacher-facing event history', () => {
  it('does not scroll a teacher back to the bottom while they read history', () => {
    const events = [eventFixture(1), eventFixture(2)]
    const view = render(<EventLogContent events={events} active />)
    const scroller = screen.getByRole('region', { name: '任务事件历史' })
    Object.defineProperties(scroller, { scrollHeight: { configurable: true, value: 1000 }, clientHeight: { configurable: true, value: 100 } })
    scroller.scrollTop = 200
    fireEvent.scroll(scroller)
    view.rerender(<EventLogContent events={[...events, eventFixture(3)]} active />)
    expect(scroller.scrollTop).toBe(200)
    expect(screen.getByText(/有 1 条新事件/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '查看最新事件（1）' }))
    expect(scroller.scrollTop).toBe(1000)
  })

  it('highlights warnings/errors and lets users search or filter without exposing model payloads', () => {
    const events = [eventFixture(1), eventFixture(2, { level: 'warning', message: '部分题目需要核对', data: { next_step: '进入校验台', raw_response: 'raw result', api_key: 'sk-fixture-secret-123' } }), eventFixture(3, { event_type: 'model_response', message: 'do not show raw model output' })]
    const { container } = render(<EventLogContent events={events} />)
    expect(container.querySelector('[data-level="warning"]')).toHaveTextContent('部分题目需要核对')
    expect(screen.getByText('下一步：进入校验台')).toBeInTheDocument()
    expect(screen.queryByText('do not show raw model output')).not.toBeInTheDocument()
    expect(screen.getByText(/模型响应已留存/)).toBeInTheDocument()
    expect(container.textContent).not.toContain('sk-fixture-secret-123')
    fireEvent.click(screen.getByLabelText('只看提醒与错误'))
    expect(screen.queryByText('阶段事件 1')).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('搜索日志'), { target: { value: '不存在的关键词' } })
    expect(screen.getByText('没有匹配的日志')).toBeInTheDocument()
  })

  it('counts new child events using global IDs even if their local seq is lower', () => {
    const parent = eventFixture(20, { id: 200, job_id: 'parent' })
    const view = render(<EventLogContent events={[parent]} />)
    const scroller = screen.getByRole('region', { name: '任务事件历史' })
    Object.defineProperties(scroller, { scrollHeight: { configurable: true, value: 1000 }, clientHeight: { configurable: true, value: 100 } })
    scroller.scrollTop = 100
    fireEvent.scroll(scroller)
    view.rerender(<EventLogContent events={[parent, eventFixture(1, { id: 201, job_id: 'child' })]} />)
    expect(screen.getByText(/有 1 条新事件/)).toBeInTheDocument()
    expect(screen.getByText('任务 child')).toBeInTheDocument()
    expect(scroller.scrollTop).toBe(100)
  })

  it('shows GMT+8 timestamps and explicitly offers remaining pages', () => {
    render(<EventLogContent events={[eventFixture()]} hasMore onReadMore={() => {}} />)
    expect(screen.getByText('2026-12-02 09:30:00')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '继续读取剩余事件' })).toBeInTheDocument()
    expect(screen.getByText(/自动更新已停止/)).toBeInTheDocument()
  })
})
