# Nansen tracked follow-ups (Build 3.1 hardening session)

Things found, named, and deliberately sequenced — not forgotten.

## F-1. Actor authentication (authorizes WHO, not just WHAT)
**Status:** CLOSED by 3.3 (prototype-grade: in-memory bearer keys; production needs a real identity store).
**Problem:** `actor="rogue"` and `approve(by=...)` are self-asserted free-text
strings. The spine now refuses *unapproved commitments* but still cannot tell a
legitimate approver from anyone who types a name into a request body —
structurally the same trust-the-writer failure class, one layer up.
**Shape of fix:** authenticate at the API layer (student identity + delegate
grants); spine asserts actor classes (`student:*`, `delegate:*`, `svc:*`,
`admin`, `migration`) and constrains which classes may use which mutation
kinds (e.g. only the owning student/delegate approves; services propose).
**Not in scope for 3.1:** sequencing is deliberate — fix the state boundary
first (done), then the actor boundary.

## F-2. Observation authenticity boundary
**Status:** open, depends on F-1.
**Problem:** PATCH-recorded *observations* (decisions arrived, poll results,
finance confirmations, Anmeldung data) are forgeable by any writer who can
reach the endpoint. R-COVER/R-LEDGER deliberately protect *commitments*, not
observations — recording must stay cheap or approval fatigue kills the system.
Residual risk is accepted pending F-1, which shrinks the writer set to
authenticated parties.
**Note:** forging an observation fails *safe* more often than not (a fake
rejection derails forward motion; it cannot fabricate a commitment), but
"fails safe" is not "harmless" — hence tracked.

## F-3. Gate candidates: operations that may need to join GATED_OPS
**Status:** open, needs a product decision per item (file/pay/send test).
- `residence.permit` APPLIED — filing a permit application at the
  Ausländerbehörde. Currently recorded via PATCH. Is Nansen filing, or the
  student with Nansen recording? If the former, gate it.
- `housing.secured` + deposit — money moves. Same question.
- `travel.itinerary` booked — money moves. Same question.
- walk-in/in-person submissions recorded without Nansen executing them:
  needs a `record-external-submission` flow with its own approval (GRANTED
  currently — deliberately — requires submit cover; see
  `test_grant_requires_submit_cover`).
- `route.confirm` currently covers strategy commitment; a route *change*
  already requires fresh approved execution (R-LEDGER) — no gap, noted for
  completeness.

## F-4. Source-material spot-check (external correctness)
**Status:** CLOSED 2026-09-06 — see F4_SPOTCHECK_REPORT.md and README §3.4.
**Problem:** the 66+ test suite proves the machine enforces the rules it was
given — it says nothing about whether €11,904, 15 July 2026, VPD routing
rules, APS handling, and consular missions match current DAAD / uni-assist /
Federal Foreign Office sources. Internal coherence ≠ external correctness.
**Shape:** spot-check money facts + key deadlines + VPD/APS routing against
live sources; file diffs as policy data updates (which is exactly what the
versioned policy layer is for — and a good first live exercise of approval
invalidation on policy drift).
**Resolution (2026-09-06):** checked against live sources; 3 files bumped
to 2026.09.1; `tests/test_sources.py` (7, structural) added; 119/119 green.
- money_facts: €11,904/yr + €75/€30 + €75 visa VERIFIED; phantom €1,091/mo
  removed (monthly corrected to €992); fee schedule moved from code
  (PaymentAgent.FEE_HINTS) into versioned data; SEMESTER_FEE corrected
  320→358 (Berlin WiSe 2026 incl. Deutschlandsemesterticket).
- anabin_rules: Syria ≥70% subject-restricted / 60–69% Studienkolleg VERIFIED;
  other rules remain illustrative (spot-check, not audit).
- country_requirements: APS scope VERIFIED for India/China/Vietnam; Mongolia
  ADDED (2 sources); VPD 4–6 weeks / 1-year validity / July 15 + Jan 15
  corroborated.
- Invalidation exercised on a REAL file bump (demo/f4_bump_probe.py): a signed
  approval bound to money 2026.09.1 dies with a policy:money_facts delta
  after the file moves to 2026.09.2. Full table: F4_SPOTCHECK_REPORT.md.

