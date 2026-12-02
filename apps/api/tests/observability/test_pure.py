from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from app.observability.context import bind_context, current_context
from app.observability.redaction import redact, redact_text, redact_url
from app.observability.time import calendar_boundary, iso_utc
from app.observability.usage import normalize_usage
from app.tasks.dispatcher import pool_snapshots, register_pool, unregister_pool
from app.tasks.eta import HistorySample, Workload, aggregate_estimates, duration_range, estimate_pool
from app.tasks.state import aggregate_jobs, aggregate_status, execution_status

NOW = datetime(2026, 12, 2, 1, 0, tzinfo=timezone.utc)


def history(count=20, **overrides):
    sample = HistorySample("extract", 100, NOW - timedelta(days=1), scene="page", provider="p", model="m", subject="math", total_units=1)
    return [replace(sample, **overrides) for _ in range(count)]


def work(job_id="a", status="queued", **overrides):
    value = Workload(job_id, "extract", status, scene="page", provider="p", model="m", subject="math", total_units=1)
    return replace(value, **overrides)


def test_gmt8_half_open_calendar_boundaries():
    assert iso_utc(calendar_boundary("2026-12-02")) == "2026-12-01T16:00:00Z"
    assert iso_utc(calendar_boundary("2026-12-02", end=True)) == "2026-12-02T16:00:00Z"
    assert iso_utc(calendar_boundary("2026-12-31", end=True)) == "2026-12-31T16:00:00Z"
    assert iso_utc(calendar_boundary("2026-12-02T10:00:00+08:00", end=True)) == "2026-12-02T02:00:00Z"


