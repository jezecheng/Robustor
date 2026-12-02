# B1 workflow handoff contract

M0 ORM/DTOs are the only shared models. B1 does not own an alternate model,
editable answer table, prompt, or queue.

## B2 service interface

```python
ensure_draft(session, document_id, *, expected_revision=None) -> Document
ensure_problem_draft(session, problem_id, *, expected_revision=None) -> Problem
prepare_generation(session, document_id, problem_ids=None, *,
                   update_paths=None, expected_revision=None,
                   input_basis=None) -> GenerationPlan
build_ai_snapshot(session, problem_id, update_paths=None, *,
                  input_basis=None) -> AiSnapshot
preflight_ai_attempt(session, problem_id, snapshot, update_paths, *,
                     require_confirmed_content=True) -> AiAttemptPlan
apply_ai_candidate(session, problem_id, payload, snapshot, update_paths, *,
                   source="ai", actor_id=None, operation_id=None,
                   call_id=None, job_id=None) -> CandidateMerge
sync_derived(session, problem_id) -> Problem
field_version(field_meta_or_snapshot_versions, path) -> int
normalize_content(raw, *, stem_latex="", id_factory=new_part_id) -> dict
flatten_content(content) -> str
```

The core functions only **flush**, never commit. Every write serializes on the
Document row and fresh-reads publication, content revision, field versions and
locks. A no-op UPDATE handles SQLite's lack of SELECT FOR UPDATE, without
changing revision/updated_at. Use a fresh Session after HTTP; dirty canonical
Problem/Document/Solution state is rejected, not silently discarded.

1. Call `prepare_generation`, create Operation/Jobs in **the same transaction**,
   persist `plan.as_dict()`, commit, then enqueue. Root module requests expand to
   all retained children. Fully locked/active questions have no admitted ID.
2. Immediately before paid HTTP call `preflight_ai_attempt`, commit/rollback that
   short transaction, and only call HTTP when `attempt.should_call` is true.
   It retains the ORIGINAL `attempt.snapshot` and returns allowed update_paths,
    skipped/conflicts. All locked or stale inputs are skipped **before HTTP**.
   Do **not** replace the queue-time
   field versions with newer versions; that erases mid-queue manual protection.
3. After HTTP use a fresh Session and `apply_ai_candidate`; commit result and task
   state together. Retain raw response outside the canonical answer as a task
    candidate/debug receipt if conflicts/unmatched parts exist. B1 audit keeps
    codes/counts, not raw image Base64. No force bypass exists.
   Pass operation_id/call_id/job_id when known for field-source and audit links.
4. `CandidateMerge.as_dict()` returns:
   `applied: list[str]`, `skipped/conflicts: list[{path,code,detail}]`,
   `unmatched_parts: list[dict]`. `result.value` is merged canonical JSON.
5. `field_version` is publicly exported from `app.workflow`; it accepts the raw
   field_meta_json path map or snapshot.field_versions (not a Problem object).
   Snapshot versions retain the actual metadata map; use this helper to compare
   effective overlapping/module versions rather than comparing raw dictionary
   entries directly. All public snapshot helpers are also exported.

### Actual B2 generation HTTP bridge

`workflow.generation.dispatch_generation` uses the stopped B2 core's actual
contract, not the legacy create_analysis_jobs:

```python
create_generation_jobs(session, document_id, problem_ids, source_name, *,
                       operation_id: str, snapshots: Mapping[str, dict]) -> str
ingest.dispatcher.dispatch(parent_job_id) -> bool
```

The builder **only builds/flushes**, not commit/start a consumer. B1 creates the
AiOperation (display/object/subject/source/requested scope and skipped snapshots),
passes immutable per-problem B1 snapshots, commits guard + Operation/Jobs, then
calls B2 dispatcher on the parent. Actor/client key + request scope replay reuses
the receipt; different scope is 409. No fallback to the old unsafe builder.
All-locked returns 409
`no_updateable_paths`, no fake Operation/Job ID and no HTTP charge.

Queue input_basis is populated from fresh canonical content/flattened stem,
subject/image IDs, active provider ID/model and endpoint hash, frozen prompt
version/template hash. No Key/Authorization/image Base64; caller stale input
metadata cannot replace these facts. B2 must use this frozen canonical stem and
model/Prompt basis, not stale extraction meta or a different current provider.
Actual prompt rendering/HTTP/JobRun hooks remain in B2/B3, currently gated.

The full original subject prompt continues receiving `problem.stem_latex`,
derived with `flatten_content`. Module selection only filters server-side
application; it does not replace prompts or claim proportional token savings.

## Canonical content/analysis and multi-part rules

- `content_json`: extraction/unknown keys retained; `stem/options/title/letter`,
  `parts:[{part_id,number,stem,options,...}]`. `sub_questions` is an extraction
  alias converted once. Persist returned IDs; reads never invent legacy IDs.
- English flattening remains exactly the old letter/title/shared passage/
  numbered-child/options format; LaTeX stays untouched. Include `text_mode` from
  extraction subject where known (read adapter defaults English to plain).