## F-5. Legacy mapping debt (Build-2 records that never existed)
**Status:** open, visible as `migration-gap` tickets on migrated cases.
Migrated history cannot satisfy three invariants because Build 2 never kept
the underlying records: admission letter/status (`R-VISA-GATE`,
`R-ENROL-M10`), M10 receipt (`R-ENROL-M10`), payment preparations
(`R-PAYMENT-MATCH`). Migration provenance (covering approvals stamped
`origin=legacy-migration`) is complete and honest; these gaps are *mapping*
debt, not *authorization* debt. Do NOT fix by minting synthetic records —
that would be manufacturing compliance. Fix (if ever) by sourcing real
records or by an explicit, product-approved grandfathering rule with its own
provenance stamp.

## Closed by 3.2
- Approval-section + system-field closures (APPROVE internal-only,
  R-LEDGER diff rules, unpatchable system fields). See README §3.2.

## Closed by 3.3 (F-1)
- R-ACTOR: classified actors, owner-only approval, delegate grants,
  svc-only execution, admin policy-plane only (`check_actor`).
- R-COVER signer binding: cover must be owner-signed or legacy-provenanced.
- API bearer keys, server-side identity stamping, no raw commitment path.
- Proof suites: `tests/test_actor.py` (11), `tests/test_api.py` (7).
- Open production gap (tracked, not forgotten): keys are process-memory;
  restart invalidates them. Real identity store before real users.

## Closed by 3.1
- R-COVER: commitment-shaped state requires a covering executed approval
  (`nansen/core/invariants.py::commitment_units`, `_r_cover`).
- R-LEDGER: payments append-only, submissions forward-only + immutable refs,
  route/visa changes via approved execution, enrolment anchors write-once
  (`check_transition`, enforced in `CaseStore.apply`).
- Migration provenance: minter and checker share `commitment_units`;
  residual gaps recorded as tickets (`CaseStore.migrate_legacy`).
- Regression suite: `tests/test_cover.py` (17 tests: 5 bypasses + units +
  window + smuggling + full-flow + 6 ledger + migration).

## F-8 — Harness 4.2: DocumentQCAgent (cross-script names) — CLOSED 2026-09-06 (Build 4.2; xfail flipped to pass; see docs/harness/agents/DocumentQCAgent.md)
**Exposed by:** Build 4.1. When the harnessed vault clerk reads the Arabic
name off the Thanawiyya and the student confirms it *as printed*, the robot
`DocumentQCAgent` exact-matches it against the Latin profile name and
REJECTS the document (Failure B false-positive).
**Fix:** harness QC with task `document.qc`: `NAME_VARIANT` (transliteration,
WARN) vs `NAME_MISMATCH` (different person, BLOCK); cross-document
grade/date consistency; same six-rule leash; robot floor keeps exact-match
as a WARN, not a REJECT.
**Guard:** `tests/test_harness_vault.py::test_cross_script_name_is_not_a_mismatch__exposed_by_4_1`
is a **strict xfail** — it must flip to pass when 4.2 lands (and will fail
the suite if it flips early by accident).
**Also carried:** ref-based extraction matching (prompt v2); vision/OCR
reader; labelled bundle set for threshold calibration (docs/harness/ROLLOUT.md).

## F-9 — Deterministic transliteration at the QC floor — OPEN
**From:** Build 4.2. Without a model, every cross-script name goes to a
human. An ICAO 9303 Arabic→Latin table (then Devanagari, CJK pinyin) would
let the floor clear the common cases deterministically and reserve the
model for the hard ones. Also: per-token script detection for mixed-script
names (current check uses the first letter).

## F-10 — Build 4.3 TranslatorAgent known limits (OPEN, low)
- `_lang_guess` is a hint-word heuristic on the Latin portion; a real language-id library belongs at the floor once the vision/OCR reader lands.
- Certification is detected by attestation keywords ("beglaubigt", "certified translation"…), not by a translator-register lookup.
- Verification pairs compare against the vault doc's bounded `content` preview (≤`_MAX_PREVIEW`), not the object-store original.
- `translation.rejected` is ledger-only (no lifecycle transition) — by design, but the status board should surface it.

