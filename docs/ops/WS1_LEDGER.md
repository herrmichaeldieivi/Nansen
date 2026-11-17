# WS1 Implementation Ledger

## Summary
- **Objective:** WS1 — write policy and attestation. Stop unauthenticated or
  student-forged mutations of attested paths through `/case/{id}/mutate`
  (B-01: `admission.*`, `finance.*`, `insurance.*`, `visa.*`, `enrolment.*`, …).
- **Baseline:** WS0 green — 422 passed, 1 xfailed.
- **Final:** **457 passed, 11 skipped, 1 xfailed** (`python -m pytest -q`).
  Skips are the Playwright-dependent containment bridge tests and table skips in
  `tests/test_write_policy.py`.

## Design
- `nansen/data/write_policy.json` is the source of truth (version `1.0.0`).
  Every rule has a `class` and the `actors` allowed to write it. Longest-prefix
  match; `a.b.*` matches `a.b` and `a.b.c`.
- Fact classes:
  - `DECLARED` — supplied by the student (or a granted delegate); user-writable.
  - `ATTESTED` — observed/verified by a named `svc:*` actor.
  - `CONFIRMED` — produced by an approved flow and executed by a service.
  - `DERIVED` — computed by the spine.
  - `SYSTEM` — bookkeeping owned by the spine.
- `nansen/core/write_policy.py::check_write_policy(path, actor, patch)` is the
  `R-WRITE-POLICY` gate. A raw user PATCH may only write `DECLARED` paths. The
  only exception is the owner's own AI-reading confirmation, which is narrowed to
  the reading block, its record container, and exactly the fields the reader
  proposed (R-AI-ADVISORY still enforces confirmed/confirmed_by/timestamp).
- Ordering: `R-ACTOR` (authentication) runs before `R-WRITE-POLICY`
  (authorization), so malformed/reserved actors keep their `APPROVAL`/`R-ACTOR`
  identity.
- Service actors (`svc:*`), `admin`, and internal `APPROVE`/`EXECUTE` flows
  bypass this user gate; they remain governed by R-ACTOR, R-COVER and R-LEDGER.
- Unknown paths are not policed here; they fall through to R-LEDGER and the
  invariant suite, preserving those rule ids.

## Steps Executed
1. Created `nansen/data/write_policy.json` (DECLARED / ATTESTED / CONFIRMED /
   DERIVED / SYSTEM rules, versioned).
2. Added `get_write_policy()` and a `write_policy` entry in `policy_versions()`
   (`nansen/core/policy.py`).
3. Added `nansen/core/write_policy.py` with `check_write_policy`, longest-prefix
   matching, actor matching, and the owner-confirmation allowance.
4. Wired `R-WRITE-POLICY` into `CaseStore._apply_locked`, after `check_actor`.
5. Added `tests/test_write_policy.py`:
   - generated table test: every rule must have a sample and vice versa;
   - user table test over every rule × student/delegate;
   - owner-confirmation narrowing test;
   - fuzz test: every non-DECLARED sample PATCHed by an owner is refused and the
     case version/value does not move.
6. Updated existing tests where a forged user write is now stopped earlier:
   `tests/test_case.py`, `tests/test_cover.py`, `tests/test_os.py`,
   `tests/test_security_second_pass.py`, `demo/demo_spine.py` (rogue writes now
   expect `POLICY`). R-LEDGER unit tests now drive the ledger through `svc:test`
   so R-LEDGER semantics stay covered independently of the new user gate.
7. `confirm_form_reading` keeps the owner as the actor (R-AI-ADVISORY requires
   it); the policy permits only the proposed fields.

## Verification
```
python -m pytest -q
457 passed, 11 skipped, 1 xfailed
```

## Known limitations / follow-ups
- The policy is deny-by-default for *known* paths; a path absent from the table
  is still left to R-LEDGER. Every new case section must add a rule (the
  generated table test does not detect unmapped model fields automatically).
- `confirm_form_reading` allows the record container for a confirmed reading;
  the field-level guard relies on R-AI-ADVISORY. A future refinement could pass
  the proposed-field set into the policy directly.
- Requirements pin problem (M0-ISSUE-1) and Playwright install remain as recorded
  in `docs/ops/ISSUES.md`.
