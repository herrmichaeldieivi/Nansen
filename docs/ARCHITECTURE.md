# 🧭 Nansen Platform — Agent Fleet (MVP scaffold)

Agent-based architecture for **German university admissions, end to end** —
from certificate recognition and programme discovery through visa, enrolment,
and orientation. Implements the deep-research report
(`uploads/nansen-deep-research-report.pdf`).

## Security status — prototype only

Not ready for public deployment or real student data. Cases, bearer keys, and
locks live in one process; restarting loses them and multiple server workers do
not share state. A database transaction and durable authentication are still
required. Other reported issues (including SSRF, public endpoints, outcome
provenance, idempotency payload matching, blanket autopilot signing, incomplete
erasure, and data freshness) remain open. A previously passed preflight is not
yet automatically revalidated at submission if the deadline or other facts
have since changed; do not treat it as a durable deadline guarantee.

The case-creation API generates its own case ID and rejects unknown fields.
`POST /case/{id}/mutate` now accepts **only** `patch` and `expected_version`;
client-provided `event`, `transient`, `actor`, and other control fields are
rejected. Internal services retain their separate lifecycle interface. This is
a breaking change for API clients that used the previous free-form payload.

Student IDs are server-managed and immutable after creation. Public API date
overrides are ignored; checks use the server's local date, so its timezone and
clock must be configured correctly. Internal tests can inject their own clock.
Preflight no longer fills missing birthdate, contact email or language status
with sample values, and raw callers cannot write preflight results. The UI's
old demonstration clock has been removed.

## Agent count — the miscount, corrected

The report says *"26 atomic"* in one place, but the atomic tables (§2,
pp. 5–8) actually list **28**:

| # | Agent | # | Agent |
|---|-------|---|-------|
| 1 | QualificationAgent | 15 | ConsularRoutingAgent |
| 2 | ProgrammeDiscoveryAgent | 16 | FinanceAgent |
| 3 | LanguageAgent | 17 | InsuranceAgent |
| 4 | DocumentVaultAgent | 18 | HousingAgent |
| 5 | TranslatorAgent | 19 | TravelAgent |
| 6 | DocumentQCAgent | 20 | AnmeldungAgent |
| 7 | AdmissionRouteAgent | 21 | ResidencePermitAgent |
| 8 | VPDPreparationAgent | 22 | EnrolmentAgent |
| 9 | UniAssistAgent | 23 | CourseRegistrationAgent |
| 10 | UniversityPortalAgent | 24 | OrientationAgent |
| 11 | DeadlineManagerAgent | 25 | StudentServicesAgent |
| 12 | PaymentAgent | 26 | MonitoringAgent |
| 13 | TrackingAgent | 27 | EscalationAgent |
| 14 | VisaAgent | 28 | PrivacyGDPRAgent |

Plus the **CaseManagerAgent** orchestrator (§3) = **29 classes** in this repo
(`nansen/agents/`). The report's "28 total" undercounts by one — this README
is the source of truth: **28 atomic + 1 orchestrator = 29**.

> Note: several agents double as part-orchestrators per §3 (Translator,
> DocumentQC, Payment, Monitoring/Escalation, ConsularRouting, Privacy) —
> that behaviour is implemented inside their classes.

## Layout

```
nansen/
├── nansen/
│   ├── core/          # BaseAgent, Pydantic models (§5), EventBus, Store
│   ├── agents/
│   │   ├── pre_application.py  # Qualification, ProgrammeDiscovery, Language, AdmissionRoute
│   │   ├── documents.py        # DocumentVault, Translator, DocumentQC, VPDPreparation
│   │   ├── application.py      # UniAssist, UniversityPortal, DeadlineManager, Payment, Tracking
│   │   ├── pre_arrival.py      # ConsularRouting, Visa, Finance, Insurance, Housing, Travel
│   │   ├── arrival.py          # Anmeldung, ResidencePermit, Enrolment, CourseReg, Orientation, StudentServices
│   │   └── platform.py         # Monitoring, Escalation, PrivacyGDPR, CaseManager (orchestrator)
│   ├── data/          # anabin_rules.json, programmes.json, consular_missions.json
│   └── api/app.py     # FastAPI control plane + dashboard
├── demo/demo_journey.py  # end-to-end run exercising all 29 agents
└── tests/test_agents.py  # 24 pytest cases
```

Each agent is an **independent class** (own inputs/outputs/integrations/
failure modes, retries with backoff, audit trail) grouped into phase modules
for maintainability — split into microservices later without changing logic.

## Key encoded rules (from official sources, per report)

- **HZB classification** via DAAD/anabin-style rules table (`anabin_rules.json`),
  incl. APS flag for China/India, Studienkolleg fallback, human-review gate.
- **Deadlines**: 15 July / 15 Jan defaults; uni-assist submission = deadline−60d;
  post-admission cascade (finance → visa → housing → enrolment).
- **uni-assist**: fee must clear before evaluation; 4–6 week eval; missing-doc loop.
- **Blocked account**: €11,904/yr (€992/mo), env-overridable (`NANSEN_BLOCKED_AMOUNT`).
- **Consular routing** with exception cases (e.g. Syria → Beirut/Amman/Istanbul).
- **Enrolment gate**: admission letter + semester fee + M10 insurance proof.
- **SLAs** env-configurable: `NANSEN_SLA_UA_WEEKS=6`, `NANSEN_SLA_VISA_WEEKS=8`, `NANSEN_SLA_PAYMENT_DAYS=2`.
- **Failure handling** (§6): retries, QC reject→re-upload loop, prereq pausing
  (never fail downstream), human-in-the-loop, full audit trail.
- **GDPR**: consent registry, DSAR export, erasure.

## Quickstart