## F-11 — Build 4.4 QualificationAgent known limits (OPEN, low)
- Category-name veto is a substring check on the four category names; paraphrases ("you can study anything") pass the veto and rely on the citation rule + templated UI copy.
- `RULE_TITLE_AMBIGUOUS` / `CERTIFICATE_NOT_IN_TABLE` only ever come from the model; no floor logic emits them.
- 10 of 12 anabin rows are still "illustrative extract — verify" (`RULE_ILLUSTRATIVE` INFO fires). Corroborate per country as F-4 did for Syria — data change only, never code.
- `qualification.explanation*` fields ride on `Record(extra="allow")`; promote to typed fields when the student UI reads them.

## F-12 — Build 4.5 AdmissionRouteAgent known limits (OPEN, low)
- Route-word veto is lexical (directive verb within 60 chars of a route word); paraphrases pass and rely on rule 7 + templated UI copy.
- `ROUTE_CONDITION_UNMET` only ever comes from the model; floor does not evaluate conditions against facts.
- `from_hzb` rule ids are synthetic (`hzb:<category>`); add table ids to `_citable` when the route table gains them.

## F-13 — Build 4.6 ProgrammeDiscoveryAgent / catalogue known limits (OPEN, low)
- Language-gap check is model-side; add a deterministic CEFR-vs-certificate table at the floor.
- `PROGRAMME_DEADLINE_TIGHT` requires `today` in the payload.
- Active-catalogue override is process memory; persist uploaded bytes + version in production.
- XLSX formulas read as cached values only.

## F-14 — Build 4.7 Visa / ConsularRouting known limits (OPEN, low)
- Amount veto is a regex over euro-marked numbers; unmarked numbers pass and rely on the prompt.
- `DOSSIER_EXPIRY_RISK` needs `applicant.planned_stay_until`; service does not pass it yet.
- Mission veto is table-driven; a mission absent from `consular_missions.json` is not caught — add rows (data, not code).
- `visa.submit_blocked` is ledger-only.

## F-15 — Build 4.8 case.explain known limits (OPEN, low)
- Date veto knows English month names only; German date forms rely on the prompt.
- Outcome veto: 4-word negation window; long parentheticals can slip a claim through.
- `CASE_QUESTION_UNANSWERABLE` is prompt-side only.
- Legacy `TrackingAgent.STAGES` (13 buckets) and the 34-state lifecycle coexist; the `view` keeps both. Consider retiring the bucket view once the UI reads `lifecycle`.

## F-18 — Build 4.11 insurance / language known limits (PARTLY CLOSED 4.12.1 — see below; calibration items remain OPEN)
- Illustrative rows to calibrate before go-live: `insurance.cover_from`, `lang:threshold.ENGLISH`, `lang:accepted.ENGLISH`, `lang:prep_weeks_per_level`, `lang:booking_lead_weeks`. Statutory insurance rows (§ 5, § 8, § 199a SGB V) need a legal review date.
- `programmes.selected` has no `semester_start` and the itinerary no `arrival_date` → `INSURANCE_COVER_GAP` only fires with caller-supplied facts; `INSURANCE_AGE_LIMIT` falls back to `today`. Add both fields to the case (same gap as `visa.expiry`, F-17).
- Insurance floor measures DECLARED type; the letter's type is only cross-checked by the AI (`INSURANCE_TYPE_MISMATCH`).
- Certificate veto is a family list (`lang:known_certificates`); unknown families slip through. Catalogue rows should carry `language_level_required` so the B2 default stops being a guess.
- `language.reading` has no confirmation step (nothing lands from it) and is therefore outside the R-AI-ADVISORY form clause — by design, but note it.
- Test pins: 4.10 tests hard-coded `@2026.09.0` and broke on the 4.11 data bump; now read `policy_versions()` at import. Keep it that way.

