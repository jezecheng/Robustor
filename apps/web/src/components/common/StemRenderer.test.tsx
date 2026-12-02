import '@testing-library/jest-dom/vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { StemRenderer } from './StemRenderer'
import { markdownTableCells, splitStemBlocks } from './markdownTable'

afterEach(cleanup)

describe('real Markdown table recognition', () => {
  it('does not turn absolute-value formulas into a table', () => {
    const { container } = render(<StemRenderer content={'求 $|x|+|y|$ 的值。'} parseHeader={false} />)
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(container.querySelector('.katex')).not.toBeNull()
    expect(splitStemBlocks('$|x|+|y|$')).toEqual([{ type: 'text', value: '$|x|+|y|$' }])
  })
  it('requires a header plus a matching delimiter row, not merely pipes', () => {
    render(<StemRenderer content={'A | B\n1 | 2'} parseHeader={false} />)
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })
  it('renders a real table and keeps math-internal pipes inside one cell', () => {
    const raw = '前文\n\n| 表达式 | 数值 |\n| --- | --- |\n| $|x|+|y|$ | 2 |\n\n后文'
    render(<StemRenderer content={raw} parseHeader={false} />)
    expect(screen.getAllByRole('columnheader')).toHaveLength(2)
    expect(screen.getAllByRole('cell')).toHaveLength(2)
    expect(screen.getByText('前文')).toBeInTheDocument()
    expect(screen.getByText('后文')).toBeInTheDocument()
  })
  it('ignores escaped pipes, code spans, LaTeX math delimiters and fenced math blocks', () => {
    expect(markdownTableCells('| A\\|B | `a|b` | \\( |x| \\) |')).toEqual(['A\\|B', '`a|b`', '\\( |x| \\)'])
    const raw = '$$\n| x | y |\n| --- | --- |\n$$'
    expect(splitStemBlocks(raw).every((block) => block.type === 'text')).toBe(true)
    expect(splitStemBlocks('```\n| A | B |\n| --- | --- |\n```').every((block) => block.type === 'text')).toBe(true)
  })
  it('does not corrupt LaTeX commands beginning with n', () => {
    const { container } = render(<StemRenderer content={'$\\nabla f$'} />)
    expect(container.querySelector('.katex')?.textContent).toContain('∇')
    expect(container.textContent).not.toContain('abla')
  })
  it('plain English text preserves blanks without invoking KaTeX', () => {
    const { container } = render(<StemRenderer content={'First __21__ and (22) ____.'} textMode="plain" parseHeader={false} />)
    expect(container.textContent).toBe('First __21__ and (22) ____.')
    expect(container.querySelector('.katex')).toBeNull()
  })
})
