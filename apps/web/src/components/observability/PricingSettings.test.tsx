import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/client'
import { PricingEditor, pricingDraft, pricingInput } from './PricingSettings'
import { pricingFixture } from './__tests__/fixtures'

afterEach(cleanup)
describe('pricing editor snapshots', () => {
  it('keeps unknown rates null, known zero as zero, and sends the expected revision', () => {
    const pricing = pricingFixture()
    const draft = { ...pricingDraft(pricing), input: '', output: '0', cached: '0.00123456789', currency: 'usd' }
    const input = pricingInput(draft, pricing)
    expect(input.input_per_million).toBeNull()
    expect(input.output_per_million).toBe('0')
    expect(input.cached_input_per_million).toBe('0.00123456789')
    expect(input.currency).toBe('USD')
    expect(input.expected_revision).toBe(3)
    expect(input.billing_policy?.cached_input).toBe('separate')
  })

  it('rejects negative/non-finite prices and ambiguous currencies without substituting zero', () => {
    const draft = pricingDraft(pricingFixture())
    for (const input of ['-1', 'Infinity', 'NaN', '1e999']) expect(() => pricingInput({ ...draft, input })).toThrow()
    expect(() => pricingInput({ ...draft, currency: '元' })).toThrow(/币种/)
    expect(() => pricingInput({ ...draft, model: '' })).toThrow(/模型/)
  })

  it('preserves local edits on revision conflicts and disables saves in flight', () => {
    const save = vi.fn()
    const view = render(<PricingEditor pricing={pricingFixture()} onSave={save} onCancel={() => {}} />)
    fireEvent.change(screen.getByLabelText('输入 / 百万 Token'), { target: { value: '9.99' } })
    fireEvent.click(screen.getByRole('button', { name: '保存价格' }))
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ input_per_million: '9.99', expected_revision: 3 }))
    view.rerender(<PricingEditor pricing={pricingFixture()} onSave={save} onCancel={() => {}} error={new ApiError('conflict', 409)} />)
    expect(screen.getByLabelText('输入 / 百万 Token')).toHaveValue('9.99')
    expect(screen.getByRole('alert')).toHaveTextContent('本地输入未被覆盖')
    view.rerender(<PricingEditor pricing={pricingFixture()} onSave={save} onCancel={() => {}} pending />)
    expect(screen.getByRole('button', { name: '保存中…' })).toBeDisabled()
  })

  it('explains replacement subset billing and historic immutability', () => {
    render(<PricingEditor onSave={() => {}} onCancel={() => {}} />)
    expect(screen.getByText(/已有价格快照与历史费用不会重算/)).toBeInTheDocument()
    expect(screen.getByText(/不是在完整输入.*再次相加/)).toBeInTheDocument()
  })
})