```bash
cd nansen
pip install -r requirements.txt

# 1. run the full journey (all 29 agents, Syrian student → TU Berlin)
python -m demo.demo_journey

# 2. run tests
pytest -q

# 3. start API + dashboard
uvicorn nansen.api.app:app --host 0.0.0.0 --port 8000
# → open http://localhost:8000  (fleet dashboard)
# → POST /run  {"agent": "QualificationAgent", "payload": {"certificate": {...}}}
# → POST /demo  (full journey via API)
```

## State machine (CaseManagerAgent, §3)

```
PROSPECT → QUALIFIED → ROUTE_DECIDED → DOCS_READY → SUBMITTED → UNDER_REVIEW
→ ADMISSION → FINANCING → VISA_PROCESS → ARRIVED → REGISTERED → ENROLLED → ACTIVE_STUDENT
```

Every domain event routes through the CaseManager: it checks prerequisites,
advances state, and emits the next `invoke:<Agent>` actions. Missing inputs
pause the case with a student notification instead of a downstream failure.

## Production hardening (roadmap §8)

- Replace `Store` (in-memory) with Postgres + S3 (encrypted), `EventBus` with Kafka/Redis.
- Replace uni-assist/Hochschulstart/embassy simulators with web-automation connectors.
- Swap JSON rule tables for live DAAD/anabin + AA jurisdiction feeds.
- Add Temporal/Cadence workflow engine behind CaseManagerAgent; Prometheus/ELK
  behind MonitoringAgent; Jira/Twilio behind EscalationAgent.

## Build 2 — the Application OS (master-map upgrade)

The correction from the A→Z master map: not "an application tracker" but
**canonical Application spine + AdmissionRouteEngine + DeadlineCascade +
post-admission workflow**. Admissions is a dependency graph with failure
points, and the build now reflects that:

- **`nansen/core/route_engine.py`** — explainable `decide()` over
  country/qualification/year/school/subjects/grades/exam/prior-study/programme.
  Verdicts: `DIRECT_GENERAL`, `DIRECT_SUBJECT_RESTRICTED`, `STUDIENKOLLEG`,
  `PRIOR_STUDY_REQUIRED`, `SPECIAL_PROCEDURE`, `UNKNOWN_REQUIRES_REVIEW` —
  each with source, source date, confidence, reason, supporting docs.
- **`nansen/core/cascade.py`** — upstream chain from the final deadline
  (APS → qualification → language → translations → docs → VPD → uni-assist →
  buffer → hard cutoff) and downstream chain from admission (visa booking →
  finance → visa → housing → insurance → travel → enrolment → Anmeldung →
  permit). Route/APS-aware profiles; kinds hard/external/recommended/buffer.
- **`nansen/core/lifecycle.py`** — ~34-state machine
  (`PROSPECT → … → ACTIVE_STUDENT`); every transition declares required
  conditions, documents, deadline, actor, evidence, failures, recovery,
  escalation. `CaseManagerAgent` now runs on it.
- **`nansen/core/spine.py`** — canonical case graph assembling
  student/qualification/route/programme/docs/deadlines/decisions/finance/visa/
  insurance/housing/travel/residence/enrolment/courses/privacy in one view
  with a completeness score.
- **`nansen/core/failures.py`** — failure tree A–L playbooks, 9-class
  rejection taxonomy, visa-refusal classes, missing-doc emergency protocol.
- **`nansen/core/preflight.py`** — Phase-12 pre-submit validation
  (identity/academic/language/application/files, 15 checks).
- **Dated reference data**: `money_facts.json` (blocked amount with
  effective/source — incl. the flagged 2026 €1,091/mo inconsistency),
  `country_requirements.json` (per-country doc extras), dated consular
  missions (Syria → Amman/Beirut/Riyadh/Cairo/Kuwait/Erbil/Istanbul,
  Damascus closed), per-programme VPD/certification/conditional-language
  rules. Operational app states (`DRAFT…EXPIRED`) added to TrackingAgent.

```bash
python -m demo.demo_os        # the 4 OS pieces, focused demo
pytest -q                     # 24 fleet tests + OS tests
# new endpoints: POST /route/decide, POST /cascade, POST /preflight,
# GET /failures[/{code}], POST /failures/classify-rejection,
# GET /spine/{app_id}, GET /lifecycle
```

## Build 3 — One spine (the inversion)

- **One canonical `ApplicationCase`** (`nansen/core/case.py`) — the ONLY source of truth.
- **Single write path** (`nansen/core/case_store.py`): every change flows through
  `apply()`: schema → optimistic concurrency (version + idempotency) →
  lifecycle gate → 10 cross-entity invariants → approval check → commit.
- **Six proposing services** (`nansen/services/`) — eligibility, documents,
  application, postadmission, enrolment, platform. They compute proposals with
  the 29 now-stateless agents and propose mutations. They never own state.
- **Propose → validate → approve**: filing, paying and sending are gated ops
  (`route.confirm`, `payment.execute`, `submission.execute`, `visa.execute`,
  `enrolment.execute`). Approvals are bound to exact facts + policy versions;
  any drift invalidates with a human-readable delta and the student is asked again.
- **Rule/policy versioning**: every data table carries a version; overrides are
  data updates (`set_override`), never deploys — and they invalidate stale approvals.
- **Legacy migration**: `CaseStore.migrate_legacy()` lifts old Store snapshots
  into coherent cases (covered by test).

Acceptance test: `POST /cases/demo` then `GET /spine/{case_id}` → one coherent
object, all entities nested, a single status enum — provably not fan-out
aggregation (`tests/test_case.py::test_store_holds_only_cases`,
`test_agents_hold_no_state`). Full saga + violation proofs: `python -m demo.demo_spine`.

## Build 3.1 — authorization lives in the data (R-COVER + R-LEDGER)

