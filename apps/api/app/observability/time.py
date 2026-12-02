"""UTC storage and GMT+8 calendar boundaries, without importing the database."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

UTC = timezone.utc
BUSINESS_TZ = timezone(timedelta(hours=8))


def utcnow() -> datetime:
    return datetime.now(UTC)


def aware_utc(value: datetime) -> datetime:
    from ..schemas import to_utc

    return to_utc(value)


def db_utc(value: datetime) -> datetime:
    return aware_utc(value).replace(tzinfo=None)


def iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    from ..schemas import utc_isoformat

    return utc_isoformat(value)


def calendar_boundary(value: str, *, end: bool = False) -> datetime:
    """Dates include the selected end day; timestamp endpoints stay exclusive."""
    text = value.strip()
    if len(text) == 10:
        day = date.fromisoformat(text)
        if end:
            day += timedelta(days=1)
        return datetime.combine(day, time.min, BUSINESS_TZ).astimezone(UTC)
    return aware_utc(datetime.fromisoformat(text.replace("Z", "+00:00")))
