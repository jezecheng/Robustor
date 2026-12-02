import { describe, expect, it } from 'vitest'
import { affectedLockedPaths, canGeneratePath, lockCovers, lockedByPaths } from '../exam/locks'
import { fixtureMultipart, fixtureProblem } from './fixtures.test-support'
import { acceptSavedDraft, addDraftPart, analysisPatch, contentPatch, draftDirty, draftLockedPaths, draftProblem, editDraft, newDraft, rebaseDraft, removeDraftPart } from './draft'
import { moveProblem } from './structure'
import type { FieldMetaOut } from '../../api/queries/workflow'

const locked = { locked: true, version: 5, source: 'manual' } as FieldMetaOut

describe('workbench sparse field patches', () => {
  it('sends only the edited field; no unknown fields or existing parts are replaced', () => {
    const original = fixtureMultipart()
    const draft = editDraft(newDraft(original), 'parts/part-a/answer', 'Edited A')
    expect(analysisPatch(draft, 5)).toEqual({ expected_revision: 5, parts: [{ part_id: 'part-a', answer: 'Edited A' }] })
    expect(contentPatch(draft, 5)).toBeNull()
    expect(draftProblem(draft).analysis?.parts?.find((part) => part.part_id === 'part-b')?.answer).toBe('B')
    expect(draftProblem(draft).analysis?.parts?.find((part) => part.part_id === 'part-a')?.compat_part_analysis).toBe('preserve-a')
    expect(original.analysis?.parts?.find((part) => part.part_id === 'part-a')?.answer).toBe('A')
    expect(draftProblem(draft).analysis?.compat_root).toEqual({ keep: true })
  })

  it('nested PATCH preserves unedited prerequisites, thinking and difficulty metadata', () => {
    let draft = editDraft(newDraft(fixtureProblem()), 'knowledge.direct', [])
    draft = editDraft(draft, 'thinking.method', '新方法')
    draft = editDraft(draft, 'difficulty.reason', '新原因')
    expect(analysisPatch(draft, 5)).toEqual({ expected_revision: 5, knowledge: { direct: [] }, thinking: { method: '新方法' }, difficulty: { reason: '新原因' } })
    expect(draftProblem(draft).analysis?.knowledge?.prerequisites).toEqual(['有理数'])
    expect(draftProblem(draft).analysis?.knowledge?.compat_knowledge).toBe('preserve')
  })

  it('renaming printed question numbers keeps problem and part identities', () => {
    let draft = editDraft(newDraft(fixtureMultipart()), 'content.number', '99')
    draft = editDraft(draft, 'parts/part-b/content.number', '99')
    expect(contentPatch(draft, 5)).toEqual({ expected_revision: 5, number: '99', parts: [{ part_id: 'part-b', number: '99' }] })
    const result = draftProblem(draft)
    expect(result.id).toBe('problem-one')
    expect(result.content?.parts?.map((part) => part.part_id)).toEqual(['part-a', 'part-b'])
    expect(result.analysis?.parts?.find((part) => part.part_id === 'part-b')?.answer).toBe('B')
  })

  it('future child-add UI prototype preserves new typed input; it is not a production API implementation', () => {
    let draft = addDraftPart(newDraft(fixtureMultipart()), 'new-part')
    draft = editDraft(draft, 'parts/new-part/content.stem', 'New stem')
    draft = editDraft(draft, 'parts/new-part/content.number', '21')
    expect(contentPatch(draft, 5)?.parts).toEqual([{ part_id: 'new-part', number: '21', title: null, stem: 'New stem', options: [] }])
    draft = removeDraftPart(draft, 'part-a')
    expect(contentPatch(draft, 5)?.remove_part_ids).toEqual(['part-a'])
    expect(draftProblem(draft).content?.parts?.map((part) => part.part_id)).toEqual(['part-b', 'new-part'])
  })

  it('clears only a successful save area, preserving remaining local analysis on later failure', () => {
    let draft = editDraft(newDraft(fixtureProblem()), 'content.stem', 'new stem')
    draft = editDraft(draft, 'answer', 'new answer')
    draft = acceptSavedDraft(draft, fixtureProblem({ revision: 6 }), 'content')
    expect(contentPatch(draft, 6)).toBeNull()
    expect(analysisPatch(draft, 6)).toEqual({ expected_revision: 6, answer: 'new answer' })
    expect(draftDirty(draft)).toBe(true)
  })

  it('requires a real revision >=1 and never fabricates revision 0', () => {
    const draft = editDraft(newDraft(fixtureProblem()), 'answer', 'new answer')
    for (const revision of [0, -1, 1.5, NaN]) expect(() => analysisPatch(draft, revision)).toThrow()
    expect(analysisPatch(draft, 1)?.expected_revision).toBe(1)
  })

  it('rebases only when explicitly called; refuses rematching a deleted part by position', () => {
    const draft = editDraft(newDraft(fixtureMultipart()), 'parts/part-a/answer', 'local')
    expect(rebaseDraft(draft, fixtureMultipart({ revision: 12 })).analysis).toEqual(draft.analysis)
    const removed = fixtureMultipart({ content: { ...fixtureMultipart().content!, parts: [fixtureMultipart().content!.parts![1]] } })
    expect(() => rebaseDraft(draft, removed)).toThrow('已被移除')
  })

  it('going back to the originally read value removes that edit', () => {
    const base = fixtureProblem()
    const draft = editDraft(editDraft(newDraft(base), 'answer', 'new'), 'answer', base.analysis!.answer)
    expect(draftDirty(draft)).toBe(false)
  })
})

