import '@testing-library/jest-dom/vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { RecognitionOut } from '../../api/queries/answers'
import type { FieldMetaOut } from '../../api/queries/workflow'
import { fixtureMultipart } from './fixtures.test-support'
import { AnswerCandidateEditor } from './AnswerCandidateEditor'

const recognition = (): RecognitionOut => ({ id: 'recognition-one', operation_id: 'operation-ocr', job_id: 'job-ocr', document_id: 'document-one', problem_id: 'problem-one', part_id: null,
  status: 'succeeded', source: 'ocr', content_revision: 3, expected_revision: 5, evidence: [], candidates: [{ candidate_id: 'candidate-one', evidence_id: null, problem_id: null, part_id: null, number: '1', answer_latex: 'OCR原答案', answer_text: '', confidence: null, note: '题号重复', match_status: 'ambiguous', content_revision: 3, expected_revision: 5 }],
  notes: '', error: null, created_by: 'teacher', created_at: '2026-12-02T01:00:00Z', started_at: null, finished_at: null, applied_at: null })
afterEach(cleanup)

describe('OCR candidate editor (UI boundary, not a fake production backend)', () => {
  it('requires an explicit stable part binding and locked-block confirmation, not printed number matching', async () => {
    const onApply = vi.fn().mockResolvedValue(undefined)
    render(<AnswerCandidateEditor recognition={recognition()} problem={fixtureMultipart({ field_meta: { answer: { locked: true, source: 'manual', version: 5 } as FieldMetaOut } })} onApply={onApply} onDirtyChange={vi.fn()} />)
    expect(screen.getByRole('button', { name: '确认绑定并应用候选' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('OCR 候选 1 绑定目标'), { target: { value: 'part-b' } })
    fireEvent.click(screen.getByRole('checkbox', { name: /我已核对原图/ }))
    expect(screen.getByRole('button', { name: '确认绑定并应用候选' })).toBeDisabled()
    fireEvent.click(screen.getByRole('checkbox', { name: /确认人工修改/ }))
    fireEvent.click(screen.getByRole('button', { name: '确认绑定并应用候选' }))
    await screen.findByRole('button', { name: '候选应用成功（仍是草稿）' })
    expect(onApply).toHaveBeenCalledWith({ binding: { candidate_id: 'candidate-one', problem_id: 'problem-one', part_id: 'part-b', expected_revision: 5 }, editedLatex: 'OCR原答案', confirmedLockedPaths: ['answer'] })
  })
  it('never drops an edited LaTeX value in order to submit the original M0 candidate', () => {
    const onApply = vi.fn()
    render(<AnswerCandidateEditor recognition={recognition()} problem={fixtureMultipart()} onApply={onApply} onDirtyChange={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('OCR 候选 1 绑定目标'), { target: { value: 'part-a' } })
    fireEvent.click(screen.getByRole('checkbox', { name: /我已核对原图/ }))
    fireEvent.change(screen.getByLabelText('OCR 候选 1 LaTeX'), { target: { value: '人工校正值' } })
    expect(screen.getByRole('button', { name: '确认绑定并应用候选' })).toBeDisabled()
    expect(screen.getByLabelText('OCR 候选 1 LaTeX')).toHaveValue('人工校正值')
    expect(onApply).not.toHaveBeenCalled()
    expect(screen.getByText(/不会丢弃校正后偷偷应用原候选/)).toBeInTheDocument()
  })
  it('refuses to apply a candidate based on an older content revision', () => {
    render(<AnswerCandidateEditor recognition={recognition()} problem={fixtureMultipart({ content_revision: 4 })} onApply={vi.fn()} onDirtyChange={vi.fn()} />)
    fireEvent.change(screen.getByLabelText('OCR 候选 1 绑定目标'), { target: { value: 'part-a' } })
    fireEvent.click(screen.getByRole('checkbox', { name: /我已核对原图/ }))
    expect(screen.getByRole('button', { name: '确认绑定并应用候选' })).toBeDisabled()
    expect(screen.getByText(/候选依据的题目内容已过期/)).toBeInTheDocument()
  })
})
