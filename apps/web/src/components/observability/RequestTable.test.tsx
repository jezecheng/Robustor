import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/client'
import { PureRequestTable, type PureRequestTableProps } from './RequestTable'
import { requestFixture, REQUEST_ID } from './__tests__/fixtures'

afterEach(cleanup)
function tableProps(overrides: Partial<PureRequestTableProps> = {}): PureRequestTableProps {
  return { data: { items: [requestFixture()], total: 51, page: 1, size: 20 }, page: 1, size: 20, onPage: vi.fn(), onSize: vi.fn(), ...overrides }
}

describe('shared request table fixtures', () => {
  it('separates HTTP and business failures, and uses GMT+8 for offset timestamps', () => {
    render(<PureRequestTable {...tableProps({ data: { items: [requestFixture({ request_started_at: '2026-12-01T23:30:00-08:00', business_status: 'parse_failed' })], total: 1, page: 1, size: 20 } })} />)
    expect(screen.getByText('2026-12-02 15:30:00')).toBeInTheDocument()
    expect(screen.getByText('HTTP 成功')).toBeInTheDocument()
    expect(screen.getByText('解析失败')).toBeInTheDocument()
    expect(screen.getByText('第 2 次尝试')).toBeInTheDocument()
    expect(screen.getByText(/数学期末试卷.*第 12 题/)).toBeInTheDocument()
  })

  it('shows unknown values as dashes and does not fabricate legacy attempts or provider IDs', () => {
    const request = requestFixture({ record_kind: 'legacy_logical', attempt_no: 1, usage_known: null, total_tokens: 0, prompt_tokens: 0, completion_tokens: 0, request_started_at: null, request_finished_at: null, latency_ms: 0, has_debug: false })
    render(<PureRequestTable {...tableProps({ data: { items: [request], total: 1, page: 1, size: 20 } })} />)
    const row = screen.getAllByRole('row')[1]
    const cells = within(row).getAllByRole('cell')
    expect(cells.slice(6, 11).map((cell) => cell.textContent)).toEqual(['—', '—', '—', '—', '—'])
    expect(screen.getByText('历史逻辑记录 · 尝试次数未知')).toBeInTheDocument()
    expect(screen.queryByText('第 1 次尝试')).not.toBeInTheDocument()
    expect(screen.queryByText('provider-request-1')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /下载请求.*调试 ZIP/ })).toBeDisabled()
  })

  it('renders a detail slot only after expansion and keeps keyboard state explicit', () => {
    const detail = vi.fn(() => <div>懒加载详情插槽</div>)
    render(<PureRequestTable {...tableProps({ renderDetail: detail })} />)
    expect(detail).not.toHaveBeenCalled()
    const button = screen.getByRole('button', { name: `展开请求 ${REQUEST_ID} 详情` })
    expect(button).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(button)
    expect(detail).toHaveBeenCalledTimes(1)
    expect(screen.getByText('懒加载详情插槽')).toBeInTheDocument()
    expect(button).toHaveAttribute('aria-expanded', 'true')
    fireEvent.click(button)
    expect(screen.queryByText('懒加载详情插槽')).not.toBeInTheDocument()
  })

  it('opens the frontend debug route, never a bare protected API URL', () => {
    const download = vi.fn()
    render(<PureRequestTable {...tableProps({ onDownload: download })} />)
    const link = screen.getByRole('link', { name: /新窗口调试请求/ })
    expect(link).toHaveAttribute('href', `/debug/requests/${REQUEST_ID}`)
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    fireEvent.click(screen.getByRole('button', { name: /下载请求.*调试 ZIP/ }))
    expect(download).toHaveBeenCalledWith(REQUEST_ID)
  })

  it('supports server pagination and disables pending page actions', () => {
    const props = tableProps()
    const view = render(<PureRequestTable {...props} />)
    expect(screen.getByText('第 1 / 3 页 · 共 51 条')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    expect(props.onPage).toHaveBeenCalledWith(2)
    fireEvent.change(screen.getByLabelText('请求每页条数'), { target: { value: '50' } })
    expect(props.onSize).toHaveBeenCalledWith(50)
    view.rerender(<PureRequestTable {...props} fetching placeholder page={2} />)
    expect(screen.getByRole('button', { name: '下一页' })).toBeDisabled()
    expect(screen.getByText(/暂显示上一页记录/)).toBeInTheDocument()
  })

  it('has loading, empty and permission-error states without promising an AI call', () => {
    const view = render(<PureRequestTable {...tableProps({ data: undefined, loading: true })} />)
    expect(screen.getByRole('status')).toHaveTextContent('正在读取模型请求')
    view.rerender(<PureRequestTable {...tableProps({ data: { items: [], total: 0, page: 1, size: 20 } })} />)
    expect(screen.getByText('此筛选下暂无模型请求')).toBeInTheDocument()
    view.rerender(<PureRequestTable {...tableProps({ data: undefined, error: new ApiError('forbidden', 403) })} />)
    expect(screen.getByRole('alert')).toHaveTextContent('仅老师可查看')
    expect(screen.queryByText('此筛选下暂无模型请求')).not.toBeInTheDocument()
  })
})
