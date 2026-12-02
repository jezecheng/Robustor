import { useEffect, useRef } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { apiFetch, type ApiError } from '../client'
import type { components } from '../types'

export type TaskEvent = components['schemas']['TaskEventOut']
export type TaskEventPage = components['schemas']['TaskEventListOut']

/** Query-cache view model, not a second API response contract. */
export type TaskEventsCollection = {
  events: TaskEvent[]
  afterId: number
  total: number
  hasMore: boolean
}

export const taskEventKeys = {
  all: ['task-events', 'v3'] as const,
  job: (jobId: string | undefined, limit: number) => [...taskEventKeys.all, jobId, limit] as const,
}

export function mergeTaskEvents(previous: TaskEvent[], incoming: TaskEvent[]): TaskEvent[] {
  const events = new Map(previous.map((event) => [event.id, event]))
  for (const event of incoming) events.set(event.id, event)
  return [...events.values()].sort((a, b) => a.id - b.id)
}

export function fetchTaskEvents(
  jobId: string, afterId = 0, limit = 200, signal?: AbortSignal,
): Promise<TaskEventPage> {
  // M0's wire spelling is after_seq. B3's aggregated cursor is a global event
  // ID, never a child job's seq. Confirm the final wire spelling in API alignment.
  const params = new URLSearchParams({ after_seq: String(afterId), limit: String(limit) })
  return apiFetch<TaskEventPage>(
    `/tasks/${encodeURIComponent(jobId)}/events?${params}`, { signal, notifyOnError: false },
  )
}

export function appendTaskEventPage(
  previous: TaskEventsCollection | undefined, page: TaskEventPage, limit: number,
): TaskEventsCollection {
  const incoming = page.items ?? []
  const events = mergeTaskEvents(previous?.events ?? [], incoming)
  // Child jobs can share or restart local seq values. Only received global IDs
  // advance the aggregate cursor; a server's latest-ID hint cannot skip backlog.
  const afterId = events.reduce((cursor, event) => Math.max(cursor, event.id), previous?.afterId ?? 0)
  return {
    events,
    afterId,
    total: Math.max(previous?.total ?? 0, page.total ?? 0, events.length),
    hasMore: incoming.length >= limit,
  }
}

/** Incremental reads accumulate once in the shared query cache, not in Jobs. */
export function useTaskEvents(jobId: string | undefined, active = false, limit = 200) {
  const client = useQueryClient()
  const key = taskEventKeys.job(jobId, limit)
  const query = useQuery<TaskEventsCollection, ApiError>({
    queryKey: key,
    queryFn: async ({ signal }) => {
      const previous = client.getQueryData<TaskEventsCollection>(key)
      const page = await fetchTaskEvents(jobId!, previous?.afterId ?? 0, limit, signal)
      return appendTaskEventPage(previous, page, limit)
    },
    enabled: Boolean(jobId),
    staleTime: active ? 0 : 15_000,
    refetchInterval: (state) => active && !state.state.error ? 2500 : false,
    refetchIntervalInBackground: false,
    retry: (attempt, error) => attempt < 1 && ![401, 403, 404, 422].includes(error.status),
  })
  const wasActive = useRef(active)
  useEffect(() => {
    if (wasActive.current && !active && jobId) void query.refetch()
    wasActive.current = active
  }, [active, jobId, query.refetch])
  return query
}
