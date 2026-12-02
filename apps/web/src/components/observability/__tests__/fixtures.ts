import type { AiPricing, AiRequest, AiUsageFilterSpec, AiUsageSummary } from '../../../api/queries/aiUsage'
import type { TaskEvent } from '../../../api/queries/logs'

export const REQUEST_ID = 'a'.repeat(32)

export function filterSpecFixture(overrides: Partial<AiUsageFilterSpec> = {}): AiUsageFilterSpec {
  return {
    start: null, end: null, start_date: null, end_date: null,
    time_basis: 'operation_started_at', business_timezone: 'Asia/Shanghai',
    scene: null, provider_id: null, provider_name: null, model: null, subject: null,
    request_status: null, operation_status: null, operation_id: null, job_id: null,
    include_descendants: false, document_id: null, problem_id: null, call_id: null,
    ...overrides,
  }
}

export function pricingFixture(overrides: Partial<AiPricing> = {}): AiPricing {
  return {
    id: 'price-1', revision: 3, provider_id: 'provider-1', provider_name: '测试 Provider',
    model: 'fixture-model', currency: 'CNY', input_per_million: '1.5', output_per_million: '6',
    cached_input_per_million: '0.3', reasoning_output_per_million: null,
    billing_policy: { cached_input: 'separate', reasoning_output: 'included', notes: '离线 fixture，不调用模型' },
    is_active: true, created_at: '2026-12-01T01:00:00Z', updated_at: '2026-12-02T01:00:00Z',
    ...overrides,
  }
}

export function requestFixture(overrides: Partial<AiRequest> = {}): AiRequest {
  return {
    id: REQUEST_ID, created_at: '2026-12-02T01:30:00Z', scene: 'exam_analysis',
    operation_id: 'operation-1', call_id: 'call-1', attempt_no: 2, job_id: 'job-1', run_id: 'run-1',
    document_id: 'document-1', problem_id: 'problem-1', document_name: '数学期末试卷', problem_number: '12',
    operation_kind: 'generate', operation_started_at: '2026-12-01T16:00:00Z',
    provider_id: 'provider-1', provider_name: '测试 Provider', model: 'fixture-model',
    request_started_at: '2026-12-02T01:30:00Z', request_finished_at: '2026-12-02T01:30:02Z',
    status: 'succeeded', success: true, http_status: 200, provider_request_id: 'provider-request-1', response_id: 'response-1',
    record_kind: 'http_attempt', usage_known: true, prompt_tokens: 1000, completion_tokens: 200,
    cached_tokens: 300, reasoning_tokens: 50, total_tokens: 1200, latency_ms: 2000,
    estimated_cost: '0.002', cost_currency: 'CNY',
    pricing_snapshot: {
      provider_id: 'provider-1', provider_name: '测试 Provider', model: 'fixture-model', currency: 'CNY',
      input_per_million: '1.5', output_per_million: '6', cached_input_per_million: '0.3', reasoning_output_per_million: null,
      billing_policy: { cached_input: 'separate', reasoning_output: 'included', notes: null }, is_active: true,
      pricing_id: 'price-1', revision: 3, captured_at: '2026-12-02T01:30:00Z',
    },
    billing_policy: { cached_input: 'separate', reasoning_output: 'included', notes: null },
    parse_status: 'parsed', application_status: 'applied', business_status: 'succeeded', error: null,
    prompt_version: 'unchanged-fixture', prompt_hash: 'fixture-hash', has_debug: true,
    debug_url: null, debug_zip_url: null,
    request_parameters: { temperature: 0, max_tokens: 1024, seed: null, timeout_seconds: 30, image_count: 1, system_prompt: '这是离线 fixture。', user_prompt: '求解第 12 题。' },
    response: { finish_reason: 'stop', response_text: '离线模拟答案。', payload: { result: 'fixture' } },
    ...overrides,
  }
}

export function summaryFixture(overrides: Partial<AiUsageSummary> = {}): AiUsageSummary {
  return {
    filters: filterSpecFixture(),
    server_now: '2026-12-02T01:30:05Z', bucket: 'day',
    totals: {
      request_count: 4, http_attempt_count: 3, legacy_logical_count: 1, operation_count: 2,
      succeeded_count: 2, failed_count: 1, unknown_usage_count: 1,
      prompt_tokens: 1000, completion_tokens: 200, cached_tokens: 300, reasoning_tokens: 50,
      total_tokens: 1200, avg_latency_ms: 2000,
      costs: [
        { currency: 'CNY', estimated_cost: '0.002', priced_request_count: 2, unpriced_request_count: 1 },
        { currency: 'USD', estimated_cost: '0.005', priced_request_count: 1, unpriced_request_count: 0 },
      ],
    },
    series: [
      { bucket: '2026-12-01', request_count: 1, http_attempt_count: 0, legacy_logical_count: 1, operation_count: 0, succeeded_count: 0, failed_count: 0, avg_latency_ms: null, total_tokens: null, prompt_tokens: null, completion_tokens: null, cached_tokens: null, reasoning_tokens: null, unknown_usage_count: 1 },
      { bucket: '2026-12-02', request_count: 3, http_attempt_count: 3, legacy_logical_count: 0, operation_count: 2, succeeded_count: 2, failed_count: 1, avg_latency_ms: 2000, total_tokens: 1200, prompt_tokens: 1000, completion_tokens: 200, cached_tokens: 300, reasoning_tokens: 50, unknown_usage_count: 0 },
    ],
    ...overrides,
  }
}

export function eventFixture(seq = 1, overrides: Partial<TaskEvent> = {}): TaskEvent {
  return {
    id: seq, job_id: 'job-1', operation_id: 'operation-1', run_id: 'run-1', seq,
    level: 'info', event_type: 'stage', message: `阶段事件 ${seq}`,
    data: { stage: 'extract', completed: seq }, created_at: '2026-12-02T01:30:00Z',
    ...overrides,
  }
}
