import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { PartPanel } from './PartPanel'
import { ContentEditor } from './ContentEditor'
import { fixtureMultipart } from './fixtures.test-support'

afterEach(cleanup)
describe('small-question panels and unsupported structure actions', () => {
  it('does not mount a closed part editor, and mounts it when the native panel opens', () => {
    const { container } = render(<PartPanel id="part-a" title="小问 A">{() => <input aria-label="small answer" value="preserved" readOnly />}</PartPanel>)
    expect(screen.queryByLabelText('small answer')).not.toBeInTheDocument()
    const details = container.querySelector('details')!
    details.open = true
    fireEvent(details, new Event('toggle'))
    expect(screen.getByLabelText('small answer')).toHaveValue('preserved')
  })
  it('clearly disables unsupported child-add without pretending a new part was persisted', () => {
    const onEdit = vi.fn()
    render(<ContentEditor problem={fixtureMultipart()} onEdit={onEdit} onLock={vi.fn()} onRemovePart={vi.fn()} />)
    const add = screen.getByRole('button', { name: '添加小问（暂不支持）' })
    expect(add).toBeDisabled()
    fireEvent.click(add)
    expect(onEdit).not.toHaveBeenCalled()
    expect(screen.getByText(/专用 DTO \/ 接口，当前不支持/)).toBeInTheDocument()
  })
})