Adversarial probing found all five gated ops bypassable via PATCH (approval
was kind-gated, not state-gated). Fixed in one pass:
- **R-COVER**: commitment-shaped state requires a covering EXECUTED approval
  for the matching op (`commitment_units` is the shared counter).
- **R-LEDGER**: payments append-only, submissions forward-only with immutable
  refs, route/visa changes via approved execution only, enrolment anchors
  write-once. Recorded outcomes (decisions, poll results) still evolve via notes.
- **Migration provenance**: legacy commitments get covering approvals stamped
  `origin=legacy-migration`; residual mapping gaps become tickets on the case.
- Regression suite `tests/test_cover.py` (17 tests). Open follow-ups (actor
  auth, observation boundary, gate candidates, source spot-check) in
  `FOLLOW_UP.md`.

## Build 3.2 — approval-section + system-field closures
Novel adversarial probes found PATCH-forged approval records (mint-your-own-
cover vs R-COVER) and event-log replacement going through. Closed: APPROVE
kind is internal-only (marker), approvals-section diffs constrained to the
decision edges, EXECUTE carries only its own marking, system fields
(events/version/idempotency/case_id/created_at/policy_versions) unpatchable.

## Build 3.3 — actor authentication (F-1)
R-ACTOR: classified actors (student/delegate/svc/admin), owner-only approval,
granted delegates (no approve/execute/grants), svc-only execution, admin
policy-plane only; R-COVER now requires owner-signed (or migration-
provenanced) cover. API mints bearer keys, stamps identity server-side,
ignores client actor/by, and exposes no raw path to commitments.
`tests/test_actor.py` (11) + `tests/test_api.py` (7). 112/112 green.

## Build 3.4 — source-material spot-check (F-4)
Live sources corroborate €11,904 (€992/mo), uni-assist €75/€30, visa €75,
Syria ≥70% subject-restricted, APS for India/China/Vietnam/Mongolia, VPD
4–6 weeks / 1-year validity, July 15 + Jan 15 deadlines. Phantom €1,091/mo
figure removed; fee schedule moved from PaymentAgent.FEE_HINTS into
versioned money_facts.json; SEMESTER_FEE corrected €320→€358 (Berlin WiSe
2026 incl. ticket). money/anabin/country data bumped to 2026.09.1;
`tests/test_sources.py` (7 structural tests, no pinned amounts);
`demo/f4_bump_probe.py` proves a real file bump invalidates bound approvals.
119/119 green. Full verdict table: F4_SPOTCHECK_REPORT.md.

## Build 4.1 — the first harnessed agent (DocumentVaultAgent)

AI enters the building the way new staff do: on a leash, in one chair, with
the vault door still locked. `nansen/harness/` is the leash — see
[docs/harness/README.md](docs/harness/README.md).

- **Robot floor + AI eyes.** The old checklist clerk still runs on every
  intake; the model sits on top and may only ADD findings. Model off ⇒
  identical to Build 3, flagged `reader: none`.
- **Proposals, not facts.** Everything the model reads lands under
  `documents[i].reading.proposed`. The record takes those values only when
  `student:{owner}` confirms — enforced by a new spine rule
  **R-AI-ADVISORY**, tested from six directions (service / delegate / raw
  PATCH by service and owner / minted confirmation / write-once).
- **Layal's missing page** (the case that started this) is caught at
  upload: `MISSING_PAGE BLOCK` ⇒ doc on `HOLD` ⇒ not on file ⇒ case stays
  `DOCUMENTS_REQUIRED` until she re-scans; the old file is `SUPERSEDED`,
  never deleted.
- **Provenance in ink.** reader / model / prompt version / confidence in
  the ledger `basis` and on the document; `confirmed_by` write-once.
- **Degrades, never fails.** Garbage JSON, outage, crash, prose — the floor
  result stands; `Harness.read` never raises.
- **Pluggable eyes.** `NullReader` (default) · `StubReader` (tests/demos) ·
  `HttpLLMReader` (any OpenAI-compatible endpoint via `NANSEN_LLM_URL`).

Run: `python -m demo.demo_harness_vault` · Tests: `tests/test_harness_vault.py`
(22 + 1 strict xfail that 4.2 must flip) · Rollout order for the other
chairs: [docs/harness/ROLLOUT.md](docs/harness/ROLLOUT.md).

## Build 4.2 — the second harnessed agent (DocumentQCAgent)

4.1 caught Layal's missing page — and exposed that the robot QC next to it
**rejected her for a certificate written in Arabic**. 4.2 fixes that at two
layers and hardens the leash for everyone:

