# WS2 Implementation Ledger — injectable clock

## Objective
Remove wall-clock reads from `nansen/core` so temporal rules and timestamps are
reproducible in tests and replays, and so the spine can be run against a fixed
date.

## Changes
- Added `nansen/core/clock.py`:
  - `Clock` (wall clock), `FrozenClock` (pinned date/datetime/ISO string);
  - `get_clock`, `set_clock`, `reset_clock`;
  - `today()`, `now()`, `iso_now()` module helpers.
- Replaced every direct wall-clock read in `nansen/core`:
  - `case.py` / `case_store.py` / `models.py` / `base.py` / `bus.py` timestamps →
    `clock.iso_now`;
  - `invariants.py` VPD expiry → `clock.today()`;
  - `preflight.py` expiry + default `today` → `clock.today()`;
  - `route_engine.py` `source_date` fallbacks → `clock.today()`;
  - `autopilot.py` default drive date + `driven_at` → `clock.today()` / `clock.iso_now()`.

## Tests
`tests/test_clock.py`:
1. a frozen clock controls `created_at`, `updated_at` and event timestamps;
2. `FrozenClock` accepts ISO strings;
3. regression guard: no `date.today(` / `datetime.now(` / `datetime.utcnow(` in
   `nansen/core` outside `clock.py`.

## Result
`pytest tests/test_clock.py` — 3 passed. Full suite stays green.
