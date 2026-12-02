import { describe, expect, it } from 'vitest'
import { anchoredServerNow, elapsedTaskSeconds, taskPollInterval, taskProgressView } from './taskProgress'
import { groupTaskCards } from './taskView'
import { FIXTURE_SERVER_NOW, fixtureTask } from './taskFixtures.test-support'

describe('task progress and clock (presentation fixtures)', () => {
  it('restores server progress immediately and keeps a matching run monotonic', () => {
    const task = fixtureTask()
    const first = taskProgressView(task)
    expect(first.value).toBe(0.64)
    expect(taskProgressView({ ...task, estimate: { ...task.estimate, displayProgress: 0.4 } }, first.memory).value).toBe(0.64)
    expect(taskProgressView({ ...task, runId: 'run-fixture-2', estimate: { ...task.estimate, displayProgress: 0.1 } }, first.memory).value).toBe(0.1)
  })

  it('caps running progress at 98%, and queued progress remains 0%', () => {
    const task = fixtureTask()
    expect(taskProgressView({ ...task, estimate: { ...task.estimate, displayProgress: 1 } }).value).toBe(0.98)
    expect(taskProgressView({ ...task, status: 'queued' }).value).toBe(0)
  })

  it('does not manufacture percentages from real units when the estimate quality/progress is unknown', () => {
    const task = fixtureTask()
    expect(taskProgressView({ ...task, estimate: { ...task.estimate, quality: 'unknown' } })).toMatchObject({ mode: 'unknown', value: null })
    expect(taskProgressView({ ...task, estimate: { ...task.estimate, displayProgress: null } }).value).toBeNull()
    expect(taskProgressView({ ...task, estimate: { ...task.estimate, displayProgress: NaN } }).value).toBeNull()
  })

  it.each(['partial_failed', 'failed', 'cancelled', 'interrupted'] as const)('%s is terminal, not successful 100%', (status) => {
    expect(taskProgressView(fixtureTask({ status }))).toMatchObject({ mode: 'terminal', value: null })
  })

  it('only backend succeeded status may display 100%', () => {
    expect(taskProgressView(fixtureTask({ status: 'succeeded' }))).toMatchObject({ mode: 'succeeded', value: 1 })
    expect(taskProgressView(fixtureTask({ status: 'cancel_requested' })).value).toBe(0.64)
  })

  it('derives elapsed from execution start rather than creation/queue time and survives client clock skew/refresh', () => {
    const task = fixtureTask()
    const firstAnchor = { serverNowMs: FIXTURE_SERVER_NOW, receivedAtMs: 123 }
    const now = anchoredServerNow(firstAnchor, 2123)
    expect(elapsedTaskSeconds(task, now)).toBe(62)
    const refreshedAnchor = { serverNowMs: now, receivedAtMs: 9_999_999 }
    expect(elapsedTaskSeconds(task, anchoredServerNow(refreshedAnchor, 9_999_999))).toBe(62)
    expect(elapsedTaskSeconds({ ...task, status: 'succeeded', timing: { ...task.timing, finishedAtMs: FIXTURE_SERVER_NOW } }, now + 999_000)).toBe(60)
  })

  it('stops terminal polling and reduces active polling when the page is hidden', () => {
    expect(taskPollInterval(true, true)).toBe(2500)
    expect(taskPollInterval(true, false)).toBe(15000)
    expect(taskPollInterval(false, true)).toBe(false)
  })

  it('groups manual retries beneath the original operation and keeps unrelated missing-operation rows separate', () => {
    const tasks = [
      fixtureTask({ id: 'one' }), fixtureTask({ id: 'two', operationId: 'retry-operation', rootOperationId: 'operation-fixture' }),
      fixtureTask({ id: 'legacy-one', operationId: null }), fixtureTask({ id: 'legacy-two', operationId: null }), fixtureTask({ id: 'one' }),
    ]
    const groups = groupTaskCards(tasks)
    expect(groups).toHaveLength(3)
    expect(groups[0].tasks).toHaveLength(2)
    expect(groups[0].operationIds).toEqual(['operation-fixture', 'retry-operation'])
    expect(groups[1].operationId).toBeNull()
    expect(groups[2].operationId).toBeNull()
  })
})