- **Floor:** a name in another script is `NAME_SCRIPT_DIFFERS` (WARN, "a
  human should confirm"), never a rejection; same-script differences after
  Unicode normalisation stay `NAME_MISMATCH` (BLOCK). Model off ⇒ Layal
  passes with a note.
- **Eyes (`document.qc`):** `NAME_VARIANT` clears the note with the mapping
  in the trail (`ليال حداد = Layal Haddad`); `NAME_MISMATCH` escalates;
  `GRADE_MISMATCH` / `DATE_INCONSISTENT` surface as WARNs.
- **Kernel (all agents):** rule 3b — an AI `BLOCK` below threshold becomes
  WARN + `needs_human` (nobody is rejected on a hunch); ref-based matching
  (prompt v2). And the AI still cannot clear a floor BLOCK: a 0.99
  "probably a nickname" loses to "different person".
- `failure_code` now classified by what *blocked*, not incidental notes.

Run: `python -m demo.demo_harness_qc` · Tests: `tests/test_harness_qc.py` (19)
+ the 4.1 strict xfail, now passing · Docs:
[docs/harness/agents/DocumentQCAgent.md](docs/harness/agents/DocumentQCAgent.md).

## Build 4.3 — the third harnessed agent (TranslatorAgent)

Failure C — "translation problem, re-check name/grades character by
character" — had a code but no detector. Now it has one, in two layers:

- **Floor (no model):** a format-independent **digit signature** of the
  original (Arabic-Indic/Persian digits mapped) must survive into the
  translation — `٨٢٫٤ → 84.2` is a BLOCK; wrong language / empty file BLOCK;
  missing sworn-translator attestation is a WARN (`certified=false`).
- **Eyes (`translation.check`):** omissions the floor cannot see (`Chemie 79`
  → `Physik 79`), swapped names; transliteration recorded as a variant, not
  raised as a problem. Same leash: the AI cannot clear a floor BLOCK, an
  uncertain AI cannot block.
- **Two modes, one contract:** no uploads ⇒ DISPATCH exactly as Build 3;
  uploads ⇒ VERIFY. A rejected pair is written to the ledger
  (`translation.rejected`, Failure C) and the case does **not** move.

Run: `python -m demo.demo_harness_translator` · Tests: `tests/test_harness_translator.py` (21)
· Docs: [docs/harness/agents/TranslatorAgent.md](docs/harness/agents/TranslatorAgent.md).

## Build 4.4 — QualificationAgent harnessed (`qualification.read`) — the first *reads-and-explains* chair

The rules engine (`anabin_rules.json`, versioned) still classifies every certificate — the model has no vote on `hzb_category` / `pathway` / `aps_required`. What the AI adds: it reads the certificate text (grade/stream/year *as printed* → proposals, `DECLARED_VS_PRINTED` WARN) and writes a ≤120-word plain-English explanation that must **cite the rule row id** it was shown.

- **Kernel rule 7 — cite or be silent.** `Harness.read(..., citable=[ids])`: ids not on the allow-list are stripped into `uncited`, `needs_human` set; an explanation with no surviving citation is `unverified`.
- **Agent veto.** An explanation that names a category other than the engine's (e.g. "direct general access" for a SUBJECT_RESTRICTED result) is emptied → `rejected:names_other_category`. The student never sees it; the ledger keeps the status.
- **Input minimisation.** The model sees only the rows for the declared country + `rules_version` + engine result. No case id, no approvals.
- **Ledger.** `qualification.done` basis = `{engine, rule_id, rules_version, reader, confidence, needs_human, explanation_status, cited, prompt_version}`. Raw certificate text is not stored on the case. ROUTE approvals still bind `anabin_rules` — a rules bump still invalidates.
- Tests: `tests/test_harness_qualification.py` (19) · suite **199 passed** · demo `python3 -m demo.demo_harness_qualification` · doc `docs/harness/agents/QualificationAgent.md` · README `nansen/agents/README_QualificationAgent.md`.

## Build 4.5 — AdmissionRouteAgent harnessed (`route.explain`) — an *explains* chair

The route engine still decides verdict / route / procedure / first steps. The AI answers three questions in ≤120 plain words — why this route and not the obvious alternative, what first, what could change it — citing the engine's `rule_id`.

- **Rule 7** strips invented citations → `unverified`; citing only `programme:<id>` is not enough — the decision rule must be cited.
- **Naming vs recommending.** "Uni-assist, *not* the portal" passes; "you *should apply via* the portal *directly*" is `rejected:names_other_route` and emptied.
- **Gate untouched.** `route.proposal` carries the explanation + status; `route.confirmed` (signed under ROUTE) carries the engine's decision only. Drift on `qualification.hzb_category` / `anabin_rules` still invalidates.
- Tests `tests/test_harness_route.py` (18) · suite **217 passed** · demo `python3 -m demo.demo_harness_route` · doc `docs/harness/agents/AdmissionRouteAgent.md` · README `nansen/agents/README_AdmissionRouteAgent.md` · atlas `docs/AGENT_ATLAS.md`.

## Build 4.6 — ProgrammeDiscoveryAgent harnessed (`programme.match`) + catalogue from CSV / XLSX

**The programme catalogue is now a file staff maintain** — JSON, CSV or XLSX — through one validating loader (`nansen/core/catalogue.py`): header aliases (`Programme ID`, `Uni`, `Apply via`…), German-style cells (`15.07.2026`, `358,00`, `ja/nein`), `|`-lists, blank rows, named sheets. Bad rows are **reported, never fixed or silently dropped**; duplicates refused; version = `<file>@<sha256[:12]>` and it lands in the ledger. Admin API: `GET /catalogue`, `GET /catalogue/template.csv|xlsx`, `POST /catalogue/validate` (dry run), `POST /catalogue` (409 on any rejected row unless `allow_partial=true`), `DELETE /catalogue`.

The AI: re-orders the filter's shortlist for *this* student (language readiness, gaps), attaches per-programme `ai_notes`, explains its #1 citing programme ids. Rule 7 now covers `ranked` — a smuggled id is stripped and the order falls back to the floor's. The student's click selects; the AI's #1 has no special status.

- Tests `tests/test_harness_programmes.py` (18) + `tests/test_api.py` (+3) · suite **238 passed** · demo `python3 -m demo.demo_harness_programmes` · doc `docs/harness/agents/ProgrammeDiscoveryAgent.md` · README `nansen/agents/README_ProgrammeDiscoveryAgent.md` · templates `nansen/data/programmes_template.csv|xlsx`.

## Build 4.7 — VisaAgent + ConsularRoutingAgent harnessed (`visa.dossier`)

Two chairs, one leash. **Mission**: the consular table decides; the AI explains where/why citing `consular:<Residence>`; naming any other mission in the table (full name, short form or bare city) empties the text. **Dossier**: the checklist decides what is missing; the AI reads the uploaded visa documents (proposals), flags `DOSSIER_ITEM_MISMATCH` / `_EXPIRY_RISK` / `_AMOUNT_BELOW_FACT` (WARN) and `_NAME_MISMATCH` (BLOCK), and explains — **quoting money facts verbatim by id** (`money:BLOCKED_ACCOUNT_STUDY@2026.09.1` = €11,904 / €992). Any euro amount in the explanation that is not a fact ⇒ `rejected:states_amount_not_in_facts`.

- New `PostAdmissionService.visa_review()` — free dry run, books nothing. `visa_book/submit` gain `documents=`; the VISA gate is unchanged.
- **A signed submit can still be stopped**: an AI BLOCK at threshold blocks the submit, the service records `visa.submit_blocked` with `ai_blocking` in the basis, `visa.status` stays `APPOINTMENT_SCHEDULED`; a human fixes the file and asks again. Low-confidence BLOCKs become WARN (rule 3b) and do not stop anything.
- Tests `tests/test_harness_visa.py` (21) · suite **259 passed** · demo `python3 -m demo.demo_harness_visa` · doc `docs/harness/agents/VisaAgent.md` · READMEs `nansen/agents/README_VisaAgent.md`, `README_ConsularRoutingAgent.md`.

## Build 4.8 — TrackingAgent + CaseManagerAgent harnessed (`case.explain`)

The conversational layer over the state machine — **read-only**. `lifecycle.explain_slice(state, facts)` gives the deterministic answer (state id, next transition, who acts, which facts are missing, deadlines, `lifecycle:<hash>`); the AI narrates it and must cite those ids. Four vetoes empty an answer that oversteps: names another state, claims an outcome the state does not hold ("your visa was granted"), states a date it was not given, or estimates a duration ("4-6 weeks").

- `ApplicationService.tracking(case_id, question=, today=)` — one `case.explained` ledger line with provenance; `record=False` for free polls. `PlatformService.explain_transition(case_id, event, payload)` — a **dry run** through `step()` (moved / held / paused / observed), narrated, nothing applied.
- API v0.8.0: `POST /case/{id}/explain`, `POST /case/{id}/what-if` (case-scoped auth). Spine transitions never call the model (`explain=True` is opt-in).
- Tests `tests/test_harness_case.py` (31) + 1 API · suite **291 passed** · demo `python3 -m demo.demo_harness_case` · doc `docs/harness/agents/CaseExplain.md` · READMEs `nansen/agents/README_TrackingAgent.md`, `README_CaseManagerAgent.md`.

## My assist connector — mock foundation only

A standalone **synthetic, local-only test portal**, typed execution seam and
Playwright mock worker now live in `nansen/integrations/`. They operate Chromium
against loopback mock pages only; they do not connect to uni-assist or change
case state. The old uni-assist submission flow
is still simulated and must not be treated as live. For scenarios, local startup,
security restrictions, browser dependencies, and remaining milestones, see
[`docs/integrations/MY_ASSIST_MOCK.md`](docs/integrations/MY_ASSIST_MOCK.md).
Written portal clarification is required before real automation, including
attended automation. Do not put real credentials or documents in the mock.

## Build 6.3 — your landing page at `/`, and the real app behind it (`/app/*`)

The provided v3 landing design (`nansen/ui/landing_v3.html`) is now **the** landing page at `/`
(old API overview moved to `/dashboard`; the 6.2 data-linked mock stays at `/landing` as an artifact).
"The rest of the app" is real: the app shell was rebuilt in the landing's own design language
(ivory wall, Manrope, raspberry event, micro caps) and moved to the exact routes the landing links
to — `/app/home` (stop card + journey spine), `/app/vault`, `/app/outreach`, `/app/settings/privacy`,
plus journey/approvals/deadlines/ledger/ops. A tiny bridge in the served landing turns the bundle's
hash-router navigation to `/app/*` into full page loads of the working shell. New API (v0.17.0):
`GET /case/{id}/privacy/export` (DSAR, owner only) and `POST /case/{id}/privacy/erase` (right to
erasure, owner only, redaction mutation on the spine, `privacy.erased` on the ledger). The Privacy
page shows the real consent record (six purposes, retention date) and both GDPR levers.

**Verified:** 399 tests; browser pass landing → CTA → create case → consent → vault → privacy with
zero console errors; export/erase owner-only enforced (delegates 403).

## Build 6.2 — landing mockup (`/landing`), built from `docs/landing/BRIEF_v2.md`

One self-contained page (hero + ten rooms, Manrope embedded, vanilla scrub-pins, reduced-motion
final states) served at `/landing`. The evidence card and the €320→€358 interrupt render **from
`nansen/data/money_facts.json` at build time** (`landing/build.py`), so the page cannot disagree
with the product. Honest by the brief's own rules: four control states with the F-7 gap labelled,
corridors `LIVE`/`MAPPING` only, typographic passport reconstruction instead of a photo, no banned
words or objects. Verified: zero horizontal overflow at eight widths, pins/interrupt/reduced-motion
asserted in Playwright. **Mockup only** — the production step (Astro, `/start`, analytics, OG
assets, Lighthouse/Instagram passes) stays deferred in FOLLOW_UP F-24. How-to: `landing/README.md`.

## Build 6.1 — the student UI (`/app`) + the world answering (`POST /case/{id}/world`)

**What it is.** One static page (`nansen/ui/index.html` + `app.css` + `app.js`, no framework, no build step) served by
the API. The screen is the **stop card**: press ▶ Drive, the car stops where you are needed, the card becomes the
smallest possible form (INPUT / UPLOAD / APPROVAL / EXTERNAL / BLOCKED / DONE), you answer, it drives on. Other views
are reads of the record: Journey (13 stages, 34 states, main next transition, facts on record, "ask about your case"),
Documents (checklist, QC, preflight, VPD, per-file AI reading confirm/correct, HOLD replace), Approvals (signable
cards + history with bound facts/policy/hash), Deadlines, Outreach (board, contacts, draft → "I sent it", reply →
confirm class), Ledger, and an admin-only Ops cockpit (health, harness table, consistency scan).

**New API (v0.16.0, all additive).** `GET /app`, `/app/{asset}`; `GET /me` (role from the key); `GET /case/{id}/ui`
(case + journey view + autopilot preview in one pure read); `POST /case/{id}/world {event, payload}` — the student
records what uni-assist / the university / the mission / the Ausländerbehörde decided; it runs the same service
method a portal webhook would and adds a `world.reported` ledger row naming the reporter; a refusal is recorded, not
skipped, and the next drive shows a BLOCKED card (new planner rules: admission REJECT, uni-assist REJECTED_FORMAL,
visa REFUSED are blocks, never "waiting"); `POST /case/{id}/documents`, `…/documents/{doc}/confirm`,
`…/documents/{doc}/replace` (R-AI-ADVISORY enforced by the spine: delegates get `409`). The stop card's approval
dict now carries `bound_paths`, `status`, `requested_by`; `autopilot/preview` returns the pending APPROVAL card when
the gate is already on the table.

**Rules the UI merely respects.** Never guess a fact (every form field ↔ one planner `inputs` key); only the owner
signs (button hidden for others, API refuses, spine refuses again); AI output is a proposal until the owner confirms;
every spine refusal is shown verbatim with its rule id.

**6.1.1 fixes found by driving the real page.** (a) the signed-out welcome rendered in the nav's 190 px grid track when the nav was hidden (`#shell.nonav`); (b) spine drift-check treated a fact bound as `null` at mint and absent at sign as drift — approvals could become un-signable (`_drift` now normalises absence); (c) the planner can no longer mint a SUBMISSION gate before the submission preflight has run and passed (guards in `VPD_REQUESTED` / `APPLICATION_READY`), so a late deadline surfaces as a BLOCKED card *before* any submission signature; (d) that BLOCKED card offers a one-click rehearsal clock. New regression test: `test_approval_absent_path_at_mint_is_not_drift`. Suite **396 passed**.

**Proof.** `tests/test_ui.py` (10 tests: assets, roles, pure bundle, world provenance + refusals, R-AI-ADVISORY via
the routes, the whole 21-card click-through with 9 signatures + 6 world reports to ACTIVE_STUDENT, delegate cannot
sign). Suite **395 passed**. Browser smoke (Playwright/Chromium) over the full path, delegate and admin views, 390 px
viewport: zero console errors. Spec for the extending agent: [`docs/ui/UX.md`](docs/ui/UX.md).

## Build 6.0 — Autopilot: one button (`POST /case/{id}/autopilot`)

- The case drives itself along the lifecycle — services run, agents ask each other through the switchboard, events land on the spine — until a **human** or the **outside world** must act; there it stops and hands over a **stop card**: `INPUT` (a fact only the student knows), `UPLOAD` (documents), `APPROVAL` (one of the five gates — the card carries the spine-minted PENDING approval), `EXTERNAL` (uni-assist / university / mission / Ausländerbehörde have to answer), `BLOCKED` (a floor said no, a human must look), `DONE`.
- `nansen/core/autopilot.py`: `plan(case, inputs, today)` is a **pure** planner (no IO, no model) — same case + same inputs ⇒ same next step; `Autopilot.drive()` repeats plan → do until a stop, a budget (40) or a no-progress guard. Every step is an ordinary service call (same events, same approvals, same R-* rules); the drive itself is one `autopilot.drove` ledger row with the journey, the card and the policy versions — and an **empty patch**.
- Gates are two-phase: a gate on autopilot mints the approval PENDING and stops; the owner signs via `POST /approve` (delegates 403); the next drive executes on that signature (`ServiceBase._gated` now honours an APPROVED approval for the same op + facts hash + summary — the spine still checks drift). Owner key + `sign=true` signs the gates met on the drive in-process.
- The car never invents a fact (`_NEVER_GUESS`), never selects a programme, never clears a floor BLOCK, never calls a model. `documents.preflight.for_university` is now recorded by the service (additive).
- `tests/test_autopilot.py` (8) · suite **385 passed** · demo `PYTHONPATH=. python3 demo/demo_autopilot.py` (empty case → ACTIVE_STUDENT in 21 button presses, 9 approvals all EXECUTED, invariants clean) · doc `docs/harness/AUTOPILOT.md` · API v0.15.0 (+2 endpoints: `/case/{id}/autopilot`, `/autopilot/preview`) · F-22 (limits).

## Build 5.1 — agents call agents through a switchboard (`ctx.ask`) — 30 agents

- Any agent can now ask a colleague for a sub-answer with `ctx.ask(callee, payload)`. The call goes through the **dispatcher** (`nansen/core/dispatch.py`), never through a direct reference: the only directory is the versioned graph `nansen/data/agent_graph.json` (61 allow-listed edges over 30 agents, hand-derived from the atlas "Talks to" arrows; 10th key in `policy_versions()`).
- The leash: PaymentAgent and PrivacyGDPRAgent are **never** callable; missing edge / unknown callee / depth > 3 / cycle / > 8 sub-calls per root / no dispatcher ⇒ a `NEEDS_INPUT` result with `data.refused` (never an exception) and the caller falls back to its pre-5.1 behaviour. Sub-calls run storeless and silent (`_SilentBus`, `narrate=False`); only the ROOT agent's result reaches the ledger, which carries the whole call tree in `basis.calls`.
- Four lines wired: DeadlineManager asks Qualification + AdmissionRoute instead of assuming `UNI_ASSIST`; Visa asks ConsularRouting (mission) + Finance (money verdict, INSUFFICIENT stops the booking); Enrolment asks Insurance before saying "M10 missing" (travel policy ⇒ BLOCK); Outreach asks Qualification + Language to fill its drafts. `cascade()` hands the programme + certificate when the case has no confirmed route.
- `tests/test_dispatch.py` (8) · suite **377 passed** · demo `PYTHONPATH=. python3 demo/demo_dispatch.py` · doc `docs/harness/DISPATCH.md` · `policy_versions()` 10 keys · API v0.14.0 · F-21 (limits).

## Build 5.0 — OutreachAgent: the student's CRM (`outreach.assist`) — 30 agents

The workflow Patient Null does by hand — research universities, find the people in charge, write to a list of them, keep contacts and replies in a CRM-like sheet, follow up without nagging — is now the 30th chair. **Robot:** contact book + thread log on the case (`outreach.*`), a follow-up clock from `outreach_rules.json` (due after 7 days, parked after 3 unanswered touches, one open thread per programme), default question sets per contact kind filled from case facts only. **AI** (three bounded modes): *research* proposes people from a page's text — an address must appear verbatim on the page; *draft* writes ONE e-mail with ONE question, in the contact's language, ≤180 words (≤90 for follow-ups), vetoed if it claims an outcome, invents a number or date, switches language, drops the question or exceeds the cap; *classify* reads a pasted reply into class / summary / referral / deadline / documents — referral addresses not in the reply are dropped, unknown classes become `UNCLEAR` + needs-human. **Human:** sends from their own mail client (no SMTP path exists — tested), confirms contacts, classes and referrals; R-AI-ADVISORY makes `outreach.contacts` / `outreach.threads` owner-only, every entry `confirmed_by` the owner, reply text stored as a hash only.

- 9 API endpoints under `/case/{id}/outreach*` (board, questions, contacts, research incl. read-only page fetcher, confirm, draft, sent, reply, confirm-reply) · `tests/test_outreach.py` (8) · suite **369 passed** · demo `demo/demo_outreach.py` · doc `docs/harness/agents/OutreachAgent.md` · `README_OutreachAgent.md` · `policy_versions()` 9 keys · `PROMPT_VERSION` 2026.09.13 · API v0.13.0.
- **Solo-dev beta plan:** `docs/beta/BETA_PLAN.md` — 12 weeks, one person, you as Patient Null; SQLite → real model → HTMX UI → one friend → 20 users; under €30/month.

## 4.12.1 — case-record gaps closed (F-17 / F-18)

Three facts that only ever lived in caller payloads now live on the case, so the chairs that need them stop guessing: **`visa.expiry`** lands with the grant (`visa_poll(expiry=)`) and `permit_review` measures the appointment against it; **`semester_start`** is a programme-catalogue column (JSON / CSV / XLSX — staff data, never code) that `travel_plan`, the insurance cover-gap floor and the Anmeldung facts read from `programmes.selected`; **`travel.arrival_date`** is set by `travel_plan(arrival_date=)` / `arrival(arrival_date=)`, flagged on the receipt when it is after semester start, and feeds insurance + Anmeldung. `tests/test_case_facts.py` (4) · suite **361 passed** · API v0.12.1.

## Build 4.12 — the twelve "counts & pays" chairs harnessed (`status.narrate`) — 29 / 29

Payment, Finance, DeadlineManager, UniAssist, UniversityPortal, VPDPreparation, Travel, Enrolment, CourseRegistration, Orientation, StudentServices and PrivacyGDPR were the chairs the atlas said must never let a model decide. They still don't — `handle()` is the same decision code, the legacy pins did not move — but each now has a **narrator** that runs *after* the decision, on a copy of the receipt, and tells the student what it means (`nansen/agents/narrate.py`, mixin `Narrates`). It is the strictest leash in the building: every number in the sentence must be on the receipt (money, counts, references — identifiers are matched whole), no directive (pay / transfer / refund / retry / submit / withdraw / cancel / sign / register / book / move / extend / delete / revoke), no asserted or promised outcome the receipt does not show ("as good as granted" is a veto; `admitted` only on a decision receipt, `enrolled` only on the matriculation record, `erased` never), no other lifecycle state, no foreign date, no estimated duration, cite the receipt id or be flagged. An agent *error* gets no voice; a floor *verdict* such as `INSUFFICIENT` funding does — that is when the plain words matter most.

- Spine: `_run` hands every agent `state` + `narrate`; `_apply` copies the voice's provenance (never its text) into `basis.narration` on the existing events; text lives in the transient output and in `payments.voice` / `finance.voice` / `travel.voice`; R-AI-ADVISORY gains a clause — a voice can never be confirmed or copied onto a fact. Kill switch `NANSEN_NARRATE=0` / `service.narrate = False` / payload `narrate=False`.
- Tests `tests/test_harness_narrate.py` (12) · suite **357 passed** · demo `PYTHONPATH=. python3 demo/demo_harness_narrate.py` · doc `docs/harness/agents/StatusNarrate.md` · 12 READMEs `nansen/agents/README_<Agent>.md` · `PROMPT_VERSION` 2026.09.12 · API v0.12.0.
- **The harness rollout is complete: 29 of 29 chairs.** Next: F-17/F-18 case-record gaps (`visa.expiry`, `semester_start`, `arrival_date`) and F-19 voice calibration on real model output.

## Build 4.11 — InsuranceAgent + LanguageAgent harnessed (`form.read` · `language.explain`)

The two chairs the atlas had parked as "deterministic; maybe later" now ride the 4.10 leash. **Insurance:** `form_rules.json` v2026.09.1 gains `insurance.*` rows (accepted types § 5 / § 8 SGB V, student-rate age limit, exemption, SKV/M10 notification § 199a SGB V, cover-from); the floor measures the student's declared policy — travel cover or private cover without exemption is a **BLOCK**, and `record_insurance` (the M10 act) refuses until a named human overrides; the AI reads the insurer's letter into an `insurance.reading` receipt, the student confirms field by field, R-AI-ADVISORY guards it. The M10 receipt is never produced by a model. **Language:** new `language_rules.json` (CEFR ladder, per-language thresholds and accepted certificates, planning rows) drives the status decision that used to be code constants; the AI only explains — an explanation that names a certificate not on the accepted list ("an IELTS would help" for a German-taught programme), names another status, claims the requirement is met, or estimates freely is withheld.

- Tests `tests/test_harness_forms2.py` (10) · suite **345 passed** · demo `PYTHONPATH=. python3 demo/demo_harness_forms2.py` · doc `docs/harness/agents/InsuranceLanguage.md` · READMEs `nansen/agents/README_InsuranceAgent.md`, `README_LanguageAgent.md` · `policy_versions()` now 8 keys.
- 17 harnessed chairs at the time. The remaining twelve (Payment, DeadlineManager, UniAssist, UniversityPortal, PrivacyGDPR, Finance, Enrolment, VPDPreparation, Travel, CourseRegistration, Orientation, StudentServices) got a narrates-only voice in 4.12.

## Build 4.10 — HousingAgent + AnmeldungAgent + ResidencePermitAgent harnessed (`form.read`)

The clerk reads the form aloud; the rulebook says the limits; the student signs. `nansen/data/form_rules.json` (versioned, in `policy_versions()`) holds every number these chairs may quote — deposit cap 3 × cold rent (§ 551 BGB), tenant notice 3 months (§ 573c BGB), Wohnungsgeberbestätigung (§ 19 BMG), Anmeldung within 14 days (§ 17 BMG), § 16b AufenthG, 140/280 work days, plus illustrative fee/renewal-lead rows. The **floor** measures the student's declared lease / permit facts against those rows (each finding names its `rule:<key>@2026.09.0`); the **AI** reads the Mietvertrag, Meldebescheinigung or permit letter into a bounded `fields` receipt with scam-signal / different-person / condition findings; the **student** confirms field by field (`confirm_form_reading`), and only then do values land on `housing.lease`, `residence.anmeldung`, `residence.permit`. R-AI-ADVISORY in the spine now guards those three readings too (owner-only confirmation, no unconfirmed value on the record, write-once with `supersedes` history). `housing_secure` refuses while a review has blocking issues unless a named human overrides — and the name goes in the ledger. `anmeldung_prefill` is model-free: case facts + rules, nothing else.

- Vetoes: an explanation that tells the student to sign / pay / register / submit, quotes a € amount or date not in the inputs, or estimates a duration that is not a rule value is withheld (status kept). Model unavailable ⇒ floor only.
- Tests `tests/test_harness_forms.py` (19) · suite **335 passed** · demo `PYTHONPATH=. python3 demo/demo_harness_forms.py` · doc `docs/harness/agents/FormRead.md` · READMEs `nansen/agents/README_HousingAgent.md`, `README_AnmeldungAgent.md`, `README_ResidencePermitAgent.md`.
- This closes the planned reads / explains / watches rollout (4.1–4.10, 15 harnessed chairs). Payment, DeadlineManager, UniAssist, UniversityPortal and PrivacyGDPR stay deliberately model-free.

## Build 4.9 — MonitoringAgent + EscalationAgent harnessed (`case.anomaly`)

The clocks ring the bell; the AI points; a human picks up the phone. `nansen/data/sla_profile.json` (versioned, in `policy_versions()`) holds a median per lifecycle state: `CASE_SLOW` past it (P3), `CASE_STUCK` past 3× it (P2), plus clocks for stale approvals and prepared-but-unexecuted payments; every alert cites its clock id. The harnessed watcher reads the same snapshots (state, trail, deadlines — no documents, no names) for `PATTERN_LOOP` / `_REGRESSION` / `_SILENT`: these are **proposals** recorded on the case, never alerts, never auto-tickets; a human confirms them with `escalate_anomaly()`. The EscalationAgent's ticket is built by the floor; the AI drafts the advisor-facing body and may only *propose* a priority.

- Vetoes: a digest/draft that silences an alert, instructs a money/submission action, addresses the student, or names an unseen case is emptied. **Money and submission scopes are human-only** — no AI-origin anomaly can open them.
- Tests `tests/test_harness_anomaly.py` (25) · suite **316 passed** · demo `python3 -m demo.demo_harness_anomaly` · doc `docs/harness/agents/CaseAnomaly.md` · READMEs `nansen/agents/README_MonitoringAgent.md`, `README_EscalationAgent.md`.

### Build 3: PostgreSQL durable mock coordinator

The synthetic execution harness has a PostgreSQL-backed coordinator with durable
mock actions, event history, leases, account locks, fencing, approval fixtures and
reconciliation. It is **not** connected to uni-assist or to CaseStore. See
[`docs/harness/DURABLE_EXECUTION.md`](docs/harness/DURABLE_EXECUTION.md) and
[`docs/harness/BUILD_3_LIMITATIONS.md`](docs/harness/BUILD_3_LIMITATIONS.md)
for setup, release-gate commands, and critical limitations.

### Build 3.1: strict mock containment gate (in progress)

**Latest 3.1.2 status:** restricted mock create/claim/revoke prototypes exist, but the trusted launcher, termination verifier, reconciler, complete demo and regression suite remain blocked. See [`docs/harness/BUILD_3_1_2_REPORT.md`](docs/harness/BUILD_3_1_2_REPORT.md).

The default mock coordinator requires containment evidence before releasing an
execution lock. A cgroup/PID-namespace test path and its important limitations
are documented in [`docs/harness/WORKER_CONTAINMENT_3_1.md`](docs/harness/WORKER_CONTAINMENT_3_1.md).
The unsafe legacy coordinator option was removed; the old in-process bridge is
disabled. The old strict demo and coordinator are currently blocked pending conversion to
restricted database procedures; they are not functioning end-to-end. The full
regression suite has failures and G1–G5 are not closed. See the containment report for exact gaps. No live provider is enabled.
