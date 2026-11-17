"""WS2 — the core reads time through `nansen.core.clock`, never the wall clock."""
import re
from datetime import date
from pathlib import Path

from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.core.clock import FrozenClock, reset_clock, set_clock, today


def test_frozen_clock_controls_case_timestamps():
    set_clock(FrozenClock(date(2026, 9, 1)))
    try:
        assert today() == date(2026, 9, 1)
        case = CaseStore(bus=EventBus()).create(student={"full_name": "S"})
        assert case.created_at.startswith("2026-09-01T")
        assert case.updated_at.startswith("2026-09-01T")
        assert case.events[-1].ts.startswith("2026-09-01T")
    finally:
        reset_clock()


def test_frozen_clock_accepts_datetime_and_string():
    set_clock(FrozenClock("2026-10-02T12:30:00+00:00"))
    try:
        assert today() == date(2026, 10, 2)
    finally:
        reset_clock()


def test_core_never_reads_the_wall_clock_directly():
    """A regression guard: temporal logic must go through clock.py."""
    core = Path(__file__).resolve().parents[1] / "nansen" / "core"
    pattern = re.compile(r"\b(?:date\.today|datetime\.now|datetime\.utcnow)\s*\(")
    offenders = sorted(
        p.name for p in core.glob("*.py")
        if p.name != "clock.py" and pattern.search(p.read_text(encoding="utf-8"))
    )
    assert offenders == [], f"wall-clock reads in core: {offenders}"