describe('explicit module and part locks', () => {
  it('root module covers root and every same-module part but no unrelated field', () => {
    expect(lockCovers('answer', 'parts/part-a/answer')).toBe(true)
    expect(lockCovers('answer', 'parts/part-b/answer')).toBe(true)
    expect(lockCovers('answer', 'parts/part-a/steps')).toBe(false)
    expect(lockCovers('knowledge.direct', 'parts/part-a/knowledge.prerequisites')).toBe(false)
    expect(lockCovers('content.stem', 'parts/part-a/content.stem')).toBe(true)
  })

  it('single part lock protects only that part, not siblings or the root', () => {
    const meta = { 'parts/part-a/answer': locked }
    expect(lockedByPaths(meta, 'parts/part-a/answer')).toEqual(['parts/part-a/answer'])
    expect(lockedByPaths(meta, 'parts/part-b/answer')).toEqual([])
    expect(lockedByPaths(meta, 'answer')).toEqual([])
  })

  it('locked manual edits require confirmation for exact and inherited locks without unlocking', () => {
    const base = fixtureMultipart({ field_meta: { answer: locked, 'parts/part-a/answer': locked } })
    const draft = editDraft(newDraft(base), 'parts/part-a/answer', 'manual')
    expect(draftLockedPaths(draft)).toEqual(['answer', 'parts/part-a/answer'])
    expect(analysisPatch(draft, 5, draftLockedPaths(draft))).toEqual({ expected_revision: 5, parts: [{ part_id: 'part-a', answer: 'manual' }], confirmed_locked_paths: ['answer', 'parts/part-a/answer'] })
    expect(base.field_meta?.answer.locked).toBe(true)
    expect(affectedLockedPaths(base.field_meta, ['steps'])).toEqual([])
  })

  it('content.parts lock covers child content and deletion, not child answers', () => {
    expect(lockCovers('content.parts', 'parts/part-a/content.stem')).toBe(true)
    expect(lockCovers('content.parts', 'parts/part-a/answer')).toBe(false)
    const draft = removeDraftPart(newDraft(fixtureMultipart({ field_meta: { 'content.parts': locked } })), 'part-a')
    expect(draftLockedPaths(draft)).toEqual(['content.parts'])
  })
  it('does not submit a derived root answer when all retained part answers are locked', () => {
    const problem = fixtureMultipart({ field_meta: { 'parts/part-a/answer': locked, 'parts/part-b/answer': locked } })
    expect(canGeneratePath(problem, 'answer')).toBe(false)
    expect(canGeneratePath(problem, 'steps')).toBe(true)
    expect(canGeneratePath(fixtureMultipart({ field_meta: { 'parts/part-a/answer': locked } }), 'answer')).toBe(true)
    expect(canGeneratePath(fixtureMultipart({ field_meta: { 'parts/part-a/steps': locked, 'parts/part-b/steps': locked } }), 'steps')).toBe(false)
    expect(canGeneratePath(problem, 'parts/removed-part/answer')).toBe(false)
  })
})

describe('presentation order', () => {
  it('moves only order, not stable ID or printed number, even with duplicate numbers', () => {
    const first = fixtureProblem({ id: 'one', number: '7' })
    const second = fixtureProblem({ id: 'two', number: '7' })
    const moved = moveProblem([first, second], first.id, 1)
    expect(moved.map((problem) => [problem.id, problem.number])).toEqual([['two', '7'], ['one', '7']])
    expect(first.number).toBe('7')
    expect(moveProblem(moved, 'two', -1)).toBe(moved)
  })
})
