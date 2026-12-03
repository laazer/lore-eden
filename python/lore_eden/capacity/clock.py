"""One clock, and the arithmetic that makes a backwards step harmless.

``time.monotonic()`` is not an option here: it is process-local and cannot be
stored in a record or compared across hosts. So the clock can step backwards —
an NTP correction, a VM resume — and without the clamp in :func:`elapsed`
every waiter believes its turn has come at once.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime) -> datetime:
    """``value`` UTC-aware, tagging a naive value as the UTC it already is."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def elapsed(since: datetime, now: datetime) -> timedelta:
    """How much time passed, never a negative interval."""
    span = as_utc(now) - as_utc(since)
    return span if span > timedelta(0) else timedelta(0)


def has_passed(when: datetime | None, now: datetime) -> bool:
    """Whether ``when`` is in the past. A lease with no expiry has not expired."""
    if when is None:
        return False
    return as_utc(now) > as_utc(when)
