"""Explicit billing policy and immutable per-attempt currency/rate snapshots."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping


@dataclass(frozen=True)
class PriceSpec:
    provider_id: str | None
    model: str
    currency: str
    input_per_million: Decimal | None
    output_per_million: Decimal | None
    cached_input_per_million: Decimal | None = None
    reasoning_output_per_million: Decimal | None = None
    billing_policy: Mapping[str, Any] = field(default_factory=lambda: {"cached_input": "unknown", "reasoning_output": "unknown"})
    provider_name: str = ""
    pricing_id: str | None = None
    revision: int | None = None
    captured_at: Any = None


def _rate(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() and result >= 0 else None


def price_spec(value: Mapping[str, Any]) -> PriceSpec:
    currency = str(value.get("currency") or "").upper()
    if len(currency) != 3 or not currency.isalpha() or not currency.isascii():
        raise ValueError("currency must be a three-letter ISO currency code")
    input_rate = _rate(value.get("input_per_million"))
    output_rate = _rate(value.get("output_per_million"))
    policy = value.get("billing_policy") or {}
    if hasattr(policy, "model_dump"):
        policy = policy.model_dump()
    if not isinstance(policy, Mapping):
        raise ValueError("billing_policy must use M0's cached_input/reasoning_output policy")
    policy = {"cached_input": policy.get("cached_input", "unknown"),
              "reasoning_output": policy.get("reasoning_output", "unknown"), "notes": policy.get("notes")}
    if any(policy[key] not in ("included", "separate", "unknown") for key in ("cached_input", "reasoning_output")):
        raise ValueError("unsupported billing policy")
    cached = _rate(value.get("cached_input_per_million"))
    reasoning = _rate(value.get("reasoning_output_per_million"))
    for name in ("input_per_million", "output_per_million", "cached_input_per_million", "reasoning_output_per_million"):
        if value.get(name) is not None and _rate(value[name]) is None:
            raise ValueError("rates must be explicit non-negative finite prices or unknown")
    captured_at = value.get("captured_at")
    if isinstance(captured_at, str):
        try:
            captured_at = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("invalid captured_at pricing snapshot") from exc
    if captured_at is not None and not isinstance(captured_at, datetime):
        raise ValueError("invalid captured_at pricing snapshot")
    return PriceSpec(value.get("provider_id"), str(value.get("model") or ""), currency,
                     input_rate, output_rate, cached, reasoning, policy,
                     str(value.get("provider_name") or ""), value.get("pricing_id"), value.get("revision"), captured_at)


def price_snapshot(price: PriceSpec | None) -> dict[str, Any] | None:
    if price is None:
        return None
    snapshot = asdict(price)
    for name in ("input_per_million", "output_per_million", "cached_input_per_million", "reasoning_output_per_million"):
        snapshot[name] = str(snapshot[name]) if snapshot[name] is not None else None
    from .time import iso_utc

    snapshot["captured_at"] = iso_utc(price.captured_at)
    snapshot["is_active"] = True
    return snapshot


def estimate_cost(usage: Mapping[str, Any], price: PriceSpec | None) -> dict[str, Any]:
    result = {"estimated_cost": None, "cost_currency": price.currency if price else None,
              "pricing_known": price is not None, "pricing_snapshot": price_snapshot(price),
              "billing_policy": price.billing_policy if price else None}
    if price is None or usage.get("usage_known") is not True or usage.get("prompt_tokens") is None or usage.get("completion_tokens") is None:
        return result
    if price.input_per_million is None or price.output_per_million is None:
        return result
    if any(price.billing_policy.get(key, "unknown") == "unknown" for key in ("cached_input", "reasoning_output")):
        return result
    prompt = int(usage["prompt_tokens"])
    completion = int(usage["completion_tokens"])
    cached = reasoning = 0
    if price.billing_policy.get("cached_input") == "separate":
        if usage.get("cached_tokens") is None or price.cached_input_per_million is None:
            return result
        cached = min(prompt, int(usage["cached_tokens"]))
    if price.billing_policy.get("reasoning_output") == "separate":
        if usage.get("reasoning_tokens") is None or price.reasoning_output_per_million is None:
            return result
        reasoning = min(completion, int(usage["reasoning_tokens"]))
    # Explicit alternate rates replace subsets of base input/output, not add to them.
    amount = (Decimal(prompt - cached) * price.input_per_million +
              Decimal(completion - reasoning) * price.output_per_million +
              Decimal(cached) * (price.cached_input_per_million or Decimal(0)) +
              Decimal(reasoning) * (price.reasoning_output_per_million or Decimal(0))) / Decimal(1_000_000)
    result["estimated_cost"] = float(amount)
    return result


def aggregate_currency_costs(rows: Any) -> list[dict[str, Any]]:
    totals: dict[str, Decimal] = {}
    for row in rows:
        amount = row.get("estimated_cost")
        currency = row.get("cost_currency") or row.get("currency")
        if amount is None or not currency:
            continue
        totals[currency] = totals.get(currency, Decimal(0)) + Decimal(str(amount))
    return [{"currency": currency, "estimated_cost": float(amount)} for currency, amount in sorted(totals.items())]


def lookup_price(provider_id: str | None, model: str, *, session_factory: Any) -> PriceSpec | None:
    """Independent read before dispatch; ambiguous currencies are unknown, not summed."""
    from ..models import AiPricing
    from .time import utcnow

    with session_factory() as session:
        rows = session.query(AiPricing).filter(AiPricing.provider_id == provider_id,
                                              AiPricing.model == model, AiPricing.is_active.is_(True)).all()
        if not rows and provider_id is not None:
            rows = session.query(AiPricing).filter(AiPricing.provider_id.is_(None),
                                                  AiPricing.model == model, AiPricing.is_active.is_(True)).all()
        if len(rows) != 1:
            return None
        row = rows[0]
        return price_spec({"provider_id": row.provider_id, "provider_name": row.provider_name,
                           "model": row.model, "currency": row.currency,
                           "input_per_million": row.input_per_million, "output_per_million": row.output_per_million,
                           "cached_input_per_million": row.cached_input_per_million,
                           "reasoning_output_per_million": row.reasoning_output_per_million,
                           "billing_policy": row.billing_policy, "pricing_id": row.id,
                           "revision": row.revision, "captured_at": utcnow()})
