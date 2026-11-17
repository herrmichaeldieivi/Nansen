"""Injectable clock for the core (WS2).

The spine must not read the wall clock directly: temporal rules (visa expiry,
VPD validity, deadlines, timestamps) have to be reproducible in tests and in
replays. Everything in `nansen/core` goes through this module.

    from .clock import get_clock, today, iso_now

    today()      -> date
    now()        -> aware datetime (UTC)
    iso_now()    -> ISO-8601 string

Tests can freeze or shift time:

    set_clock(FrozenClock(date(2026, 9, 1)))

and reset with `reset_clock()`.
"""
from __future__ import annotations

from datetime import date, datetime, timezone


class Clock:
    """Default wall clock. Subclass (or `set_clock`) to control time."""

    def today(self) -> date:
        return date.today()

    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def iso_now(self) -> str:
        return self.now().isoformat()


class FrozenClock(Clock):
    """A clock pinned to one instant; useful in tests and replays."""

    def __init__(self, at: date | datetime | str):
        if isinstance(at, str):
            at = datetime.fromisoformat(at)
        if isinstance(at, date) and not isinstance(at, datetime):
            self._at = datetime(at.year, at.month, at.day, tzinfo=timezone.utc)
        else:
            self._at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)

    def today(self) -> date:
        return self._at.date()

    def now(self) -> datetime:
        return self._at


_clock: Clock = Clock()


def get_clock() -> Clock:
    return _clock


def set_clock(clock: Clock) -> None:
    global _clock
    _clock = clock


def reset_clock() -> None:
    global _clock
    _clock = Clock()


def today() -> date:
    return _clock.today()


def now() -> datetime:
    return _clock.now()


def iso_now() -> str:
    return _clock.iso_now()
