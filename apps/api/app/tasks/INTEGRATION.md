# B3 → B2 hooks

No worker files are changed by B3. Public DTOs/ORM remain M0-owned.

## Transaction ownership

- `create_operation(session, *, kind, created_by=None, display_name="", object_snapshot=None,
  idempotency_key=None, root_operation_id=None, retry_of_operation_id=None,
  retry_of_job_id=None, accepting_jobs=False, now=None) -> AiOperation`: **flush only**.
- `enqueue(session, job, *, operation_id, pool=None, unit_type=None, total_units=None,
  scene=None, provider_id=None, provider_name=None, model=None, subject=None,
  confirmed_uncertain=False, now=None) -> JobRun`: **flush only**. Commit with the
  B1 publication/version/enqueue guard, then put the ID into the actual pool.
- `seal_operation(session, operation_id, *, now=None)`: flush only; uploaded batches
  remain `accepting_jobs=True` until file submission is settled.
- `start(job_id, *, run_id=None, now=None, session_factory=None) -> dict`: atomically
  claims queued → running. Duplicate starts fail rather than double-call AI.
- `stage(job_id, stage_name, *, run_id, total_units=None, unit_type=None, stage_bounds=None, now=None,
  session_factory=None) -> dict`.
- `progress(job_id, *, run_id, total_units=None, succeeded_units=None,
  failed_units=None, skipped_units=None, unit_type=None, now=None, session_factory=None) -> dict`:
  **absolute** counters; retrying a hook does not increment twice.
- `heartbeat(job_id, *, run_id, now=None, session_factory=None) -> dict`.
- `finish(job_id, status, *, run_id, error=None, extracted_problem_count=None,
  extraction_ready=None, now=None, session_factory=None) -> dict`:
  only `succeeded / partial_failed / failed / cancelled / interrupted`; call **after**
  guarded content application commits. HTTP success is not application success.
  Extraction workers supply the actual extracted count and `extraction_ready=True`
  only after the draft transaction succeeds. These are immutable facts for this run,
  not a later count of teacher-edited Problems.
- `event(job_id, message, *, level="info", code=None, data=None, run_id=None,
  now=None, session_factory=None) -> dict`: persistent, per-job increasing `seq`.
- `request_context(job_id, *, run_id, session_factory=None)`: context manager around
  model calls. Propagates operation/job/run/document/problem to all HTTP attempts.
- `request_cancel(job_id, *, run_id=None, now=None, session_factory=None) -> dict`:
  intent only, not proof the worker stopped.
- `recovery_decision(session, job_id) -> dict`: `recover_queued`,
  `reuse_response_with_version_guard`, or `interrupt`. Never blindly replay an open
  external attempt. Reuse requires the controlled response snapshot and B1 guards.

Worker hooks use independent short Sessions. Supply a factory bound to the same
test DB when testing; never supply a factory returning the caller's Session.

Work counters are this JobRun's **target completed units** (fully processed pages/
questions), not the sum of the same page visiting each stage. Unknown totals stay
None. Stage boundaries are M0's JSON **list**. Optional `stage_bounds=(low,high)`
allows smoothing only within a known stage; without it, no future stage is invented.

## Actual queue adapters

`tasks.dispatcher.register_pool(name, *, kinds, snapshot, cancel=None, retry=None)`.

`snapshot()` returns `capacity` (actual current executor/config), ordered
`queued_job_ids`, actual `running_job_ids`, and `worker_alive`. Parent coordinator
jobs do not occupy slots. Unknown/unregistered capacity means unknown ETA.
Optional `coordinator_job_ids` are removed from both lists. API reads also defensively
exclude `analyze` coordination parents; kinds can still include them for routing.

- Registry callbacks above are **B3 controller adapters**, not the raw B2 queue
  functions. Do not register B2's retry primitive as a callback that creates runs.

### B2 first-round dispatcher contract (2026-12-02)

The integrator supplies `app.ingest.dispatcher`; B3 does not edit or inspect legacy
queue internals. Its agreed public functions are:

```python
dispatch(job_id: str) -> bool
enqueue_generation(job_ids: list[str]) -> int
cancel_task(job_id: str) -> bool
retry_task(job_id: str) -> bool
start_workers()
shutdown_workers(wait=True, timeout=10) -> dict
queue_snapshot() -> list[dict]
```

- Creation: B2 `create_generation_jobs` only flushes. `enqueue(session, job, ...)`
  belongs in that same B1-guarded transaction. **Commit first**, then call B2
  `dispatch`/`enqueue_generation`.
- Cancellation: **B3 persists intent first** with `request_cancel` for each active
  target/child, then calls B2 `cancel_task` to propagate queue cancellation. B2's
  primitive is propagation only. `cancelled` is recorded only at the real safe stop.
- Retry: B3/B1 perform draft/version/possible-charge guards, create a new linked
  Operation and queued JobRun(s), then commit. **Only after that** call B2
  `retry_task`. It does not create the operation/run or perform the business guards.
  Retain successful units; uncertain old attempts require explicit acknowledgement.
- Read actual pool snapshots through B2 `queue_snapshot()`, never `_QUEUE` or
  executor private attributes. Normalize each returned pool into the registry's
  capacity/running/ordered-queued schema; the exact list-dict mapping is a remaining
  adapter step once the B2 core is synchronized.

The first-draft cancel/retry HTTP handlers still require that B3 controller adapter
alignment before API acceptance; raw B2 primitives must not be attached directly.

## M0 dependencies (no alternate definitions)

`AiOperation` and `JobRun`; Job's `operation_id / problem_id / current_run_id /
queued_at / started_at / finished_at / heartbeat_at`; JobRun's `stage_timings` list
and `work_units` object. Current-run counters use `work_units_total /
work_units_succeeded / work_units_failed / work_units_skipped`. Runtime imports
are lazy; missing
M0 raises an explicit dependency error, not a silently synthesized model.

Operation helper uses M0's `kind / display_name / created_by /
started_at / finished_at / status / object_snapshot_json / client_idempotency_key /
root_operation_id / retry_of_operation_id / retry_of_job_id / submission_completed_at`.
The synchronized M0 models are used in actual runtime/store tests.

## Fixed TaskOut.detail display keys (F1)

| Key | Semantics |
| --- | --- |
| `queue_position` | One-based position in the real pool FIFO; running, coordinator or unknown = null. |
| `extracted_problem_count` | This run's extraction result fact from `finish`; unknown = null. Never file-size estimates or edited current Problem count. |
| `publication_status` | Current associated Document's `draft/published`; missing Document = null. |
| `review_ready` | Known extraction-ready fact + current draft Document with retained Problems; unknown extraction readiness = null; published = false. |
| `root_operation_id` | Operation's explicit root, otherwise its actual own ID; legacy without operation = null. |
| `server_now` | UTC Z timestamp for detail snapshots, never the client clock. |

For queued estimates remaining low/high include **waiting + execution**; running
estimates include execution only. Start and finish are separate predictions. Only
backend succeeded displays 100%; queued is 0. API unknown fields remain null.

## Events and requests

`GET /tasks/{id}/events` defaults to **this Job only**, using `after_seq` and the
per-job seq. With `include_descendants=true` (or explicit `after_id`), use the global
`JobLog.id`: send `after_id=<last item.id>`, sorted by id. In that mode `next_seq=null`
because it is not a per-job cursor. Nonzero after_seq in global mode is rejected.
Every item's seq remains its real local seq; IDs/cursors are never fabricated.

Request queries default `include_descendants=true` for parent job scopes. Both
request table and summary use the same FilterSpec. See
`app/observability/INTEGRATION.md` for applying business outcomes after commits.
