/** Explicit presentation fixtures. Never imported by production pages or gateways. */
import type { TaskCardView, TaskDetailView, TaskFormatters, TaskPageView } from './taskView'
import { groupTaskCards, isTaskActive } from './taskView'

export const FIXTURE_SERVER_NOW = Date.UTC(2026, 11, 2, 2, 30)
export const fixtureFormatters: TaskFormatters = {
  dateTime: () => '12-02 10:30',
  duration: (seconds) => `${Math.floor(seconds)} 秒`,
}
export function fixtureTask(patch: Partial<TaskCardView> = {}): TaskCardView {
  return {
    id: 'task-fixture', operationId: 'operation-fixture', rootOperationId: null, runId: 'run-fixture-1', kind: 'ingest',
    sourceName: '数学-fixture.pdf', subjectLabel: '数学', status: 'running', stageLabel: '提取题目',
    documentId: 'document-fixture', documentPublication: 'draft', reviewReady: false,
    work: { unitLabel: '页', total: 10, succeeded: 4, failed: 1, skipped: 1 }, problemCount: 27, queuePosition: null,
    timing: { queuedAtMs: FIXTURE_SERVER_NOW - 120_000, startedAtMs: FIXTURE_SERVER_NOW - 60_000,
      finishedAtMs: null, sampledAtMs: FIXTURE_SERVER_NOW, elapsedSeconds: 60, queueWaitSeconds: 60 },
    estimate: { quality: 'history', displayProgress: 0.64, realProgress: 0.6, remainingLowSeconds: 120,
      remainingHighSeconds: 240, estimatedStartAtMs: null, estimatedFinishAtMs: FIXTURE_SERVER_NOW + 240_000, sampleCount: 23 },
    error: null, canCancel: true, canRetry: false, ...patch,
  }
}
export function fixturePage(tasks = [fixtureTask()]): TaskPageView {
  return { groups: groupTaskCards(tasks), totalTasks: tasks.length, page: 1, size: 20,
    clock: { serverNowMs: FIXTURE_SERVER_NOW, receivedAtMs: Date.now() }, queueCounts: { queued: 2, running: 3 } }
}
export function fixtureDetail(task = fixtureTask()): TaskDetailView {
  return { task, stageTimings: [{ label: '渲染原卷', durationSeconds: 8 }], runCount: 2,
    children: { total: 10, succeeded: 4, failed: 1, active: isTaskActive(task.status) ? 5 : 0 } }
}
