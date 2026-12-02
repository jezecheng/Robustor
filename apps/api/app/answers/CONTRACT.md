# Answers implementation handoff

## Second-wave implementation status

Owned source now includes real `routes/answers.py`, `answers/service.py`,
`answers/workers.py`, and `answers/registry.py`. No placeholder route or alternate
queue/Lock service exists. The five M0 routes are implemented, but the integrator
alone registers the router. Admission/application and the dependent integration
tests remain blocked until the real B1 core is synchronized. Missing workflow,
runtime, per-attempt VLM, or dispatcher setup returns an explicit 409 before any
new job/answer write or paid HTTP call.

Actual B2 installation API:

```python
from app.answers.registry import install_registry

install_registry(register_handler, enqueue=dispatch, pool_name="analysis")
# Calls register_handler("answer_recognize", run_recognition)
# and register_handler("answer_verify", run_verification).
# Each handler supports (job_id, stop_event=None), and keyword-only test injection.
```

`enqueue_recognition` / `enqueue_verification` delegate only to the installed B2
dispatcher. B2 must add the two kinds to its **existing** pool and expose their
cancel/retry routing through the B3 controller adapter; answers does not edit those
owners' files or open a pool. Worker calls use the synchronized B3 runtime and
instrumented ExamVLM, persist business results before mark_call_business, and
retain original Operation/JobRun/receipt history on manual retry. Open attempts
are interrupted, complete controlled responses can be reused with B1 guards,
and successful verification units are not re-called during failed-unit retry.

Approved source rule: canonical field edits use B1 manual PATCH plus exact
confirmed_locked_paths; legacy analysis_source remains manual. OCR provenance is
independent AnswerRecognition/AnswerEvidence. No new legacy enum or local lock
bypass was added. Root/part content and effective field-version checks precede
the delegated PATCH; unrelated/unknown analysis fields and retained parts survive.

Approved whole-document verification: null top-level content_revision and
answer_revision; per-problem version_basis in snapshot and outward namespaced
answer_field_versions. Opinions are saved per stable target and never modify
canonical answers. Unknown outcome is warning, not passed. Explicit skip is a
separate audited record with current versions and no model job.

Remaining owner integration points:

- B1 synchronization and actual dependent tests (no fake workflow is substituted).
- B1 workbench serializer currently selects only direct problem_id verification
  rows; it must include applicable whole-document opinions/skip records and
  preserve part scope/current-stale semantics. `verification_out(session, id)` is
  available as the owned current/stale projection.
- B2/B3 shared long-call heartbeat wrapper. These handlers emit real boundary
  heartbeats; they do not start a separate heartbeat thread/timer.
- Integrator registers `routes.answers.router` under /api, and keeps B1 controlled
  answer assets/admin-only binary reading. Legacy source-job readers should
  exclude the new answer kinds rather than treating OCR/verify as extraction.

## First-wave pure foundation and original handoff

This wave contains real image validation/storage and pure candidate/opinion
logic, not a second Lock service, canonical answer store, AI transport, or queue.
Production routes/admission/apply/worker code is now present as described above,
but dependency/pool/router integration must be verified before calling it an
end-to-end OCR implementation.

## Input contract proposed for the owned route

`POST /api/answers/recognize`: multipart, repeated `files` (PNG/JPEG/WebP) and/or
repeated `data_urls` (strict base64 image data URLs). `expected_revision` required;
`document_id` and/or `problem_id`; optional `part_id` requires `problem_id`.
Optional `client_idempotency_key`. Single target expected revision is Problem's;
whole-document expected revision is Document's. Validate supplied document and
problem belong together. Reuse actual M0 `VerifyIn` for these target fields.

Limits: 12 images, each 10 MiB / 20M pixels / 12k edge, aggregate 40 MiB / 80M
pixels, streamed multipart request 60 MiB including base64/form overhead. No URL
fetching, SVG, animation, re-encoding, handwriting cleanup, or public media URL.
Store original bytes in `private/answers/<recognition>/<evidence>.<ext>` and create
actual M0 AnswerEvidence rows in the admission transaction. Asset locator must
use B1's `answer:<evidence_id>` and remain admin-only.

Use M0 `RecognitionOut`, `RecognitionApplyIn`, `VerifyIn`, `VerificationSkipIn`,
and `VerificationOut`, snake_case and normal M0 UTC Z serialization. Recognition
status stays ExecutionStatus; applying candidates changes candidate match_status
and applied_at, not status to invented `applied`/`review` states.

Candidate payload extensions allowed by M0 PayloadModel: `evidence_ids`,
`part_number`, `section`, `steps`, `binding_options`, `binding_issue`, and effective
`answer_field_versions`. Model-supplied problem/part/candidate IDs are ignored;
only server IDs and explicit teacher bindings count. Duplicate printed numbers
and multiple candidates for one target remain ambiguous. No positional matching.

## B1 signatures needed/confirmation requested from integrator