## F-17 — Build 4.10 form.read known limits (OPEN, medium: calibration)
- `form_rules.json` rows flagged `illustrative` (scam signals, Anmeldung document list, first-issue fee €100, 8-week renewal lead) must be calibrated against the current Bürgeramt / Ausländerbehörde sheets before go-live — data change, not code. Statutory rows (§ 551, § 573c BGB; § 17, § 19 BMG; § 16b AufenthG) should get a legal review date.
- The floor measures DECLARED facts; a student who declares 700 while the contract says 1,400 is only caught by the AI reading + `mismatches` (or a human). Consider a floor cross-check once the vault provides structured OCR fields.
- Amount veto is digit-based: amounts written in words slip through (same class as F-12/F-13).
- `case.visa` has no `expiry` field; `permit_review(..., visa_expiry=)` is a stop-gap — add `visa.expiry` to the record and drop the argument.
- `LEASE_TERM_ENDS_EARLY` needs `programmes.selected.semester_start`; the demo fixture lacks it.
- R-AI-ADVISORY's form clause checks `housing.lease` ∪ `housing.secured` for landed values; `housing.secured` legacy keys (`provider`, `contract_start`) could collide with AI field names — keep AI field vocabulary distinct or namespace it.

## F-16 — Build 4.9 case.anomaly known limits (OPEN, medium: calibration)
- `sla_profile.json` medians are an ILLUSTRATIVE ops baseline; calibrate on live cases before P2 `CASE_STUCK` tickets reach advisors (false-alarm fatigue).
- `snapshot()` derives state-entry time from event summaries; add `status_since` to the case.
- Silence/instruction vetoes are phrase lists.
- Sweep does not compute `next_actor` for PATTERN_SILENT (use `explain_slice`).


## F-25 — v3 landing integration gaps (OPEN, low)

- The v3 bundle is shipped as-is (minified React, hash router): its designed in-bundle `/app/*`
  screens are never shown — the bridge hands those routes to the working shell. Updating the
  landing means replacing the file; the bridge regex (`/#?/?#?/app…`) must survive.
- Bundle quirks observed, not fixed: `#early-access` and `#imprint` anchors have no target
  sections; the corridors globe is decorative (product truth lives in the policy files); Google
  Fonts CDN (no self-host) — offline the page falls back to system-ui.
- Consent *changes* (unticking after grant) still need a spine route; Privacy is read + export +
  erase today.

## F-24 — Landing: mockup shipped, production step deferred (OPEN, low)

Build 6.2 shipped the brief-v2 mockup at `/landing` (see `landing/README.md`). Still open for a
production build: `/start` four-field flow into `POST /cases`; OG 1200×630 + 1080×1920 story asset;
cookieless analytics with the room funnel; **primary-source URLs added to `money_facts.json`** so
the evidence card can show live links (brief §9.2 — a half-day of re-verification); the 3-second
test with eight audience readers; Lighthouse ≥ 95/100/100 and Instagram in-app browser passes;
Astro/static build with the §7 budgets.

## F-23a — Build 6.1.1 fixes (CLOSED)

- Signed-out welcome collapsed into the hidden nav's 190 px grid track → `#shell.nonav`.
- Spurious approval invalidation (`bound null` vs `current <absent>`) → `_drift` normalises absence; regression test added.
- SUBMISSION gate minted before preflight ran → planner guards; late deadline now a BLOCKED preflight card, and the
  card offers a one-click rehearsal clock (`setclock`), instead of a dead end after signing.
- UX polish: busy-state buttons, focus lands on the card after render, toast bottom-right, sample-fill on welcome.

## F-23 — Build 6.1 UI known limits (OPEN, medium)

- Files are text (`content`), not bytes: no drag-and-drop, no OCR (with F-22; beta W4 encrypted uploads + pdftotext).
- No forms yet for `translations` and `budget` (the beta path needs neither); add per `docs/ui/UX.md` §9.
- Keys in `localStorage`, minted in process memory: no magic-link login, one browser = one key (beta W3).
- No notification when an EXTERNAL card is waiting (daily e-mail is beta W5).
- Outreach research/confirm-contacts UI untested against a live research result (API path covered).
- `world.reported` rows are ledger-only claims by the reporter; when portal integrations arrive, the observed event
  must be distinguishable from the reported one (basis already carries `reported_by`).
- Closes the F-22 item "stop cards need a UI to render `resume_hint`": rendered as `<code>` when no form exists.

## F-22 — Build 6.0 Autopilot known limits (OPEN, medium)

