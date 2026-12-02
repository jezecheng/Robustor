import type { WorkflowProblemOut } from '../../api/queries/workflow'

/** Presentation order is independent of immutable ID and printed number. */
export function moveProblem(rows: WorkflowProblemOut[], id: string, direction: -1 | 1): WorkflowProblemOut[] {
  const index = rows.findIndex((problem) => problem.id === id)
  const next = index + direction
  if (index < 0 || next < 0 || next >= rows.length) return rows
  const copy = [...rows]
  ;[copy[index], copy[next]] = [copy[next], copy[index]]
  return copy
}