Inspected B1's read-only CONTRACT.md and current implementation, but they are not
synced into this worktree. Please forward/freeze the actual callable signatures:

```python
ensure_draft(session, document_id, *, expected_revision=None) -> Document
ensure_problem_draft(session, problem_id, *, expected_revision=None) -> Problem
get_visible_document/session + get_visible_problem(..., admin=True)  # authorized history
read_analysis(session, problem) -> dict
build_ai_snapshot(session, problem_id, update_paths=None, *, input_basis=None)
field_version(field_meta, path) -> int
patch_problem_analysis(session, problem_id, patch, *, expected_revision,
                       actor_id, confirmed_locked_paths=(), edit_locked=False) -> Problem
```

Admission calls B1 draft/version guards and creates Operation/Job/JobRun in the
**same short transaction**, then commits before dispatcher/HTTP. Apply re-locks
the document, reads fresh problems and B1 effective field versions, runs the
queue-time content/answer snapshot checks, and delegates each grouped field PATCH
to B1 in that transaction. No lock bypass, no second reference/tag derivation.

**Clarify OCR provenance:** current B1 manual PATCH always uses `source=manual`.
An explicitly teacher-confirmed OCR apply can legitimately be manual approval,
with independent OCR evidence provenance. If field metadata must say `ocr`, B1
owner needs to provide an approved unified PATCH signature supporting that source.
Do not locally patch metadata after a B1 write or use `edit_locked=True` wholesale.
Only pass actual `confirmed_locked_paths`; B1 must preserve the lock after editing.

## B3 signatures needed/confirmation requested

```python
create_operation(session, *, kind, created_by, display_name, object_snapshot,
                 idempotency_key=None, ...)  # flush only
enqueue(session, job, *, operation_id, pool, unit_type, total_units, scene, ...)
start(job_id, *, run_id=None, session_factory=None) -> dict
stage(job_id, stage_name, *, run_id, ..., session_factory=None) -> dict
progress/heartbeat/finish/event(..., run_id=..., session_factory=None)
request_context(job_id, *, run_id, session_factory=None)  # context manager
capture_calls()  # context manager
mark_call_business(call_id, status, *, application_status=None, session_factory=None)
ExamVLM(..., operation_id, problem_id, run_id, prompt_version, transport, audit_store)
```

Use only B3's instrumented ExamVLM; refuse an old wrapper that only logs once per
logical result. `answer_ocr / answers-ocr-v1` and `answer_verify /
answers-verify-v1` are new independent scenes in `answers/prompts.py`, leaving all
old subject prompts unchanged. Persist candidates/opinions before marking model
business success; verification never applies an answer. Every HTTP attempt is
recorded by B3, not another local `record_ai_usage` call.

## B2 dispatcher registration request

Need registered job kinds (proposed `answer_recognize`, `answer_verify`) in the
existing unified dispatcher/pool, calling these future owned entry points:

```python
run_recognition(job_id: str) -> None
run_verification(job_id: str) -> None
enqueue_recognition(job_id: str) -> bool  # delegate existing dispatcher only
enqueue_verification(job_id: str) -> bool # delegate existing dispatcher only
```

B2, via integrator, owns registry/pool/cancel/retry/start/shutdown. Answers workers
check persisted cancel_requested between safe stages; runtime owns claim/finish/
retry/uncertain HTTP recovery. There will be no new executor, worker thread, or
parallel queue in this package. Need confirmation of pool/handler registration,
so admission cannot commit an un-dispatchable kind as apparent success.

## Verification storage and read integration

Snapshot current canonical stem/options/parts, saved standard answer + steps,
relevant answer evidence, content_revision and B1 effective answer-field versions.
Single/part verification uses Problem's version; whole-document verification
stores per-problem bases in input_snapshot_json, with namespaced outward
answer_field_versions (`problems/<problem_id>/<field>`), and null top-level
content_revision/answer_revision when there is no single Problem. Needs integrator
confirmation; M0 allows these keys and nulls, no shared schema addition required.

All four explicit categories/outcomes are required before deriving passed;
unknown -> warning, failures -> failed, self-confidence is ignored. Skip stores
explicit teacher actor/reason/current versions and never claims AI validation.
B1 write invalidation plus current-version comparison makes opinions stale,
including skip records. Please confirm the workbench serializer will use the same
current/stale view; no new GET verification route is invented outside M0.

## Shared-contract gaps

- No RecognitionCreateIn: multipart parameters + VerifyIn suffice, no local shared
  DTO or schema edits requested.
- RecognitionApplyIn has no edited transcript/update-path selector; this wave
  applies only supplied nonempty answer_latex/text and explicitly present nonempty
  OCR steps, never clears missing fields. Teachers can subsequently use B1 PATCH.
- No single candidate split/merge/reject DTO: duplicate fragments stay pending;
  explicit binding chooses one candidate per target, with no implicit concatenate.
- Whole-document VerificationOut semantics and OCR field-source choice need the
  integrator decisions above before production integration.