- The planner is a hand-written decision list over lifecycle states, not derived from `TRANSITIONS`; a changed transition needs a planner edit (the no-rule `BLOCKED` card makes the gap visible, not silent). Consider a test that walks every state in `STATES` through `plan()` on a synthetic case.
- `STUDIENKOLLEG` has no submission path (`BLOCKED` at APPLICATION_READY); `HOCHSCHULSTART` reuses the portal path.
- The outreach board is not consulted (no "2 replies due" card); the CRM stays a side desk.
- Stop cards are data; the daily e-mail / HTMX UI (beta plan W3–5) must render them — `resume_hint` is written for that.
- `files` are vault dicts, not bytes: upload/OCR plumbing remains the beta plan's job.
- `_gated` two-phase reuse keys on (op, facts hash, summary); a summary that embeds a volatile value (none today) would defeat the reuse — keep gate summaries fact-stable.

## F-21 — Build 5.1 dispatcher known limits (OPEN, low–medium)

- Only 4 call sites pick up the phone (DeadlineManager, Visa, Enrolment, Outreach); the other permitted edges in `agent_graph.json` are unused.
- Asked values are the callee's **floor** outputs; a callee's AI suggestions stay advisory and are not consumed by the caller (by design for now — revisit once F-19's real-model week has calibration numbers).
- No per-callee timeout or cost budget; leashes are depth (3), fan-out (8), cycle, allow-list only.
- Edges were hand-derived from the atlas prose; when a chair changes, regenerate the atlas and diff the graph. Consider a generated `graph.md` from the JSON.
- Trace entries are covered only by the root event's hash chain, not signed per hop.
- Optional: expose `GET /graph` (read-only) so the UI can draw the switchboard.

## F-20 — Build 5.0 OutreachAgent known limits (OPEN, low–medium)

- Fetcher is a plain GET (no JS rendering, no search): the student finds the *pages*, the chair finds the *people* on them. A `contact_page_url` catalogue column would make research one click.
- Language veto is marker-based (DE/EN); mixed-language mail may be mis-vetoed; numbers as words pass. Quiet hours are informational (UI), not enforced.
- One-thread-per-programme is WARN, not BLOCK (playbook). No calendar/notification integration — `due` is computed on read.
- `outreach.proposals.reply` holds one pending reply proposal at a time (confirm before logging the next on the same case).

## F-19 — Build 4.12 narrator voices: calibration + known limits (OPEN, medium)

- The vetoes in `nansen/agents/narrate.py` are regex leashes, not understanding: a paraphrased directive ("it would be wise to settle the semester fee") and a number in words ("thirty euros") both pass. Before real model traffic, sample `needs_human` / `unverified` / `rejected:*` from the ledger `basis.narration` weekly and grow the veto tables from what is found. Single-digit counts are checked only with a unit / plural noun.
- `payments.voice` keeps only the latest payment's voice (one record per case); the full history is in the transient outputs + ledger basis. If staff need per-payment voices on the record, add a `voice` key per executed receipt — behind R-COVER's counting, which ignores unknown keys, but verify.
- Travel's `semester_start` and Enrolment's `semester` still arrive via caller payload (F-18) — the voice can only quote what the caller passed.
- Privacy: `export_data` / `erase_data` are deliberately never narrated (a voice saying "your data has been erased" is a claim the spine cannot let a model make). If a receipt is wanted there, narrate the *ledger event*, not the outcome.
- Stub reader under `NANSEN_READER=stub` returns the default dict; nearly every 4.12 narration is then vetoed (it quotes nothing) — expected; use `StubReader(script=...)` for realistic smoke runs (see the demo).


## F-17 / F-18 case-record gaps — CLOSED (4.12.1)

- `visa.expiry` (VisaState): lands with the grant via `visa_poll(cid, "GRANTED", expiry="YYYY-MM-DD")`; `permit_review` measures the Ausländerbehörde appointment against it without the caller repeating it (`visa_expiry=` still accepted as an explicit correction and wins).
- `semester_start`: a **catalogue column** (`programmes.json`, CSV/XLSX templates, `OPTIONAL_STR` + `TEMPLATE_COLUMNS`; staff data, content-hash versioned, never code). `travel_plan` defaults to it and refuses honestly when neither the catalogue nor the caller knows it; insurance cover-gap and Anmeldung facts read it from `programmes.selected`.
- `travel.arrival_date` (TravelState): set by `travel_plan(arrival_date=)` and confirmed/corrected by `arrival(arrival_date=)`; TravelAgent flags an arrival after semester start on the receipt (floor); insurance cover-gap and Anmeldung `move_in_date` fallback read it.
- Tests: `tests/test_case_facts.py` (4). Remaining F-18 items (illustrative insurance rows to calibrate; declared-type floor; family-list veto) stay open.

## F-26. My assist connector: mock foundation only (OPEN)

The standalone synthetic portal, preliminary contracts and Build 2 Playwright
mock worker are documented in `docs/integrations/MY_ASSIST_MOCK.md`. They are
not a live integration or production-safe environment. The existing application service
still records simulated uni-assist submissions and must be isolated from any
live path before release. Next: converge the mock execution interface with the
proposed domain adapter; strengthen failure coverage; durable action/outbox, single-writer locks, trusted worker
results, spine evidence and approval binding; isolated remote browser/takeover
with actual credential and evidence safeguards; additional mock failure modes.
Obtain written uni-assist clarification before enabling any real automation,
including attended automation; perform security/privacy review before pilot.

## F-27. Build 3 coordinator follow-through (OPEN)

Mock PostgreSQL execution foundation and tests exist; see
`docs/harness/BUILD_3_REPORT.md`. Before treating the full handoff as complete,
implement process-level worker/browser quiescence and takeover arbitration,
durable worker service and scheduled reaper, an authoritative absence/human
resolution and explicit rearm flow, stronger independent evidence provenance,
and production security/identity/spine contracts. DB fencing alone does not
stop an orphaned browser from clicking. No live portal access is enabled.

## F-28. Build 3.1: integrate worker death with all coordinator release paths (OPEN)

Experimental Linux PID-namespace containment has real Chromium/process-death
tests; see `docs/harness/WORKER_CONTAINMENT_3_1.md`. It is NOT integrated into
`Coordinator.recover`, `complete` or `cancel`: those methods can still release
an account lock without a verified worker death. Persist lease-bound containment
identities and enforce termination verification before all lock-release and
reassignment paths, including supervisor restart/failure cases. Until then the
stale-browser problem remains open. No live automation is enabled.

**F-28 progress:** the default strict mock path now persists a boundary and
termination evidence, gates account-lock release with PostgreSQL triggers, and
quarantines unknown writes. Real local cgroup/Chromium tests cover the specified
supervisor-death crash point. The legacy mock demo explicitly bypasses the gate;
it is regression-only. F-28 remains OPEN: remove/isolate that bypass from any
release path, integrate actual durable jobs, separate verifier database/workload
identity and privileges, build a durable watchdog/supervisor, and validate the
remaining races and operational failure modes. See the updated containment doc.


### F-28 — Build 3.1 remains open (latest)

Separate mock PostgreSQL roles, one-pass database-discovering watchdog, no-legacy-lease migration, and revised strict demo added. In-process durable worker bridge disabled. G5 has an explicit expected-failing adversarial test because coordinator SQL can erase unknown outcomes. General contained command execution and a deployed independently authenticated verifier/watchdog remain absent. The full suite has 15 failures in legacy durable tests that require migration to strict lifecycle semantics. Do not advance to Build 4; see `docs/harness/WORKER_CONTAINMENT_3_1.md`.


### F-28 — source review response: restricted DB prototype, still open

Migration 012 introduces a fail-closed DB mutation gate, restricted-role grants and a narrow mock create/claim API. Direct coordinator DML is revoked; runtime migrations and privileged runtime credentials are rejected. The old coordinator, watchdog and strict demo are not ported and fail closed; the general worker lifecycle and authoritative reconciliation remain unimplemented. Targeted adversarial tests pass with synthetic evidence; full suite: 1 failed, 445 passed, 44 errors. Original 15 failures are classified individually with original/current logs in docs/harness. Do not advance to Build 4.


### F-28 — Build 3.1.2 partial restricted lifecycle

Added DB-validated request creation, worker-login-bound claims, separate mock approval, restricted revocation and fixture-only start barrier. No runtime can establish a trusted launcher attestation; path-only verifier and coordinator registry activation are disabled. Watchdog discovers/revokes but cannot kill or verify. Real reconciliation, full mock demo and 45 regression failures/errors remain unresolved. See `docs/harness/BUILD_3_1_2_REPORT.md` and `BUILD_3_1_2_FAILURE_CLASSIFICATION.md`. Stay in Build 3.1.2; do not advance to Build 4.
