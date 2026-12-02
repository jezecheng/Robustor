"""Executable pending cases; bind payload/worker adapters after M0 freezes.

Skips are intentionally NOT a claim that teacher lifecycle E2E has passed.
The strict integration gate rejects every unbound case.
"""

import os

import pytest

# Each entry is the acceptance assertion to implement, not a fake success.
CASES = {
    "multi_pdf_idempotency": "3 PDFs -> 3 documents/jobs; duplicate receipt reuses IDs; retry failed file only",
    "confirmation_not_publication": "save/confirm/AI success/24h/restart remain draft until explicit publish",
    "publish_withdraw_roundtrip": "publish readiness+revision; readonly; withdraw preserves IDs/answers/images/locks/notes",
    "all_legacy_write_guards": "published edit/solution/tag/image/merge/reorder/create/delete/generate return 409",
    "draft_asset_visibility": "anonymous/student media+assets+export denied; withdrawal immediately revokes access",
    "lock_and_concurrent_edit": "latest nested locks/revisions protect edits; all-locked sends zero HTTP attempts",
    "analysis_patch_preservation": "PATCH preserves parts/unknown fields and synchronizes reference/ProblemTag",
    "attempt_audit_and_transaction": "retry produces per-attempt rows; audit failure blocks send; caller transaction stays uncommitted",
    "unknown_zero_and_pricing": "unknown != zero; cache/reasoning not double counted; historical pricing preserved",
    "operation_filter_gmt8": "same operation-time filter for rows/cards/descendants; half-open GMT+8 date boundaries",
    "jobrun_cancel_restart_eta": "runs survive retry; unfinished attempt interrupted; ETA unknown/fallback honest; no fake success 100%",
    "answer_ocr_verify_skip": "OCR candidates explicitly bind/apply; locked/stale versions protected; verify does not overwrite; skip may publish",
}


@pytest.mark.parametrize("case_id", CASES, ids=CASES)
def test_pending_teacher_workflow_e2e(case_id, require_paths):
    require_paths("/api/workflow/documents")
    reason = f"Unbound M0 payload/worker adapter [{case_id}]: {CASES[case_id]}"
    if os.environ.get("RB_V3_ACCEPTANCE_REQUIRED") == "1":
        pytest.fail(reason)
    pytest.skip(reason)
