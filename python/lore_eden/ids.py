"""Time-ordered UUIDs (RFC 9562 versions 6, 7 and 8), and nothing else.

The standard library grew ``uuid.uuid6``/``uuid7``/``uuid8`` in Python 3.14.
This package floors at 3.10, so until that floor moves these three functions are
a backport with a shelf life, and ``tests/test_ids.py`` is written to say when
the shelf life ends: where the interpreter ships them, this module's output is
checked to agree.

## Why it imports nothing but ``secrets``, ``time`` and ``uuid``

:func:`uuid8` is the default of :class:`lore_eden.django.fields.UUIDField`, and
Django serialises a field default into a migration **by import path** — so every
consuming project's historical migrations import this module. Anything it
pulled in would become a dependency of replaying those migrations, years after
the fact. A test asserts the import list rather than trusting the comment.

It is also why the module lives at ``lore_eden/ids.py`` rather than inside
``lore_eden/django/``: it needs no framework, and a framework-free generator
placed inside the framework package is reachable only by installing the
framework.

## The ordering guarantee, and its limit

Versions 6 and 7 are time-ordered, and that is the whole reason to prefer them
to :func:`uuid.uuid4` — a primary key with index locality. Two calls inside one
clock tick would otherwise be ordered by their random low bits, which inverts
about half of such pairs, so each generator remembers the last timestamp it
issued and steps past it.

The limit: that memory is a module-level integer with no lock, because a lock
would mean importing ``threading`` and breaking the rule above. Two threads
drawing at once can therefore both observe the same last value and produce two
UUIDs whose order does not reflect their call order. They remain distinct (the
low bits are drawn from :mod:`secrets`) and well-formed; only the ordering
between those two is unspecified. Nothing in this package generates ids from
more than one thread, and a host that does should order on a column it controls.
"""

from __future__ import annotations

import secrets
import time
import uuid

#: 100-nanosecond intervals between the UUID epoch (1582-10-15) and the Unix
#: epoch, which is the offset version 6's timestamp field is measured from.
_UUID_EPOCH_OFFSET = 0x01B21DD213814000

# The last timestamp each generator issued. Read and written under no lock; see
# the module docstring for what that does and does not cost.
_last_v6_timestamp: int | None = None
_last_v7_timestamp: int | None = None
_last_v8_timestamp: int | None = None


def _compose(value: int, version: int) -> uuid.UUID:
    """Stamp the version nibble and the RFC 4122 variant bits onto ``value``.

    Written here rather than passed to ``uuid.UUID(version=...)``, which accepts
    only versions 1 to 5 and would reject every version this module exists to
    produce. Both writes clear before they set: a caller's entropy occupies those
    bits until it is overwritten, and an ``|=`` alone would leave a value whose
    ``version`` reads as something other than the one asked for.
    """
    value &= ~(0xF << 76)
    value |= version << 76
    value &= ~(0b11 << 62)
    value |= 0b10 << 62
    return uuid.UUID(int=value)


def _monotonic(timestamp: int, last: int | None) -> int:
    """``timestamp``, or one past ``last`` when the clock has not moved."""
    if last is not None and timestamp <= last:
        return last + 1
    return timestamp


def uuid6(node: int | None = None, clock_seq: int | None = None) -> uuid.UUID:
    """A version 6 UUID: version 1's fields, reordered so they sort by time.

    Worth having only where version 1 ids already exist and have to interleave
    with new ones; a system with no such history should use :func:`uuid7`.

    ``node`` and ``clock_seq`` default to random values rather than to a MAC
    address and stable storage, which is the trade RFC 9562 permits and the one
    that does not leak a host's hardware address into every row it writes.
    """
    global _last_v6_timestamp

    timestamp = _monotonic(
        time.time_ns() // 100 + _UUID_EPOCH_OFFSET, _last_v6_timestamp
    )
    _last_v6_timestamp = timestamp

    if clock_seq is None:
        clock_seq = secrets.randbits(14)
    if node is None:
        node = secrets.randbits(48)

    value = ((timestamp >> 12) & 0xFFFFFFFFFFFF) << 80
    value |= (timestamp & 0x0FFF) << 64
    value |= (clock_seq & 0x3FFF) << 48
    value |= node & 0xFFFFFFFFFFFF
    return _compose(value, 6)


def uuid7() -> uuid.UUID:
    """A version 7 UUID: 48 bits of Unix milliseconds, then 74 bits of entropy.

    The version RFC 9562 tells new systems to use. Millisecond resolution is
    coarse enough that a burst of inserts lands in one tick, which is what the
    monotonic step above exists for.
    """
    global _last_v7_timestamp

    timestamp_ms = _monotonic(time.time_ns() // 10**6, _last_v7_timestamp)
    _last_v7_timestamp = timestamp_ms

    value = (timestamp_ms & 0xFFFFFFFFFFFF) << 80
    value |= secrets.randbits(76)
    return _compose(value, 7)


def uuid8() -> uuid.UUID:
    """A version 8 UUID carrying Unix time to sub-millisecond resolution.

    Version 8 is RFC 9562's "the layout is yours" version, so this is one
    implementation's choice and not a format other tools will read: 48 bits of
    milliseconds, 20 bits of the sub-millisecond remainder scaled to a binary
    fraction, then entropy. Its ordering within a millisecond is therefore finer
    than version 7's, which is why the code this package is extracted from
    generates every primary key with it.
    """
    global _last_v8_timestamp

    nanoseconds = _monotonic(time.time_ns(), _last_v8_timestamp)
    _last_v8_timestamp = nanoseconds

    timestamp_ms, remainder_ns = divmod(nanoseconds, 10**6)
    subsec = remainder_ns * 2**20 // 10**6

    value = (timestamp_ms & 0xFFFFFFFFFFFF) << 80
    value |= (subsec >> 8) << 64
    value |= (subsec & 0xFF) << 54
    value |= secrets.randbits(54)
    return _compose(value, 8)
