/** Explicit M0 API fixtures, typed by the generated schemas. Never imported by production code. */
import type { components } from '../../api/types'

export const API_FIXTURE_NOW = '2026-12-02T02:30:00Z'

export function apiRunFixture(patch: Partial<components['schemas']['TaskRunOut']> = {}): components['schemas']['TaskRunOut'] {
  return {
    id: 'api-run-fixture', job_id: 'api-task-fixture', run_no: 1, operation_id: 'api-operation-fixture', status: 'running',
    queued_at: '2026-12-02T02:28:00Z', started_at: '2026-12-02T02:29:00Z', finished_at: null, heartbeat_at: API_FIXTURE_NOW,
    stage: 'extract', stage_started_at: '2026-12-02T02:29:08Z', error: null,
    work_units: { unit_type: 'page', total: 10, succeeded: 4, failed: 1, skipped: 1 },
    stage_timings: [{ stage: 'render', started_at: '2026-12-02T02:29:00Z', finished_at: '2026-12-02T02:29:08Z', duration_seconds: 8, work_units: null }],
    ...patch,
  }
}

export function apiTaskFixture(patch: Partial<components['schemas']['TaskOut']> = {}): components['schemas']['TaskOut'] {
  const run = apiRunFixture()
  return {
    id: 'api-task-fixture', operation_id: 'api-operation-fixture', document_id: 'api-document-fixture', problem_id: null,
    parent_job_id: null, current_run_id: run.id, retry_of_job_id: null, kind: 'ingest', status: 'running', stage: 'extract',
    source_name: 'http-fixture.pdf', subject: '数学', progress: 0.64, progress_is_estimated: true,
    created_at: '2026-12-02T02:28:00Z', updated_at: API_FIXTURE_NOW, queued_at: run.queued_at, started_at: run.started_at,
    finished_at: null, heartbeat_at: API_FIXTURE_NOW, stage_started_at: run.stage_started_at,
    elapsed_seconds: 60, queue_wait_seconds: 60, error: null, current_run: run, runs: [run], children: null,
    work_units: run.work_units,
    estimate: { quality: 'history', display_progress: 0.64, real_progress: 0.6, remaining_low_seconds: 120,
      remaining_high_seconds: 240, estimated_start_at: null, estimated_finish_at: '2026-12-02T02:34:00Z', sample_count: 23, updated_at: API_FIXTURE_NOW },
    children_summary: { total: 10, queued: 4, running: 1, succeeded: 4, failed: 1, partial_failed: 0,
      cancel_requested: 0, cancelled: 0, interrupted: 0 },
    detail: { server_now: API_FIXTURE_NOW, queue_position: null, extracted_problem_count: 27, publication_status: 'draft', review_ready: false, root_operation_id: null },
    ...patch,
  }
}

export function apiTaskListFixture(items = [apiTaskFixture()], patch: Partial<components['schemas']['TaskListOut']> = {}): components['schemas']['TaskListOut'] {
  return { items, total: items.length, page: 1, size: 20, server_now: API_FIXTURE_NOW,
    pools: [{ kind: 'ingest', capacity: 4, queued: 2, running: 3 }], ...patch }
}

export function apiUploadItemFixture(patch: Partial<components['schemas']['UploadItemOut']> = {}): components['schemas']['UploadItemOut'] {
  return {
    operation_id: 'api-operation-fixture', file_client_id: 'api-file-fixture', source_name: 'http-fixture.pdf', status: 'received',
    document_id: 'api-document-fixture', job_id: 'api-task-fixture', received_at: API_FIXTURE_NOW, size_bytes: 12, reused: false, error: null,
    ...patch,
  }
}

export function apiBatchFixture(patch: Partial<components['schemas']['UploadBatchOut']> = {}): components['schemas']['UploadBatchOut'] {
  return { operation_id: 'api-operation-fixture', status: 'running', submission_complete: false,
    created_at: API_FIXTURE_NOW, started_at: API_FIXTURE_NOW, finished_at: null, submission_completed_at: null,
    items: [apiUploadItemFixture()], accepted_count: 1, failed_count: 0, ...patch }
}

export function apiOperationFixture(patch: Partial<components['schemas']['OperationOut']> = {}): components['schemas']['OperationOut'] {
  return { id: 'api-operation-fixture', kind: 'upload', status: 'running', display_name: 'HTTP fixture batch',
    created_by: null, client_idempotency_key: 'API-FIXTURE-IDEMPOTENCY', root_operation_id: null,
    retry_of_operation_id: null, retry_of_job_id: null, object_snapshot: { documents: [], problems: [], update_paths: [] },
    document_ids: ['api-document-fixture'], created_at: API_FIXTURE_NOW, started_at: API_FIXTURE_NOW,
    finished_at: null, updated_at: API_FIXTURE_NOW, submission_completed_at: null,
    jobs: { items: [apiTaskFixture()], total: 1, page: 1, size: 100 }, upload_items: [apiUploadItemFixture()], ...patch }
}
