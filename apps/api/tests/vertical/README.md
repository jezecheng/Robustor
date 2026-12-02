# Vertical integration gate

These tests use actual business HTTP routes, the two real worker pools, original
subject Prompts, M0 Operation/JobRun records, B1 version/Lock application, and B3
per-attempt auditing. Only the external HTTP transport is fake, in a child test
process. There is no production fixture fallback or real provider bill.

Run from `apps/api` with the existing Python environment and a **new** approved
scratch directory:

```sh
RB_DATA_DIR="$SCRATCH/data" RB_DB_PATH="$SCRATCH/data/app.db" \
  VLM_API_KEY='' OPENAI_API_KEY='' \
  "$PYTHON" -m pytest tests/vertical --basetemp="$SCRATCH/pytest" -q
```

`$SCRATCH` must be inside the caller-approved OpenCode temporary root. Each HTTP
scenario makes its own DB/storage; no port 8888 or network transport is used.
`test_http_vertical.py` launches `http_scenario.py` as a fresh process so storage
constants, worker factories, and HTTP sessions all refer to that same sandbox.

## Replayed business scope

- `synthetic`: upload → extraction → content confirmation → actual generation →
  explicit manual edit/Lock → unlocked regeneration → publish/read-only → withdraw.
- `real_math_week4`: complete original four-page PDF extraction (23 parent
  questions); the sandbox teacher explicitly retains only independently analysed
  question 10. Unanalysed questions are preserved as soft-deleted sandbox rows,
  not filled with fake answers to publish a whole paper. Original PDF hash, clean
  versus original pages, immutable extracted-count facts, student media visibility,
  retained user notes and stable IDs are checked.
- `controls`: actual in-flight manual version conflict; live heartbeat while fake
  HTTP is blocked; persisted cancellation intent precedes the real safe-stop
  acknowledgement. No call is made for an all-locked requested scope.
- `answers`: registered OCR worker → candidate receipt → explicit binding and
  locked-field confirmation → whole-document opinion → stale opinion after a
  manual edit → explicit no-call skip; answer evidence remains teacher-only.

Provider tokens/cost are absent in fake responses and remain null. Reports call
these **simulated HTTP attempts**, with `production_provider_http_calls: 0`.
Private fixture paths/answers are not embedded as production data or a full answer
key. These tests do not certify visual recognition quality or official answers.

## Material and safety checks

`test_nested_parts.py` checks conservative incremental continuation joins,
recursive source-derived IDs, frozen original full-stem input, nested leaf answer
binding, root/parent Lock protection and unchanged B1 overlapping version rules.
Old unversioned write/retry routes fail closed; a legacy worker cannot claim a V3
Run or automatically resend work on restart.

Strict QA in `tests/v3_e2e` is independently owned and is not edited by this suite.
Its exact figure-description oracle differences are not normalized away. Physics
now has a canonical child tree derived only from explicit printed line labels;
the old text-only oracle remains a separate projection/quality follow-up.
