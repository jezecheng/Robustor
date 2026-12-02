import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { VerificationPanel } from './VerificationPanel'
import { fixtureProblem } from './fixtures.test-support'
import type { VerificationOut } from '../../api/queries/answers'

const verified = (): VerificationOut => ({ id: 'verification-one', operation_id: 'operation-verify', job_id: 'job-verify', document_id: 'document-one', problem_id: 'problem-one', part_id: null,
  status: 'passed', content_revision: 3, answer_revision: 5, answer_field_versions: {}, opinions: [], summary: '已检查', is_stale: false, skip_reason: null, error: null,
  created_by: 'teacher', created_at: '2026-12-02T01:00:00Z', started_at: null, finished_at: null })
afterEach(cleanup)

describe('independent verification opinions', () => {
  it('does not present stale opinions or unpersisted inputs as a current pass', () => {
    render(<VerificationPanel problem={fixtureProblem({ verification: verified(), content_revision: 4 })} />)
    expect(screen.getByText(/意见已过期或存在未保存输入/)).toBeInTheDocument()
    expect(screen.queryByText('AI 校验通过')).not.toBeInTheDocument()
  })
  it('records a deliberate skip separately, without invoking verify or publishing', () => {
    const onVerify = vi.fn(), onSkip = vi.fn()
    render(<VerificationPanel problem={fixtureProblem()} onVerify={onVerify} onSkip={onSkip} />)
    fireEvent.click(screen.getByRole('button', { name: '明确跳过 AI 校验' }))
    expect(onSkip).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '记录跳过（不发布）' }))
    expect(onSkip).toHaveBeenCalledWith(null)
    expect(onVerify).not.toHaveBeenCalled()
  })
  it('prevents checking an answer with unpersisted edits', () => {
    render(<VerificationPanel problem={fixtureProblem()} unsaved onVerify={vi.fn()} onSkip={vi.fn()} />)
    expect(screen.getByRole('button', { name: '可选 AI 校验已保存答案' })).toBeDisabled()
    expect(screen.getByRole('button', { name: '明确跳过 AI 校验' })).toBeDisabled()
  })
  it('does not revive a previous passed POST response after the saved receipt becomes stale', () => {
    render(<VerificationPanel problem={fixtureProblem({ verification: { ...verified(), is_stale: true } })} latest={verified()} />)
    expect(screen.queryByText('AI 校验通过')).not.toBeInTheDocument()
    expect(screen.getByText(/意见已过期/)).toBeInTheDocument()
  })
})
