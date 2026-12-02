import { useEffect, useRef } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { apiFetch, ApiError, downloadApiFile, putJSON } from '../client'
import type { components } from '../types'

// DTOs have one source: the generated M0 OpenAPI types. Do not adapt legacy zeroes
// into V3 usage here; unknown usage and HTTP-attempt identity must stay unknown.
export type AiUsageFilterSpec = components['schemas']['AiUsageFilterSpec']
/** Query parameters may omit the schema's default/null fields. */
export type AiUsageFilters = Partial<AiUsageFilterSpec>
export type AiUsageSummary = components['schemas']['AiUsageSummaryV3Out']
export type AiUsageTotals = components['schemas']['AiUsageTotalsV3Out']
export type AiUsageBucket = components['schemas']['AiUsageBucketV3Out']
export type AiRequest = components['schemas']['AiRequestDetailOut']
export type AiUsageRequestList = components['schemas']['AiRequestListOut']
export type AiPricing = components['schemas']['AiPricingOut']
export type AiPricingInput = components['schemas']['AiPricingIn']
export type AiPricingList = components['schemas']['AiPricingListOut']
export type UsageBucket = 'day' | 'month'
export type UsageQueryOptions = { enabled?: boolean; active?: boolean }

const FILTER_FIELDS = [
  'start', 'end', 'start_date', 'end_date', 'scene', 'provider_id',
  'provider_name', 'model', 'subject', 'request_status', 'operation_status',
  'operation_id', 'job_id', 'document_id', 'problem_id', 'call_id',
] as const satisfies readonly (keyof AiUsageFilters)[]

/** Canonical filters are shared by cards, trends, requests and task slots. */
export function normalizeAiUsageFilters(filters: AiUsageFilters = {}): AiUsageFilters {
  const values = FILTER_FIELDS.flatMap((key) => {
    const value = filters[key]
    return typeof value === 'string' && value.trim() ? [[key, value.trim()]] : []
  })
  return {
    ...Object.fromEntries(values),
    time_basis: 'operation_started_at',
    business_timezone: 'Asia/Shanghai',
    include_descendants: filters.include_descendants === true,
  }
}

export function aiUsageFilterParams(filters: AiUsageFilters): URLSearchParams {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(normalizeAiUsageFilters(filters))) {
    if (value !== null && value !== undefined) params.set(key, String(value))
  }
  return params
}

export const aiUsageKeys = {
  all: ['ai-usage', 'v3'] as const,
  summary: (filters: AiUsageFilters, bucket: UsageBucket) =>
    [...aiUsageKeys.all, 'summary', normalizeAiUsageFilters(filters), bucket] as const,
  requests: (filters: AiUsageFilters, page: number, size: number) =>
    [...aiUsageKeys.all, 'requests', normalizeAiUsageFilters(filters), page, size] as const,
  request: (id: string | undefined) => [...aiUsageKeys.all, 'request', id] as const,
  debug: (id: string | undefined) => [...aiUsageKeys.all, 'debug', id] as const,
  pricing: ['ai-pricing', 'v3'] as const,
}

function retryRead(attempt: number, error: ApiError): boolean {
  return attempt < 1 && ![401, 403, 404, 409, 422].includes(error.status)
}

export function fetchAiUsageSummary(
  filters: AiUsageFilters, bucket: UsageBucket = 'day', signal?: AbortSignal,
): Promise<AiUsageSummary> {
  const params = aiUsageFilterParams(filters)
  params.set('bucket', bucket)
  return apiFetch<AiUsageSummary>(`/ai-usage/summary?${params}`, { signal, notifyOnError: false })
}

export function fetchAiUsageRequests(
  filters: AiUsageFilters, page = 1, size = 20, signal?: AbortSignal,
): Promise<AiUsageRequestList> {
  const params = aiUsageFilterParams(filters)
  params.set('page', String(page))
  params.set('size', String(size))
  return apiFetch<AiUsageRequestList>(`/ai-usage/requests?${params}`, { signal, notifyOnError: false })
}