def test_unknown_usage_is_not_reported_zero_and_real_zero_is_known():
    assert normalize_usage(None)["total_tokens"] is None
    assert normalize_usage({})["usage_known"] is False
    assert normalize_usage({"prompt_tokens": "invalid", "completion_tokens": 2})["total_tokens"] is None
    zero = normalize_usage({"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0})
    assert zero["usage_known"] is True and zero["total_tokens"] == 0
    assert zero["cached_tokens"] == 0


def test_usage_details_are_subsets_not_extra_tokens():
    result = normalize_usage({"prompt_tokens": 100, "completion_tokens": 40,
                              "prompt_tokens_details": {"cached_tokens": 60},
                              "completion_tokens_details": {"reasoning_tokens": 10}})
    assert result["total_tokens"] == 140
    assert result["cached_tokens"] == 60 and result["reasoning_tokens"] == 10
    missing = normalize_usage({"input_tokens": 10, "output_tokens": 5})
    assert missing["cached_tokens"] is None and missing["reasoning_tokens"] is None
    assert normalize_usage({"prompt_tokens": 50, "completion_tokens": 20,
                            "prompt_cache_hit_tokens": 30})["total_tokens"] == 70


def test_explicit_zero_detail_does_not_fall_back_to_a_different_count():
    result = normalize_usage({"prompt_tokens": 10, "completion_tokens": 10,
                              "prompt_tokens_details": {"cached_tokens": 0}, "cached_tokens": 5})
    assert result["cached_tokens"] == 0


def test_secret_and_image_redaction():
    original = {"Authorization": "Bearer not-a-real-key", "api_key": "fake",
                "messages": [{"image_url": {"url": "data:image/png;base64,YWJjZA=="}}],
                "error": "server echoed not-a-real-key"}
    safe = redact(original, secrets=("not-a-real-key",))
    assert safe["Authorization"] == "[REDACTED]"
    assert "YWJjZA==" not in str(safe) and "not-a-real-key" not in str(safe)
    assert "sha256=" in str(safe)
    assert "private" not in redact_url("https://name:private@example.test/v1?api_key=private")
    assert "fake-secret" not in redact_text('bad json: api_key="fake-secret"')


def test_context_is_scoped_and_nested():
    assert current_context().job_id is None
    with bind_context(job_id="a", operation_id="o"):
        with bind_context(problem_id="p"):
            assert current_context().job_id == "a" and current_context().problem_id == "p"
        assert current_context().problem_id is None
    assert current_context().job_id is None


def test_legacy_review_maps_execution_only_and_parent_counts_do_not_double():
    assert execution_status("review") == "succeeded"
    rows = [{"id": "parent", "status": "running", "total_units": 2, "succeeded_units": 2},
            {"id": "a", "parent_job_id": "parent", "status": "succeeded", "work_unit_type": "problem",
             "total_units": 1, "succeeded_units": 1},
            {"id": "b", "parent_job_id": "parent", "status": "failed", "work_unit_type": "problem",
             "total_units": 1, "failed_units": 1}]
    summary = aggregate_jobs(rows)
    assert summary["status"] == "partial_failed"
    assert summary["total_units"] == 2 and summary["job_count"] == 2
    assert summary["succeeded_units"] == 1 and summary["failed_units"] == 1
    assert summary["real_progress"] == 1  # processed != successful
    assert aggregate_status(["succeeded", "interrupted"]) == "interrupted"


def test_mixed_work_units_are_not_summed_into_a_fake_percentage():
    result = aggregate_jobs([{"id": "a", "status": "succeeded", "work_unit_type": "page", "total_units": 3},
                             {"id": "b", "status": "running", "work_unit_type": "problem", "total_units": 20}])
    assert result["total_units"] is None and result["real_progress"] is None


def test_exact_success_history_is_median_p80_and_ignores_failed_and_old_runs():
    samples = history() + history(5, status="failed", duration_seconds=9999) + history(5, finished_at=NOW - timedelta(days=91), duration_seconds=9999)
    result = duration_range(work(), samples, now=NOW)
    assert result["quality"] == "history" and result["sample_count"] == 20
    assert result["low"] == 100 and result["high"] == 100
    assert duration_range(work(total_units=2), samples, now=NOW)["low"] == 200


def test_low_sample_falls_back_and_unknown_stays_nullable():
    result = duration_range(work(subject="physics"), history(4), now=NOW)
    assert result["quality"] == "fallback" and result["low_sample"] is True
    result = duration_range(work(), [], now=NOW)
    assert result["quality"] == "unknown" and result["low"] is None
    configured = duration_range(work(), [], now=NOW, fallback_ranges={"extract": (60, 180)})
    assert configured["quality"] == "fallback" and configured["sample_count"] == 0


def test_eta_reads_actual_slots_and_fifo_not_serial_sum():
    rows = [work("r1", "running", started_at=NOW - timedelta(seconds=20)),
            work("r2", "running", started_at=NOW - timedelta(seconds=20)),
            work("q1"), work("q2"), work("q3")]
    result = estimate_pool(rows, capacity=2, running_job_ids=["r1", "r2"], queued_job_ids=["q1", "q2", "q3"], history=history(), now=NOW)
    assert result["q1"]["remaining_low_seconds"] == 180
    assert result["q2"]["remaining_low_seconds"] == 180
    assert result["q3"]["remaining_low_seconds"] == 280
    assert result["q1"]["display_progress"] == 0
    wider = estimate_pool(rows, capacity=4, running_job_ids=["r1", "r2"], queued_job_ids=["q1", "q2", "q3"], history=history(), now=NOW)
    assert wider["q1"]["remaining_low_seconds"] == 100
    assert wider["q2"]["remaining_low_seconds"] == 100
    aggregate = aggregate_estimates([result["q1"], result["q2"]], now=NOW)
    assert aggregate["remaining_low_seconds"] == 180


def test_unknown_running_work_occupies_a_slot_and_no_capacity_means_unknown():
    rows = [work("r", "running", model="unknown", kind="other", started_at=NOW), work("q")]
    result = estimate_pool(rows, capacity=1, running_job_ids=["r"], queued_job_ids=["q"], history=history(), now=NOW)
    assert result["q"]["estimated_start_at"] is None
    assert result["q"]["remaining_high_seconds"] is None
    result = estimate_pool([work()], capacity=None, running_job_ids=[], queued_job_ids=["a"], history=history(), now=NOW)
    assert result["a"]["quality"] == "unknown"


@pytest.mark.parametrize("status", ["running", "partial_failed", "failed", "cancelled", "interrupted", "cancel_requested"])
def test_only_success_can_display_100_percent(status):
    row = work(status=status, completed_units=1, started_at=NOW - timedelta(seconds=300))
    result = estimate_pool([row], capacity=1, running_job_ids=["a"], queued_job_ids=[], history=history(), now=NOW)
    assert result["a"]["display_progress"] < 1


def test_stage_interpolation_never_crosses_unstarted_stage():
    row = work(status="running", started_at=NOW - timedelta(seconds=100), stage_started_at=NOW - timedelta(seconds=80), stage_bounds=(0.2, 0.5))
    result = estimate_pool([row], capacity=1, running_job_ids=["a"], queued_job_ids=[], history=history(), now=NOW)
    assert 0.2 <= result["a"]["display_progress"] < 0.5


def test_registry_reports_real_dynamic_capacity_and_failure_is_unknown():
    capacity = [2]
    register_pool("pure-test", kinds=["extract"], snapshot=lambda: {"capacity": capacity[0], "running_job_ids": ["r"], "queued_job_ids": ["a", "b"]})
    try:
        assert pool_snapshots()[0]["capacity"] == 2
        capacity[0] = 3
        assert pool_snapshots()[0]["capacity"] == 3
    finally:
        unregister_pool("pure-test")
    register_pool("broken", kinds=["other"], snapshot=lambda: {"capacity": None})
    try:
        assert pool_snapshots()[0]["available"] is False
        assert pool_snapshots()[0]["queued_count"] is None
    finally:
        unregister_pool("broken")


def test_runtime_interface_import_does_not_require_a_second_model():
    import app.tasks.runtime as runtime

    for name in ("create_operation", "enqueue", "start", "stage", "progress", "heartbeat", "finish", "event", "request_context", "recovery_decision"):
        assert callable(getattr(runtime, name))
