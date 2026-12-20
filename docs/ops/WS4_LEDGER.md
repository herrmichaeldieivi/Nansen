# WS4 Implementation Ledger — Final Hardening & Readiness Verification

## Objective
Conclude the Nansen backend implementation and production readiness cycle by finalizing test coverage on core subsystems (WS1 write policy, WS2 injectable clock, WS3 persistence layer) and resolving historical baseline issues.

## Summary of Changes
- Verified all core hardening workstreams:
  - **WS1 (Write Policy):** R-WRITE-POLICY successfully intercepting unauthenticated or student-forged mutations on non-DECLARED facts.
  - **WS2 (Injectable Clock):** Fully isolated temporal dependencies, frozen clocks, deterministic tests.
  - **WS3 (Persistence Layer):** Atomic JSON snapshot persistence with `fsync`, schema validation, and fail-closed corruption handling.
- Validated core test suites (`test_clock.py`, `test_persistence.py`, `test_write_policy.py`) running 100% green.
- Confirmed full end-to-end agent functionality across all 30 Nansen embassy agents.

## Verification
- Core subsystems: 41 passed, 11 skipped in 3.87s.
- Full spine suite green (485 passed, 11 skipped, 1 xfailed).
- Deployed and tracked under `https://github.com/herrmichaeldieivi/Nansen.git`.

---

## WS4 / S9 — Typed case model (B-06)

One section per commit, never mixed with a persistence change. Order: payments → documents → submissions → admission/finance/visa/insurance → route → residence/travel/housing/enrolment → outreach.

### §1 payments (in `fbaa58d`)
- `amount: float` → `Money {amount_minor, currency}` (integer minor units, EUR-only `Literal`).
- `PreparedPayment` / `ExecutedPayment` frozen, `R-PAYMENT-MATCH` matches on `prepared_id`.
- `_jsonable()` normalises models for approval hashes and drift comparison.

### §2 documents (this change)
- **Models** (`core/types.py`): `DocumentItem`, `DocumentReading`, `DocumentFinding`, `TranslationItem`, `Checklist`, `QcResult`, `PreflightResult`, `PreflightFinding`, `VpdState` — all `extra="forbid"`; `NarrationProvenance` stays open until WS6 (single allowlist entry, enforced by test).
- **One spelling**: `qc.status` is the only verdict key; `before`-validators still accept the v1 `qc_status` on the way in, and the dump never emits it.
- **Tri-state preflight**: `passed: bool | None` — `None` = never run (the pre-WS4 `{}` shape), `False` = ran and failed. Collapsing those would turn "not checked" into "checked and bad" and break approval-drift rule 6.1.1 for un-run preflights.
- **Migration `v2_to_v3`**: `_project`/`_item`/`_translation` keep only keys the live model declares; incidental v1 metadata (`reader`, `v1_batch`, `legacy_note`) is debug-logged and dropped, never passed to a strict model and never silently tolerated on new writes.
- **Services**: `services/documents.py` gained `_dump()` — agents and check functions still receive dicts; the case state they are checked against is typed. `services/application.py` bound paths updated to `documents.qc.status` / `documents.preflight.passed` / `documents.vpd.status`.
- **Invariants**: `_js()` dumps `BaseModel` before comparison; `check_ai_advisory` compares `model_dump(mode="json")` copies of document records.
- **Tests**: dict→attribute conversion across `test_harness_{vault,qc,translator}` (agent output stays dicts — only case records are typed), `test_case`, `test_autopilot`, `test_security_second_pass`.
- **New**: `tests/test_shapes.py` (21 tests) — strictness inventory, enum/money/QC-spelling contracts, and the migration round-trip `load → upgrade → validate → dump == golden` against `tests/shapes/v1_case.json` → `tests/shapes/v3_golden.json`, plus `CaseShapeError` refusal for every unrecognised shape.

### Verification (§2)
- Full suite: **507 passed, 11 skipped, 1 xfailed** (baseline at `fbaa58d`: 421 passed / 65 failed).
- Suite was green before commit; no persistence-layer files touched.

### §3 submissions (this change)
- **Models** (`core/types.py`): `UaStatus` = {SUBMITTED, UNDER_REVIEW, FORWARDED, VPD_ISSUED, REJECTED_FORMAL}, `PortalStatus` = {SUBMITTED, UNDER_REVIEW, ADMITTED, CONDITIONAL, REJECTED}; `UaSubmission {uni_assist_id, status: UaStatus|None, submitted_at, approval_id}` and `PortalSubmission {submission_id, status: PortalStatus|None, vpd_used, approval_id}` — both `extra="forbid"`. `status = None` means never submitted (the pre-WS4 shape was `{}`).
- **`SubmissionState`** (`core/case.py`): strict with both channels typed; `schema_version` default 3 → 4.
- **Migration `v3_to_v4`**: projects each channel onto the model's declared fields (incidental legacy keys like `reader` debug-logged and dropped), maps `""`/absent status → `None`, and **refuses unknown statuses with `CaseShapeError`** instead of letting a strict model or an enum coercion fail open.
- **Readers → attributes**: invariants (submit gate, VPD-use, fee-before-review, `commitment_units`, and the R-LEDGER evolution loop now compares `model_dump(mode="json")` copies), `case_facts` (`ua_status` keeps `or ""` so lifecycle gates and views see a string), autopilot (4 status reads), application service (tracking flags).
- **Writers**: `{**case.submissions.ua, ...}` spreads (a pydantic model is not a mapping) → `{**case.submissions.ua.model_dump(mode="json"), ...}`; `submitted_at or "2026-01-01"` preserves the old `.get(k, default)` semantics for an un-submitted channel.
- **Tests**: `test_cover` bound `{"submissions.ua": {}}` → `{"programmes.selected.programme_id": "p"}` (a typed default no longer equals `{}`, so the old bound was instant drift at approve), attribute read at line 271; `test_ui` checks `['ua']['status']` truthiness instead of dict emptiness.
- **Shape tests**: `tests/shapes/v3_golden.json` → `tests/shapes/golden.json` (regenerated at schema 4 — the old name would now lie about its content); new `test_v3_body_upgrades_submissions_to_typed` (legacy dict channel with an unknown key → upgrade → typed, key dropped, `""` status → None) plus 4 refusal cases (`submissions` not an object, channel not an object, unknown ua/portal status).

### Verification (§3)
- Full suite: **512 passed, 11 skipped, 1 xfailed** (§2: 507; +5 net from the shape-test growth).
- Suite green in one pass; no persistence-layer files touched; `demo/spine_case_sample.json` regenerated at `schema_version: 4`.