export function useAiUsageSummary(filters: AiUsageFilters, bucket: UsageBucket = 'day') {
  return useQuery<AiUsageSummary, ApiError>({
    queryKey: aiUsageKeys.summary(filters, bucket),
    queryFn: ({ signal }) => fetchAiUsageSummary(filters, bucket, signal),
    staleTime: 15_000,
    retry: retryRead,
  })
}

export function useAiUsageRequests(
  filters: AiUsageFilters, page = 1, size = 20, options: UsageQueryOptions = {},
) {
  const key = aiUsageKeys.requests(filters, page, size)
  const query = useQuery<AiUsageRequestList, ApiError>({
    queryKey: key,
    queryFn: ({ signal }) => fetchAiUsageRequests(filters, page, size, signal),
    enabled: options.enabled !== false,
    // Keep only pagination placeholders, never another filter's records under
    // freshly applied summary cards.
    placeholderData: (previous, previousQuery) =>
      JSON.stringify(previousQuery?.queryKey[3]) === JSON.stringify(key[3])
        ? previous : undefined,
    staleTime: options.active ? 0 : 15_000,
    refetchInterval: (state) => options.active && !state.state.error ? 2500 : false,
    refetchIntervalInBackground: false,
    retry: retryRead,
  })
  const wasActive = useRef(options.active)
  useEffect(() => {
    if (wasActive.current && !options.active && options.enabled !== false) void query.refetch()
    wasActive.current = options.active
  }, [options.active, options.enabled, query.refetch])
  return query
}

/** Transitional import for F1's old page; still uses the unified V3 query. */
export function useJobAiUsageRequests(jobId: string | undefined, active: boolean) {
  return useAiUsageRequests(
    { job_id: jobId, include_descendants: true }, 1, 20,
    { enabled: Boolean(jobId), active },
  )
}

export function useAiRequest(id: string | undefined, enabled = true) {
  return useQuery<AiRequest, ApiError>({
    queryKey: aiUsageKeys.request(id),
    queryFn: ({ signal }) => apiFetch<AiRequest>(
      `/ai-usage/requests/${encodeURIComponent(id!)}`, { signal, notifyOnError: false },
    ),
    enabled: enabled && Boolean(id),
    staleTime: 15_000,
    retry: retryRead,
  })
}

/** M0 has no debug-payload DTO; render only sanitized unknown data, not a guessed schema. */
export function useAiRequestDebug(id: string | undefined, enabled = true) {
  return useQuery<unknown, ApiError>({
    queryKey: aiUsageKeys.debug(id),
    queryFn: ({ signal }) => apiFetch<unknown>(
      `/ai-usage/requests/${encodeURIComponent(id!)}/debug`, { signal, notifyOnError: false },
    ),
    enabled: enabled && Boolean(id),
    staleTime: 15_000,
    retry: retryRead,
  })
}

export function requestDebugRoute(id: string): string {
  return `/debug/requests/${encodeURIComponent(id)}`
}

export function useDownloadRequestDebug() {
  return useMutation<void, ApiError, string>({
    mutationFn: (id) => downloadApiFile(
      `/ai-usage/requests/${encodeURIComponent(id)}/debug.zip`,
      `request-${id}.zip`, { notifyOnError: false },
    ),
    retry: false,
  })
}

export function useAiPricing(page = 1, size = 20) {
  return useQuery<AiPricingList, ApiError>({
    queryKey: [...aiUsageKeys.pricing, page, size],
    queryFn: ({ signal }) => apiFetch<AiPricingList>(
      `/ai-pricing?page=${page}&size=${size}`, { signal, notifyOnError: false },
    ),
    retry: retryRead,
  })
}

export function useSaveAiPricing() {
  const client = useQueryClient()
  return useMutation<AiPricing, ApiError, AiPricingInput>({
    mutationFn: (input) => putJSON<AiPricing>('/ai-pricing', input, { notifyOnError: false }),
    onSuccess: () => {
      // Existing usage uses immutable pricing snapshots, not today's settings.
      void client.invalidateQueries({ queryKey: aiUsageKeys.pricing })
    },
    retry: false,
  })
}
