import '@testing-library/jest-dom/vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import type { FieldMetaOut } from '../../api/queries/workflow'
import { FieldProvenance } from './FieldProvenance'

afterEach(cleanup)
describe('independent field provenance', () => {
  it('shows nested-field sources instead of treating an entire module as unknown or manually locked', () => {
    render(<FieldProvenance path="thinking" meta={{
      'thinking.method': { source: 'manual', version: 7, locked: false, updated_at: '2026-12-02T01:00:00Z' } as FieldMetaOut,
      'thinking.breakthrough': { source: 'ai', version: 5, locked: false } as FieldMetaOut,
    }} />)
    const source = screen.getByText(/混合来源（人工修改 \/ AI 生成）/)
    expect(source).toHaveTextContent('v7')
    expect(source).not.toHaveTextContent('已 Lock')
    expect(source).toHaveAttribute('title', '更新时间（GMT+8）：2026-12-02 09:00:00')
  })
  it('distinguishes a single locked small question from a locked root module', () => {
    render(<FieldProvenance path="answer" meta={{ 'parts/part-a/answer': { source: 'manual', version: 5, locked: true } as FieldMetaOut }} />)
    expect(screen.getByText(/部分字段 \/ 小问已 Lock/)).toBeInTheDocument()
  })
})