- `Solution(kind="analysis").latex` JSON is the only editable answer source.
  PATCH deep-merges explicit fields; absent fields/parts/unknown keys survive.
  Null clears just that field. Reference and ProblemTag derive from merged JSON,
  never the raw candidate. Existing Solution IDs are retained.
- **Root module Lock** (`answer`, `steps`, `knowledge.direct`, etc.) protects the
  root and that same module in **every child**. A **part Lock** protects just that
  child, not siblings. Root field versions also protect child representations
  from edits made after queueing; provenance/manual alone is not a lock.
- For multipart answers, raw AI `answer` summaries are ignored. After accepted
  child answers, top `answer` and `reference` are rebuilt from the merged current
  children. Manual multipart answer edits must use part_id, not a raw root text.
- If a child module is locked or changed after queueing, raw root aggregate/
  overview updates for that module are rejected. Accepted sibling tag changes
  rebuild aggregates from merged children plus genuinely global existing tags,
  removing stale old-sibling tags and excluding rejected raw-AI child tags.
- All-locked checks exclude derived root summaries: locking every child answer
  cannot accidentally leave a billable but unappliable root `answer` scope.
- Ambiguous/duplicate numbers become `unmatched_parts`, never positional writes.
- Field metadata: flat `{path:{version,source,actor_id,updated_at,locked,
  locked_by,locked_at,...}}`; content child locks use M0
  `parts/<part_id>/content.stem` (also content.options/title). Timestamps are UTC Z.

## Actual M0 request contract used

- `ContentPatchIn`/`AnalysisPatchIn`: direct fields + `expected_revision >= 1`,
  `confirmed_locked_paths`. `model_dump(exclude_unset=True)` preserves omissions.
  Content removal is explicit `remove_part_ids`; parts PATCH merges by ID.
- `LocksIn.locks`: path -> strict bool, explicit lock/unlock only.
- `ConfirmContentIn.problems`: optional `{problem_id,expected_revision}` list;
  top expected_revision is the Document revision. Single confirm uses
  `ExpectedRevisionIn` (Problem revision).
- `PublishIn.confirm_final_answers` must be true; publication is never PATCHable.
- `WithdrawIn.reason` is audited; default hides student reads/exports while
  preserving UserWrongProblem/note/review/IDs/answers/images/locks.
- `GenerateIn`: `problem_ids/update_paths/client_idempotency_key`, no force.
- Problem image sort is **ProblemImage.sort_order**, problem order_index is
  independent of printed number/section. Reorder does not rewrite either.

WorkflowError is `{detail:{code,detail,current_revision?,...}}` under standard
FastAPI. Integrator may use a common handler to expose those keys at top level.

## Owned assets / integrator wiring

- Include `routes.workflow.router` and `routes.assets.router` in `/api`.
- **Remove** broad `StaticFiles('/media')`; include
  `routes.assets.legacy_router` at application root (not under `/api`). Until main
  does that, adding the new route alone cannot secure the old static mount.
- Stable locators: `document:<id>:original`, `page:<id>:original|cleaned`,
  `image:<id>`, `answer:<evidence_id>`. Only recorded owned ORM paths resolve.
  Student assets require currently published/retained Problem/Document; answer
  evidence is admin-only. Admin can inspect preserved deleted-source evidence.
- No unregistered debug/crop/filesystem fallback. Descriptor path traversal and
  symlink protection, real image validation, size/pixel bounds, streamed PDF
  ranges, private/no-store, nosniff. New images have UUIDs and controlled legacy
  media compatibility; upload rollback removes only newly created bytes.

## M0 gaps / incomplete endpoints (no shared-schema edits)

1. Document has no soft-archive/tombstone column. Legacy DELETE now rejects
   drafts with `document_archive_contract_required` instead of deleting stable
   Problems/user references/jobs/usage facts. Need integrator adjudication of
   nullable Document.deleted_at/deleted_by and list/read/asset filtering.
2. Dedicated ManualProblemIn/MergeIn/ReorderIn/SplitIn are absent. Manual create
   currently reuses ContentPatchIn (Document expected_revision, optional
   order_index query). Merge uses ProblemMergeIn + Document expected_revision
   query. Reorder uses ProblemReorderIn + document_id/expected_revision query but
   ignores its obsolete number/section fields. **Split is not implemented** until
   the stable part-ID movement/content/answer/image binding DTO is adjudicated.
3. ContentPartPatchIn requires existing part_id; no dedicated child-add DTO.
   Pure content adapter supports new IDs, but public child-add is deferred.
4. GenerateIn defaults omit confidence; raw confidence outside requested paths
   is not silently applied. B2 retains it in the candidate/request receipt.
5. Old exam/selective/pipeline routes/files are outside B1 ownership. Integrator
   must apply matching guards during its agreed integration window. B1's owned
   old problems/documents/regions/user/export/stats/taxonomy/tags are guarded.
6. Math/physics extraction may embed small questions only in stem_latex rather
   than structured children. B2 must supply stable content.parts from an
   unambiguous content adapter/teacher-confirmed structure before nested answer
   binding. B1 returns unknown AI parts as candidates, never invents identity
   from AI array positions. This requires integration sample validation; it is
   not proven by the structured multipart fixtures alone.
