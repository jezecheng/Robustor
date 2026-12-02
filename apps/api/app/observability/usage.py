"""Nullable usage facts, distinct from backwards-compatible zero-valued columns."""

from __future__ import annotations

import math
from typing import Any

TOKEN_FIELDS = ("prompt_tokens", "completion_tokens", "reasoning_tokens", "cached_tokens", "total_tokens")


def optional_count(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number) or number < 0 or not number.is_integer():
        return None
    return int(number)


def _first(source: dict, *keys: str) -> int | None:
    for key in keys:
        if key in source:
            value = optional_count(source[key])
            if value is not None:
                return value
    return None


def normalize_usage(usage: dict | None) -> dict[str, Any]:
    result: dict[str, Any] = {field: None for field in TOKEN_FIELDS}
    result["usage_known"] = False
    if not isinstance(usage, dict):
        return result
    prompt = _first(usage, "prompt_tokens", "input_tokens")
    completion = _first(usage, "completion_tokens", "output_tokens")
    in_details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details")
    out_details = usage.get("completion_tokens_details") or usage.get("output_tokens_details")
    cached = _first(in_details, "cached_tokens", "cache_read_input_tokens") if isinstance(in_details, dict) else None
    if cached is None:
        cached = _first(usage, "prompt_cache_hit_tokens", "cache_read_input_tokens", "cached_tokens")
    reasoning = _first(out_details, "reasoning_tokens") if isinstance(out_details, dict) else None
    if reasoning is None:
        reasoning = _first(usage, "reasoning_tokens")
    # These details are subsets. Missing details are unknown, not reported zeros.
    if prompt is not None and cached is not None:
        cached = min(cached, prompt)
    if completion is not None and reasoning is not None:
        reasoning = min(reasoning, completion)
    if prompt == 0:
        cached = 0
    if completion == 0:
        reasoning = 0
    total = _first(usage, "total_tokens")
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion  # Never add cache/reasoning a second time.
    result.update(prompt_tokens=prompt, completion_tokens=completion, cached_tokens=cached,
                  reasoning_tokens=reasoning, total_tokens=total,
                  usage_known=prompt is not None and completion is not None)
    return result

