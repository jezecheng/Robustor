import '@testing-library/jest-dom/vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { UsageSummaryCards } from './UsageSummaryCards'
import { UsageTrend } from './UsageTrend'
import { summaryFixture } from './__tests__/fixtures'

afterEach(cleanup)
describe('four usage cards and secondary trend', () => {
  it('has exactly four cards, distinct operation counts and separately denominated costs', () => {
    render(<UsageSummaryCards totals={summaryFixture().totals} />)
    expect(screen.getAllByRole('heading', { level: 2 })).toHaveLength(4)
    expect(screen.getByText('覆盖 2 次老师操作')).toBeInTheDocument()
    expect(screen.getByText('真实 HTTP 尝试 3 · 历史逻辑记录 1')).toBeInTheDocument()
    expect(screen.getByText('CNY 0.002')).toBeInTheDocument()
    expect(screen.getByText('USD 0.005')).toBeInTheDocument()
    expect(screen.queryByText(/0\.007/)).not.toBeInTheDocument()
    expect(screen.getByText('1,200')).toBeInTheDocument()
    expect(screen.getByText('300 / 50')).toBeInTheDocument()
  })

  it('does not flash zero totals while loading or when all usage is unknown', () => {
    const view = render(<UsageSummaryCards loading />)
    expect(screen.getByRole('status')).toHaveTextContent('正在汇总')
    expect(screen.queryByText('0')).not.toBeInTheDocument()
    const totals = { ...summaryFixture().totals, total_tokens: null, prompt_tokens: null, completion_tokens: null, cached_tokens: null, reasoning_tokens: null, costs: [] }
    view.rerender(<UsageSummaryCards totals={totals} />)
    expect(within(screen.getByRole('region', { name: '总 Token 汇总' })).getByText('—')).toBeInTheDocument()
    expect(within(screen.getByRole('region', { name: '估算费用汇总' })).getByText('—')).toBeInTheDocument()
  })

  it('keeps trend collapsed and marks unknown buckets instead of plotting fake zeroes', () => {
    const { container } = render(<UsageTrend series={summaryFixture().series!} bucket="day" />)
    expect(container.querySelector('details')).not.toHaveAttribute('open')
    expect(container.querySelectorAll('.obs-chart-unknown')).toHaveLength(1)
    expect(container.querySelector('svg')).toHaveAccessibleName(/未知值为虚线标记/)
  })
})
