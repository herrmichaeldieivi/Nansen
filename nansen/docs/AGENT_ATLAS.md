# Nansen Agent Atlas — the 30 atomic agents, mapped

> Generated from the code on 2026-09-13 (`REGISTRY = 30`, `nansen/core/lifecycle.py` transitions, `nansen/services/*` call sites, `nansen/data/agent_graph.json` v2026.09.0, `ctx.ask(` call sites). **If this file and the code disagree, the code wins** — re-run the recon in [[#11 Re-generating this atlas|§11]].

## How to read each brief

- **Does** — the one job, in plain words.
- **When** — which case state triggers it (`next_agents(state)` in the lifecycle) and which service actually calls it.
- **Talks to** — upstream (who hands it its inputs), downstream (who consumes its outputs / which event it emits), outside (external systems, real or planned).
- **Asks** — *new in 5.1.* Which colleagues it may ring through the switchboard: 📞 a line that is live in code today · ☎ a line the directory permits but nobody uses yet · ⛔ a line that is listed for documentation and always refused · — asks nobody.
- **AI** — what the harness does to it: ✅ shipped (build number + task id). Nothing is 🔜 any more — 30 / 30 chairs are harnessed. 🚫 marks what the chair's AI may *never* do.

> **Vocabulary note — updated for 5.1.** Until 5.1, agents never spoke to each other at all: a *service* runs an agent, the agent returns a typed result with `next_events`, the **spine** (`CaseStore`) validates the mutation and moves the case state, and the lifecycle table says who is due next. The case was the only telephone line.
>
> Since **Build 5.1** an agent may **ask** a colleague for a sub-answer — `ctx.ask(callee, payload)` — but only through the **switchboard** (`nansen/core/dispatch.py`). The switchboard owns the only directory (`agent_graph.json`, versioned), connects only listed lines, never connects anyone to Payment or Privacy, hangs up on loops and after three hops or eight calls, and logs every attempt on the root agent's receipt (`basis.calls`). The colleague on the other end **answers but signs nothing**: it runs storeless, publishes no event, writes no fact. So the two verbs are distinct: *talks to* = reads/writes **through the case**; *asks* = a phone call whose answer only lives inside the caller's own result. The standing rule stands: **no agent holds a reference to another agent** — the switchboard does. Details in [[#10 The switchboard — who may ask whom|§10]].

---

## 0. The map in one screen

```mermaid
flowchart LR
    subgraph P1["PHASE 1 — ELIGIBILITY"]
        Qual[Qualification] --> Route[AdmissionRoute]
        Route --> Prog[ProgrammeDiscovery]
        Prog --> Lang[Language]
        Qual -.-> Prog
    end
    subgraph P2["PHASE 2 — DOCUMENTS"]
        Vault[DocumentVault] --> QC[DocumentQC]
        QC --> Trans[Translator]
        Trans -->|second pass| QC
    end
    subgraph P3["PHASE 3 — APPLICATION"]
        VPD[VPDPreparation] --> Pay1[Payment]
        UA[UniAssist] --> Pay1
        UP[UniversityPortal] --> Pay1
        Pay1 --> Track[Tracking]
        DM[DeadlineManager] --> Track
    end
    subgraph P4["PHASE 4 — POST-ADMISSION"]
        Fin[Finance] --> Consular[ConsularRouting]
        Consular --> Visa[Visa]
        Visa --> Housing
        Housing --> Travel
    end
    subgraph P5["PHASE 5 — ARRIVAL & STUDY"]
        Anmeldung --> Insurance
        Insurance --> Permit[ResidencePermit]
        Enrol[Enrolment] --> CourseReg[CourseRegistration]
        CourseReg --> Orient[Orientation]
        Orient --> StudSvc[StudentServices]
    end
    subgraph ANY["ANY PHASE — the student's desk"]
        Out[Outreach]
    end
    subgraph PLAT["PLATFORM (always on)"]
        CaseMgr[CaseManager]
        Monitor[Monitoring] --> Escalation
        Privacy[PrivacyGDPR]
        SB(("switchboard"))
    end
    P1 --> P2 --> P3 --> P4 --> P5
```

**Five human-approval gates** sit on this river (the student signs; the spine binds facts + policy versions and invalidates on drift):

| Gate       | Event                |
| ---------- | -------------------- |
| ROUTE      | `route.confirm`      |
| SUBMISSION | `submission.execute` |
| PAYMENT    | `payment.execute`    |
| VISA       | `visa.execute`       |
| ENROLMENT  | `enrolment.execute`  |

**One switchboard** (5.1) sits beside the river: 61 listed lines over 30 agents (57 connectable — the 4 lines into Payment are documentation only), 7 in use today, `max_depth 3`, `max_calls_per_root 8`, no cycles, never Payment / Privacy.

---

## 1. Phase 1 — Eligibility

*(service:* `EligibilityService`*)*

### 1.1 [[QualificationAgent]] · eligibility · AI ✅ 4.4 `qualification.read`

**Does:** Classifies the foreign school-leaving certificate into an HZB category (`DIRECT_GENERAL` / `SUBJECT_RESTRICTED` / `STUDIENKOLLEG` / `UNKNOWN`), names the pathway, sets the APS flag — from the versioned `anabin_rules.json` table. Unknown certificates block for a counsellor.

**When:** `PROFILE_CREATED` → first agent on every case. `EligibilityService.assess()`. Emits `qualification.done` → `QUALIFICATION_ASSESSED`.

**Talks to:**

- ⬆ student profile (country, title, GPA, optional certificate text)
- ⬇ [[AdmissionRouteAgent]] (reads `hzb_category`, `aps_required`), [[ProgrammeDiscoveryAgent]] (filters by category), [[DocumentVaultAgent]] (APS flag adds a required doc)
- 🌐 DAAD admission DB / anabin (planned live; today a versioned local extract)

**Asks:** — (a leaf: it asks nobody). **Answers** 📞 [[DeadlineManagerAgent]], 📞 [[OutreachAgent]], ☎ AdmissionRoute / ProgrammeDiscovery / DocumentVault — the most-rung chair in the building, because "which category is this certificate?" is the question everyone else needs first.

**Gate it feeds:** ROUTE approval binds `qualification.hzb_category` + `anabin_rules` version — if either moves after signing, the approval dies.

---

### 1.2 [[AdmissionRouteAgent]] · routing · AI ✅ 4.5 `route.explain`

**Does:** Decides how to apply — `DIRECT` (university portal), `UNI_ASSIST`, `HOCHSCHULSTART` (NC subjects), `STUDIENKOLLEG` — via the explainable route_engine (`rule_id`, `source`, `confidence`), and lists the first concrete steps (VPD needed? APS? certified-copy rules?).

**When:** `QUALIFICATION_ASSESSED` (or after programme selection). `EligibilityService.classify()` → proposal only (`route.proposed`); `confirm_route()` opens the ROUTE gate; on signature emits `route.decided` → `ADMISSION_ROUTE_DETERMINED`.

**Talks to:**

- ⬆ [[QualificationAgent]] (`hzb_category`, `aps_required`), [[ProgrammeDiscoveryAgent]] (`programmes.selected`: `uni_assist`, `vpd_required`, `nc`), student profile
- ⬇ [[DocumentVaultAgent]] (route → checklist), [[VPDPreparationAgent]] / [[UniAssistAgent]] / [[UniversityPortalAgent]] (which of the three runs), [[DeadlineManagerAgent]] (route → cascade profile)
- 🌐 DAAD rules, Hochschulstart info, university guidelines (all as data files)

**Asks:** ☎ QualificationAgent, ProgrammeDiscoveryAgent. **Answers** 📞 DeadlineManager, ☎ DocumentVault / VPDPreparation / Outreach. *A route computed on the phone is advice for the caller; the ROUTE gate is still the only way a route gets written.*

---

### 1.3 [[ProgrammeDiscoveryAgent]] · discovery · AI ✅ 4.6 `programme.match`

**Does:** Filters the catalogue (`programmes.json`, or an uploaded CSV/XLSX) by field, degree, language, HZB category; returns a shortlist. The student's click selects — never the agent.

**When:** `ADMISSION_ROUTE_DETERMINED` (or right after qualification). `EligibilityService.discover()` then `select()`. Emits `programmes.discovered` → `PROGRAMMES_SELECTED` (+ `programmes.selected`).

**Talks to:**

- ⬆ [[QualificationAgent]] (category), student preferences
- ⬇ [[LanguageAgent]] (programme language requirement), [[AdmissionRouteAgent]] (programme flags), [[DocumentVaultAgent]] (programme-specific docs), [[DeadlineManagerAgent]] (programme deadline), [[OutreachAgent]] (the programme row is the outreach subject)
- 🌐 university catalogues, DAAD course search (planned)

**Asks:** ☎ QualificationAgent, LanguageAgent. **Answers** ☎ AdmissionRoute / Language / DocumentVault / DeadlineManager / Housing / CourseRegistration / Outreach.

---

### 1.4 [[LanguageAgent]] · language · AI ✅ 4.11 `language.explain`

**Does:** Compares the programme's language requirement (e.g. TestDaF 4×4, IELTS 6.5) with the student's recorded certificates from `language_rules.json`; outputs `language_status` (`MET` / `GAP` / `PENDING`) and a prep plan. The AI explains "what your B2 means for this programme", naming only accepted certificates, citing rule ids.

**When:** after `PROGRAMMES_SELECTED`; `EligibilityService.record_language_profile()` + `check_language()`. Emits `language.recorded` / `language.assessed` (no state change; a fact the SUBMISSION preflight checks).

**Talks to:**

- ⬆ [[ProgrammeDiscoveryAgent]] (requirement), student (levels/tests)
- ⬇ [[DocumentVaultAgent]] (language certificate becomes a required doc), CaseManager preflight (`application.ready` needs language `MET` or waived), [[OutreachAgent]] (`language_status` in the profile)
- 🌐 test-booking APIs (planned)

**Asks:** ☎ ProgrammeDiscoveryAgent. **Answers** 📞 [[OutreachAgent]] (fills `language_status` from `profile.language_level`), ☎ ProgrammeDiscovery.

---

## 2. Phase 2 — Documents

*(service:* `DocumentService`*)*

### 2.1 [[DocumentVaultAgent]] · documents · AI ✅ 4.1 `document.read`

**Does:** Intake. Builds the checklist from route + programme + country extras, stores each upload with checksum, type, bounded content preview, translation/certification flags; reports collected vs partial; puts a document on `HOLD` when the AI reading disagrees with the declared label.

**When:** `PROGRAMMES_SELECTED` / `ADMISSION_ROUTE_DETERMINED` / `DOCUMENTS_REQUIRED` / `REMEDIATION`. `DocumentService.ingest()`; the owner settles readings with `confirm_reading()` / `resolve_hold()`. Emits `documents.partial` (stays) or `documents.collected` → `DOCUMENTS_COLLECTED`.

**Talks to:**

- ⬆ [[AdmissionRouteAgent]] (route), [[ProgrammeDiscoveryAgent]] (programme), [[QualificationAgent]] (APS), country requirements data, the student's files
- ⬇ [[DocumentQCAgent]] (items), [[TranslatorAgent]] (`needs_translation` items), [[VPDPreparationAgent]] / [[UniAssistAgent]] / [[UniversityPortalAgent]] (the bundle), CaseManager preflight
- 🌐 encrypted object store, eID verification (planned)

**Asks:** ☎ AdmissionRouteAgent, QualificationAgent, ProgrammeDiscoveryAgent. **Answers** ☎ VPDPreparation / UniAssist / UniversityPortal / Visa.

---

### 2.2 [[DocumentQCAgent]] · documents · AI ✅ 4.2 `document.qc`

**Does:** The quality gate. Floor: same-script name mismatch `BLOCK`, cross-script name `WARN`, missing page `BLOCK`. AI: name variants, grade/date inconsistency across documents, tampering signals. Pass → validated; fail → `failure_code` by what blocked.

**When:** `DOCUMENTS_COLLECTED` (first pass) and `TRANSLATIONS_READY` (second pass, pairs included); also lifts `REMEDIATION` → `UNDER_REVIEW`. `DocumentService.validate()`. Emits `documents.validated` or `documents.qc_failed` → `REMEDIATION`.

**Talks to:**

- ⬆ [[DocumentVaultAgent]] (items + readings), [[TranslatorAgent]] (verified pairs), student profile (declared name)
- ⬇ [[TranslatorAgent]] (validated originals to dispatch), CaseManager (`application.ready` preflight), [[EscalationAgent]] (on `REMEDIATION`), student (issues list)
- 🌐 OCR/text comparison (the reader)

**Asks:** ☎ TranslatorAgent. **Answers** ☎ Translator. *(The pair QC ⇄ Translator is listed both ways; the switchboard's cycle check stops a ping-pong at runtime.)*

> Fixed the 4.1 cross-script false positive — see [[F-8]].

---

### 2.3 [[TranslatorAgent]] · documents · AI ✅ 4.3 `translation.check`

**Does:** Two modes. `DISPATCH`: sends `needs_translation` documents to a certified translator (deterministic, no model). `VERIFY`: checks each original↔translation pair — floor digit-run signature, language, attestation; AI reads for omissions / name swaps. A rejected pair is **Failure C**, recorded on the ledger; the case does not advance.

**When:** `DOCUMENTS_VALIDATED` (or straight from `COLLECTED`). `DocumentService.translate()`. Emits `translation.done` → `TRANSLATIONS_READY`, or `translation.rejected` (ledger-only).

**Talks to:**

- ⬆ [[DocumentVaultAgent]] (originals with bounded content), [[DocumentQCAgent]] (validated set)
- ⬇ [[DocumentQCAgent]] (second pass), [[DocumentVaultAgent]] (translation attached to item), [[PaymentAgent]] (translation fee, if charged through the platform)
- 🌐 translator network API

**Asks:** ☎ DocumentQCAgent. **Answers** ☎ DocumentQC.

---

### 2.4 [[VPDPreparationAgent]] · application · AI ✅ 4.12 `status.narrate` (narrates the decided receipt; never decides)

**Does:** For uni-assist programmes that need a Vorprüfungsdokumentation: assembles the VPD request, tracks status and the one-year expiry; skips when the programme does not need it.

**When:** `APPLICATION_READY` (when `programmes.selected.vpd_required`). `DocumentService.vpd_request()` / `vpd_issued()`. Emits `vpd.submitted` → `VPD_REQUESTED` (then uni-assist's `vpd.received` / `vpd.issued` → `VPD_RECEIVED`) or `vpd.skipped`.

**Talks to:**

- ⬆ [[DocumentVaultAgent]] (bundle), [[AdmissionRouteAgent]] (route), [[ProgrammeDiscoveryAgent]] (flag)
- ⬇ [[UniAssistAgent]] / [[UniversityPortalAgent]] (VPD id), [[PaymentAgent]] (VPD fee), [[TrackingAgent]], [[DeadlineManagerAgent]] (4–6 week lead time)
- 🌐 uni-assist portal

**Asks:** ☎ AdmissionRouteAgent, DocumentVaultAgent. **Answers** ☎ UniAssist / UniversityPortal.

---

## 3. Phase 3 — Application

*(service:* `ApplicationService`*)*

### 3.1 [[UniAssistAgent]] · application · AI ✅ 4.12 `status.narrate` (submission trigger — the AI narrates the receipt, never clicks)

**Does:** MyAssist lifecycle — create/submit the application, pay the fee, poll status, surface "missing document" requests back into the case.

**When:** `APPLICATION_READY` / `VPD_RECEIVED` when `route = UNI_ASSIST`. Behind the SUBMISSION gate (`submission.execute`). `ApplicationService.submit_uniassist()` / `record_ua_decision()`. Emits `uniassist.submitted` → `APPLICATION_SUBMITTED`; later `uniassist.decided` → `FORWARDED` or `VPD_RECEIVED`.

**Talks to:**

- ⬆ [[DocumentVaultAgent]] (bundle), [[VPDPreparationAgent]] (VPD id), [[AdmissionRouteAgent]] (route), [[PaymentAgent]] (`fee_paid`)
- ⬇ [[PaymentAgent]], [[TrackingAgent]], [[DocumentVaultAgent]] (re-request), [[DeadlineManagerAgent]]
- 🌐 MyAssist portal (web automation), email

**Asks:** ☎ VPDPreparationAgent, DocumentVaultAgent · ⛔ PaymentAgent (listed, always refused — the fee is a fact the service prepares behind the PAYMENT gate). **Answers** ☎ Enrolment.

---

### 3.2 [[UniversityPortalAgent]] · application · AI ✅ 4.12 `status.narrate` (submission trigger — may say *admitted* only on a decision receipt)

**Does:** Direct-route submission on the university's own portal (per-university steps), VPD hand-off, portal status updates → admission decision.

**When:** `APPLICATION_READY` / `VPD_RECEIVED` when `route = DIRECT` (or `HOCHSCHULSTART` hand-off). Behind the SUBMISSION gate. `ApplicationService.submit_portal()` / `record_portal_decision()`. Emits `portal.submitted` → `APPLICATION_SUBMITTED`, `portal.updated`, `admission.decided` → `ADMISSION`.

**Talks to:**

- ⬆ [[DocumentVaultAgent]], [[VPDPreparationAgent]], [[AdmissionRouteAgent]]
- ⬇ [[TrackingAgent]], [[FinanceAgent]] (admission letter starts the visa chain), [[EnrolmentAgent]] (admission letter)
- 🌐 university portals/APIs, email inbox

**Asks:** ☎ VPDPreparationAgent, DocumentVaultAgent. **Answers** ☎ Enrolment.

---

### 3.3 [[PaymentAgent]] · finance · AI ✅ 4.12 `status.narrate` · 🚫 anything near money

**Does:** Executes fee payments (uni-assist, VPD, visa, blocked account, semester fee) with gateway confirmation, retry, and reference matching. Amounts come from `money_facts.json`, never typed in. The narrator may read the receipt back (purpose, amount, receipt no.) — every number must be on the receipt.

**When:** `APPLICATION_SUBMITTED` (uni-assist fee), and on demand anywhere (`payment.confirmed` is a wildcard transition; `payment.semester_fee` before enrolment). Behind the PAYMENT gate (`payment.execute`, binds `money_facts` version). `ApplicationService.prepare_payment()` → `execute_payment()`.

**Talks to:**

- ⬆ [[UniAssistAgent]] / [[VPDPreparationAgent]] / [[VisaAgent]] / [[EnrolmentAgent]] (purpose), money facts
- ⬇ [[UniAssistAgent]] (`fee_paid`), [[EnrolmentAgent]] (`semester_fee_paid`), [[TrackingAgent]], [[FinanceAgent]]
- 🌐 Stripe/PayPal/SEPA, banking APIs

**Asks:** — (leaf). **Answers:** ⛔ **nobody, ever** — a `never_callee`. Four chairs list a line to it (UniAssist, Visa, Finance, Enrolment) so the map matches the money flow; the switchboard refuses all four.

---

### 3.4 [[DeadlineManagerAgent]] · planning · AI ✅ 4.12 `status.narrate` · 🚫 move, add or estimate a date

**Does:** Cascades the final programme deadline backwards through the route's profile (VPD lead time, translation time, APS 8–12 weeks, visa slot lead) into dated milestones with buffers; drives reminders.

**When:** after `ADMISSION` (and re-run on route/programme change). `ApplicationService.cascade()`. Emits `deadlines.cascaded` (fact, no state change). SUBMISSION approval binds `cascade_profile` version.

**Talks to:**

- ⬆ [[AdmissionRouteAgent]] (route), [[ProgrammeDiscoveryAgent]] (deadline), [[VPDPreparationAgent]] / [[TranslatorAgent]] (lead times)
- ⬇ [[TrackingAgent]], [[MonitoringAgent]] (SLA breach detection), [[EscalationAgent]] (reminders that go unanswered), student
- 🌐 calendar/reminder API

**Asks:** 📞 [[QualificationAgent]] (from `certificate`) and 📞 [[AdmissionRouteAgent]] (from `programme` + category) **when nobody handed it a `route`** — before 5.1 it silently assumed `UNI_ASSIST`; now it rings, and `data.asked` shows what came back. Also takes `final_deadline` from the programme row. ☎ ProgrammeDiscoveryAgent. `cascade()` hands it the programme + certificate when the case has no confirmed route, and asks nobody once `route.route` is set. **Answers** ☎ Tracking / CaseManager / Monitoring / Outreach.

---

### 3.5 [[TrackingAgent]] · application · AI ✅ 4.8 `case.explain` (read-only narration, shared with CaseManager)

**Does:** The unified status board — docs → submission → admission → visa → enrolment — assembled from spine state; marks `review.started`.

**When:** `VPD_REQUESTED`, `UNDER_REVIEW`, `PAYMENT_CONFIRMED`, `FORWARDED`, `VISA_SUBMITTED`, `FIRST_DAY` — every waiting room. `ApplicationService.tracking()` / `review_started()`. Emits `tracking.updated` (wildcard) / `review.started` → `UNDER_REVIEW`.

**Talks to:**

- ⬆ everything on the case (read-only)
- ⬇ student, [[MonitoringAgent]] (stale-data signals)
- 🌐 polling/webhooks from portals

**Asks:** ☎ DeadlineManagerAgent, CaseManagerAgent. **Answers** ☎ CaseManager / Monitoring.

---

## 4. Phase 4 — Post-admission

*(service:* `PostAdmissionService`*)*

### 4.1 [[FinanceAgent]] · finance · AI ✅ 4.12 `status.narrate` · 🚫 judge sufficiency (money facts verbatim)

**Does:** Checks funding proof sufficiency — blocked account (€11,904 / €992 per month, from `money_facts.json`), sponsor declaration, or scholarship — and marks `finance_status` (`SUFFICIENT` / `INSUFFICIENT` / `PENDING`).

**When:** `ADMISSION`. `PostAdmissionService.record_finance()`. Emits `finance.confirmed` → `FINANCING_READY` or `finance.pending`.

**Talks to:**

- ⬆ [[UniversityPortalAgent]]/[[UniAssistAgent]] (admission), [[PaymentAgent]] (blocked-account deposit), money facts
- ⬇ [[ConsularRoutingAgent]], [[VisaAgent]] (`finance_proof`)
- 🌐 Fintiba/Expatrio APIs

**Asks:** ⛔ PaymentAgent only (so, effectively, nobody). **Answers** 📞 [[VisaAgent]] (the money verdict for a booking), ☎ ConsularRouting / ResidencePermit.

---

### 4.2 [[ConsularRoutingAgent]] · visa · AI ✅ 4.7 `visa.dossier` (shared with VisaAgent) · 🚫 choose the mission

**Does:** Picks the competent German mission from `consular_missions.json` (residence country first, nationality exceptions, e.g. Syrians routed via Amman/Beirut) and the visa route. The AI explains why *this* mission, citing the table's ids.

**When:** `FINANCING_READY`. `PostAdmissionService.route_consular()`. Emits `consulate.routed` → `VISA_READY`. VISA approval binds `consular` + `money_facts` versions.

**Talks to:**

- ⬆ student (residence, nationality), [[FinanceAgent]]
- ⬇ [[VisaAgent]] (mission), [[DeadlineManagerAgent]] (slot lead time)
- 🌐 Auswärtiges Amt data

**Asks:** ☎ FinanceAgent. **Answers** 📞 [[VisaAgent]] (the mission, when the caller only knows `residence_country`).

---

### 4.3 [[VisaAgent]] · visa · AI ✅ 4.7 `visa.dossier` · 🚫 declare the dossier complete over a floor BLOCK; book/submit (VISA gate)

**Does:** Assembles the national-visa (D) file against the mission's list (admission, finance proof, insurance, passport…), books the appointment, tracks status to grant. The AI reads each dossier item and preps interview Q&A; money facts verbatim.

**When:** `VISA_READY`. Behind the VISA gate (`visa.execute`). `PostAdmissionService.visa_review()` / `visa_book()` / `visa_submit()` / `visa_poll()`. Emits `visa.reviewed`, `visa.appointment_booked`, `visa.submitted` → `VISA_SUBMITTED` (or `visa.submit_blocked`); the mission emits `visa.granted` → `VISA_GRANTED`.

**Talks to:**

- ⬆ [[ConsularRoutingAgent]] (mission), [[FinanceAgent]], [[InsuranceAgent]] (travel/incoming cover), [[DocumentVaultAgent]] (passport, admission letter), [[PaymentAgent]] (€75 fee)
- ⬇ [[HousingAgent]], [[TravelAgent]], [[TrackingAgent]]
- 🌐 embassy portals, email

**Asks:** 📞 [[ConsularRoutingAgent]] when `mission` is missing but `residence_country` is known · 📞 [[FinanceAgent]] when `finance_proof` is missing but `amount_provided` is given — `INSUFFICIENT` / `PENDING` stops the booking with a `NEEDS_INPUT` that names FinanceAgent · ☎ InsuranceAgent, DocumentVaultAgent · ⛔ PaymentAgent. **Answers** ☎ Insurance / Travel.

---

### 4.4 [[InsuranceAgent]] · insurance · AI ✅ 4.11 `form.read` · 🚫 issue/accept an M10; clear a floor BLOCK

**Does:** Validates health insurance (statutory if under 30, otherwise private with equivalence; travel cover is refused for enrolment — § 5 / § 8 SGB V) and obtains the M10 electronic notification the university needs to enrol. The AI reads the insurer's confirmation / Mitgliedsbescheinigung into field proposals.

**When:** `ANMELDUNG` (and a wildcard `insurance.confirmed` for earlier confirmation). `PostAdmissionService.insurance_review()` / `record_insurance()`. Emits `insurance.reviewed`, `insurance.confirmed` → `INSURANCE_ACTIVE`.

**Talks to:**

- ⬆ student (age, docs), [[VisaAgent]] (incoming cover)
- ⬇ [[EnrolmentAgent]] (`m10_receipt`), [[ResidencePermitAgent]]
- 🌐 public insurers, Fintiba, M10 process

**Asks:** ☎ VisaAgent. **Answers** 📞 [[EnrolmentAgent]] (`action: review` on a declared policy), ☎ Visa / ResidencePermit.

---

### 4.5 [[HousingAgent]] · housing · AI ✅ 4.10 `form.read` (Mietvertrag clauses) · 🚫 sign, pay, or mark secured

**Does:** Searches Studentenwerk + private options by city/budget, applies (lotteries), tracks the lease to `housing_secured`. Scam signals are a named failure; the AI reads rent, deposit, notice period, Wohnungsgeberbestätigung clause.

**When:** `VISA_GRANTED`. `PostAdmissionService.housing_search()` / `housing_review()` / `housing_secure()`. Emits `housing.options`, `housing.reviewed`, `housing.secured` → `HOUSING_SECURED`.

**Talks to:**

- ⬆ [[VisaAgent]] (granted), [[ProgrammeDiscoveryAgent]] (city)
- ⬇ [[TravelAgent]], [[AnmeldungAgent]] (address + move-in date, Wohnungsgeberbestätigung)
- 🌐 Studentenwerk, WG-Gesucht

**Asks:** ☎ ProgrammeDiscoveryAgent, TravelAgent. **Answers** ☎ Travel / Anmeldung.

---

### 4.6 [[TravelAgent]] · travel · AI ✅ 4.12 `status.narrate` · 🚫 book; add a date

**Does:** Itinerary against semester start and orientation week.

**When:** `HOUSING_SECURED`. `PostAdmissionService.travel_plan()`; the student's `arrival()` → `arrival.confirmed`. Emits `travel.planned` → `TRAVEL`; `arrival.confirmed` → `ARRIVED`.

**Talks to:**

- ⬆ [[VisaAgent]], [[HousingAgent]], [[OrientationAgent]] (dates)
- ⬇ [[AnmeldungAgent]] (arrival date)
- 🌐 flight/hotel APIs

**Asks:** ☎ VisaAgent, HousingAgent, OrientationAgent. **Answers** ☎ Housing / Anmeldung / Orientation.

---

## 5. Phase 5 — Arrival & study

*(service:* `EnrolmentService`*)*

### 5.1 [[AnmeldungAgent]] · arrival · AI ✅ 4.10 `form.read` (Anmeldung form fields) · 🚫 submit the form; alter a confirmed fact

**Does:** Books the Bürgeramt slot, pre-fills the registration form from confirmed case facts + landlord confirmation, obtains and reads back the Meldebescheinigung.

**When:** `TRAVEL` / `ARRIVED`. `EnrolmentService.anmeldung_prefill()` / `anmeldung_review()` / `anmeldung()`. Emits `anmeldung.prefilled`, `anmeldung.reviewed`, `anmeldung.registered` → `ANMELDUNG`.

**Talks to:**

- ⬆ [[HousingAgent]] (address, move-in), [[TravelAgent]]
- ⬇ [[InsuranceAgent]], [[ResidencePermitAgent]] (Meldebescheinigung), [[EnrolmentAgent]]
- 🌐 city appointment portals

**Asks:** ☎ HousingAgent, TravelAgent. **Answers** ☎ ResidencePermit.

---

### 5.2 [[ResidencePermitAgent]] · arrival · AI ✅ 4.10 `form.read` · 🚫 apply; change the expiry the floor extracted

**Does:** Applies for the student residence permit at the Ausländerbehörde before the visa expires; tracks renewal. The AI reads the appointment letter / permit for dates and conditions.

**When:** `ANMELDUNG` / `INSURANCE_ACTIVE`. `EnrolmentService.permit_review()` / `permit_apply()` / `permit_issue()`. Emits `permit.reviewed`, `permit.applied`, `permit.issued` → `RESIDENCE_PERMIT`.

**Talks to:**

- ⬆ [[AnmeldungAgent]] (Meldebescheinigung), [[EnrolmentAgent]] (enrolment certificate — a circular dependency the lifecycle allows in either order), [[InsuranceAgent]], [[FinanceAgent]]
- ⬇ [[EnrolmentAgent]], [[TrackingAgent]]
- 🌐 Ausländerbehörde portals

**Asks:** ☎ AnmeldungAgent, EnrolmentAgent, InsuranceAgent, FinanceAgent. **Answers** — (nobody rings it).

---

### 5.3 [[EnrolmentAgent]] · enrolment · AI ✅ 4.12 `status.narrate` · 🚫 anything at the ENROLMENT gate or the fee

**Does:** Converts admission into matriculation: admission letter + semester fee paid (€358 from money facts) + M10 receipt → matriculation number. *Enrolled* is the one outcome the narrator may assert.

**When:** `INSURANCE_ACTIVE` / `RESIDENCE_PERMIT` / `ANMELDUNG`. Behind the ENROLMENT gate (`enrolment.execute`, binds `money_facts`). `EnrolmentService.confirm_enrolment()`. Emits `enrolment.completed` → `ENROLMENT` (P0 escalation if it cannot).

**Talks to:**

- ⬆ [[UniversityPortalAgent]]/[[UniAssistAgent]] (admission), [[PaymentAgent]] (semester fee), [[InsuranceAgent]] (M10)
- ⬇ [[CourseRegistrationAgent]], [[StudentServicesAgent]], [[ResidencePermitAgent]] (enrolment certificate)
- 🌐 university enrolment systems

**Asks:** 📞 [[InsuranceAgent]] (`action: review`) when `m10_receipt` is missing but an `insurance_policy` is declared — a policy that is not accepted for enrolment turns the polite `NEEDS_INPUT ["m10_receipt"]` into a `FAILED_BLOCKED` with the finding · ☎ UniversityPortalAgent, UniAssistAgent · ⛔ PaymentAgent. **Answers** ☎ ResidencePermit / CourseRegistration / Orientation / StudentServices.

---

### 5.4 [[CourseRegistrationAgent]] · study · AI ✅ 4.12 `status.narrate` · 🚫 register / drop

**Does:** Module + exam registration for semester 1 from the study plan; flags missed prerequisites/overbooked classes.

**When:** `ENROLMENT`. `EnrolmentService.register_courses()`. Emits `courses.registered` → `COURSE_REGISTRATION`.

**Talks to:**

- ⬆ [[EnrolmentAgent]] (matriculation number), [[ProgrammeDiscoveryAgent]] (programme)
- ⬇ [[OrientationAgent]]
- 🌐 academic portals

**Asks:** ☎ EnrolmentAgent, ProgrammeDiscoveryAgent. **Answers** —.

---

### 5.5 [[OrientationAgent]] · orientation · AI ✅ 4.12 `status.narrate` · 🚫 add a session or a date

**Does:** Orientation schedule + recommended sessions for university and city.

**When:** `COURSE_REGISTRATION`. `EnrolmentService.orientation()`; then `first_day()` / `activate()`. Emits `orientation.planned` → `ORIENTATION`; student's `firstday.reached` → `FIRST_DAY`; university's `study.activated` → `ACTIVE_STUDENT`.

**Talks to:**

- ⬆ [[EnrolmentAgent]], [[TravelAgent]]
- ⬇ [[StudentServicesAgent]], [[TravelAgent]] (dates fed back)
- 🌐 university/Studentenwerk bulletins

**Asks:** ☎ EnrolmentAgent, TravelAgent. **Answers** ☎ Travel.

---

### 5.6 [[StudentServicesAgent]] · services · AI ✅ 4.12 `status.narrate` · 🚫 link / unlink

**Does:** SSO links and service enrolments (library, semester ticket, Mensa card, sports).

**When:** `ORIENTATION`. `EnrolmentService.link_services()`. Emits `services.linked` (wildcard).

**Talks to:**

- ⬆ [[EnrolmentAgent]] (matriculation number)
- ⬇ student
- 🌐 Studentenwerk, university support APIs

**Asks:** ☎ EnrolmentAgent. **Answers** —.

---

## 6. Platform — always on

*(service:* `PlatformService`*)*

### 6.1 [[CaseManagerAgent]] · orchestration · AI ✅ 4.8 `case.explain` (read-only) · 🚫 emit an event; move a state; invent a next action

**Does:** The canonical state machine — applies an event to a state through the lifecycle table, merges facts, names the next agents, carries transition metadata (actor, evidence, deadline, failures, recovery, escalation). Holds when prerequisites are missing instead of failing downstream.

**When:** every event. In v1 the `CaseStore` executes the same `step()` inline on every mutation; the agent is the explainable façade over it. `PlatformService.explain_transition()` (ledger-only `case.explained`). Emits `case.<state>`, `case.blocked` → `REMEDIATION`, `application.ready` → `APPLICATION_READY` (preflight).

**Talks to:**

- ⬆ every agent's `next_events`
- ⬇ every agent (`invoke:<Agent>`), [[EscalationAgent]] (blocked cases), [[TrackingAgent]]
- 🌐 event bus (Temporal/Cadence in prod)

**Asks:** ☎ TrackingAgent, DeadlineManagerAgent, MonitoringAgent. **Answers** ☎ Tracking.

---

### 6.2 [[MonitoringAgent]] · platform · AI ✅ 4.9 `case.anomaly` · 🚫 decide an SLA breach (the clock does); silence an alert

**Does:** Agent health, SLA-breach detection ("stuck 3× the median for this step", from `sla_profile.json`), dashboard.

**When:** scheduled / on every `agent.completed`. `PlatformService.snapshot()` / `check_monitoring()` / `escalate_anomaly()`. Emits `monitoring.ok` or `monitoring.anomaly` + `escalation.required`.

**Talks to:**

- ⬆ all agents (health), [[DeadlineManagerAgent]] (SLA clocks), [[TrackingAgent]]
- ⬇ [[EscalationAgent]]
- 🌐 Prometheus/Grafana, ELK, PagerDuty

**Asks:** ☎ DeadlineManagerAgent, TrackingAgent, EscalationAgent. **Answers** ☎ CaseManager.

---

### 6.3 [[EscalationAgent]] · platform · AI ✅ 4.9 `case.anomaly` (ticket proposal only) · 🚫 auto-escalate money or submission; contact a student directly

**Does:** Opens tickets, notifies student/advisor with severity (P0–P3), keeps the human in the loop; owns the `REMEDIATION` doorway.

**When:** `REMEDIATION`, any `escalation.required` / `case.blocked`. `PlatformService.open_ticket()`. Emits `escalation.opened`.

**Talks to:**

- ⬆ [[MonitoringAgent]], [[CaseManagerAgent]], [[DocumentQCAgent]] (failures), any agent's `blocked()`
- ⬇ humans (advisor, student), [[DocumentVaultAgent]] (re-collection)
- 🌐 Twilio/SendGrid, Jira/ServiceNow

**Asks:** — (leaf). **Answers** ☎ Monitoring.

---

### 6.4 [[PrivacyGDPRAgent]] · platform · AI ✅ 4.12 `status.narrate` (consent record only) · 🚫 grant / narrow / revoke consent; claim an erasure

**Does:** Consent registry, access audit, DSAR export / erasure — across every record the other agents wrote. Export / erase are never narrated.

**When:** on request (`action = consent | export | erase`). `PlatformService.grant_consent()` / `export_data()` / `erase_data()`. Emits `privacy.consent_updated` / `privacy.exported` / `privacy.erased`.

**Talks to:**

- ⬆ student/admin request
- ⬇ [[DocumentVaultAgent]] (erasure of files), the ledger (export)
- 🌐 IAM/OAuth2, consent DB, encryption service

**Asks:** — (leaf). **Answers:** ⛔ **nobody, ever** — a `never_callee`. Erasure is a right the service executes behind an approval, not an answer a colleague can fetch.

---

## 7. Any phase — the student's desk

*(service:* `OutreachService`*)*

### 7.1 [[OutreachAgent]] · outreach · AI ✅ 5.0 `outreach.assist` · 🚫 send anything; write the contact book or thread log

**Does:** The student's CRM. Robot: contact book + thread log + follow-up clock from `outreach_rules.json` (due after 7 days, parked after 3 touches, ≤ 180 / ≤ 90 words). AI: research contacts from page text (an address must be on the page), draft ONE mail with ONE question in the contact's language, classify pasted replies (`ANSWERED` / `REFERRED` / `NEEDS_INFO` / `AUTO_REPLY` / `DECLINED` / `UNCLEAR`). The student sends; there is no SMTP path.

**When:** any state, on the student's request. `OutreachService.board()` / `questions()` / `add_contact()` / `research()` / `confirm_contacts()` / `draft()` / `mark_sent()` / `log_reply()` / `confirm_reply()`. Emits ledger-only `outreach.reviewed`, `outreach.researched`, `outreach.reply_read`; owner-confirmed records `outreach.contact_added`, `outreach.contacts_confirmed`, `outreach.sent`, `outreach.reply_confirmed` (R-AI-ADVISORY: owner-only, reply text hash-only). No state change, ever.

**Talks to:**

- ⬆ [[ProgrammeDiscoveryAgent]] (the programme row), [[QualificationAgent]] (`hzb_category`), [[LanguageAgent]] (`language_status`), student profile, pasted page text and replies
- ⬇ student (drafts, due list), the ledger (contacts, threads)
- 🌐 read-only page fetcher; the student's own mail client

**Asks:** 📞 [[QualificationAgent]] (from `certificate`) and 📞 [[LanguageAgent]] (from `profile.language_level`) to fill `hzb_category` / `language_status` in a draft — otherwise the visible `[hzb_category]` placeholder stays · ☎ ProgrammeDiscoveryAgent, AdmissionRouteAgent, DeadlineManagerAgent. **Answers** — (nobody rings it).

---

## 8. The diagram — who talks to whom, through the case

Read left→right along the student's journey. `═►` = lifecycle hand-off (state change), `─►` = data dependency (reads the other's output, through the case), `┄►` **asks** = a 5.1 phone line that is live today (the answer stays inside the caller's result), **[GATE]** = human signature required.

```mermaid
flowchart TD
    subgraph PLATFORM["PLATFORM (listens to everything)"]
        direction LR
        CM[CaseManager] --- MON[Monitoring] --> ESC[Escalation]
        PRIV[PrivacyGDPR]
    end
    SP[Student Profile] --> QUAL[Qualification]
    QUAL -->|hzb_category, aps| ROUTE{{"AdmissionRoute [ROUTE]"}}
    ROUTE ==> PROG[ProgrammeDiscovery]
    QUAL -->|category filter| PROG
    PROG -->|programme| VAULT[DocumentVault]
    PROG -->|language req| LANG[Language]
    VAULT -->|items + readings| QC[DocumentQC]
    QC -->|2nd pass| TRANS[Translator]
    TRANS -->|pairs| QC
    QC -->|validated| READY([APPLICATION_READY])
    LANG -.->|preflight fact| READY
    READY --> VPD[VPDPreparation]
    READY --> UA{{"UniAssist [SUBMISSION]"}}
    READY --> UP{{"UniversityPortal [SUBMISSION]"}}
    VPD -->|vpd_id| UA
    VPD -->|fee| PAY{{"Payment [PAYMENT]"}}
    UA -->|fee_paid| PAY
    UP -->|admission| DM[DeadlineManager]
    PAY --> DM
    DM -->|deadline| TRACK[Tracking]
    UA --> TRACK
    UP --> TRACK
    TRACK -->|ADMISSION| FIN[Finance]
    FIN -->|proof| CONSULAR[ConsularRouting]
    CONSULAR -->|mission| VISA{{"Visa [VISA]"}}
    FIN -.->|money_facts| PAY
    VISA -->|cover| INS[Insurance]
    VISA ==> HOUSE[Housing]
    HOUSE -->|dates| TRAVEL[Travel]
    HOUSE -->|address| ANM[Anmeldung]
    ANM -->|Meldebesch.| PERMIT[ResidencePermit]
    INS -->|M10| ENROL{{"Enrolment [ENROLMENT]"}}
    PERMIT -->|enrol. cert| ENROL
    PAY -.->|semester fee| ENROL
    ENROL -->|matriculation no.| CREG[CourseRegistration]
    CREG --> ORIENT[Orientation]
    ORIENT --> SVC[StudentServices]
    OUT[Outreach — any phase]
    DM -.->|asks| QUAL
    DM -.->|asks| ROUTE
    VISA -.->|asks| CONSULAR
    VISA -.->|asks| FIN
    ENROL -.->|asks| INS
    OUT -.->|asks| QUAL
    OUT -.->|asks| LANG
```

**Three things the diagram is deliberately honest about:**

1. **Every *written* arrow goes through the spine.** No agent holds a reference to another agent. Since 5.1 an agent may *ask* a colleague through the switchboard, but the colleague writes nothing — the root agent's event carries the whole call tree in `basis.calls`, so the ledger can still replay every conversation, phone calls included. An AI reading still cannot leak from one chair into another without being written — and validated — on the case first.
2. **The five gates are the only places a human must act.** Everything else is student-confirms-when-asked (AI readings, outreach records) or fully automatic.
3. **REMEDIATION is a loop, not a dead end.** QC failure, translation rejection, blocked route, missing document → Escalation + Vault re-collection → QC again → back to `UNDER_REVIEW`.

---

## 9. What the AI does to each agent

The standing rule for all 30: **robot floor** (always runs) + **AI eyes** (advisory: proposal + confidence + needs-human) + **human confirmation**. The AI never lives in the spine — never touches invariants, ledger, approvals, version binding, money/policy facts, or auth. A confirmed AI re-read that changes an extracted fact is **drift** and kills the approval that was signed on the old fact. **30 / 30 harnessed.**

| Agent | Chair | Task id | Build | What the AI adds | What the AI can never do here |
|---|---|---|---|---|---|
| [[DocumentVaultAgent]] | reads | `document.read` | ✅ 4.1 | Reads each upload: type, holder, dates, language, page count → *proposals*; disagreement with the declared label above threshold → HOLD | Change a record field (R-AI-ADVISORY), clear a floor BLOCK, delete/supersede a document |
| [[DocumentQCAgent]] | reads | `document.qc` | ✅ 4.2 | Cross-document eyes: name variants across scripts, grade/date inconsistency, tampering signals; ref-matched to items | Pass a bundle the floor blocked; an AI BLOCK below threshold becomes WARN + human (rule 3b) |
| [[TranslatorAgent]] | reads | `translation.check` | ✅ 4.3 | Reads original↔translation pairs for omissions, name swaps, wrong language | Accept a pair whose digit signature fails; dispatch (DISPATCH mode never calls the model) |
| [[QualificationAgent]] | reads + explains | `qualification.read` | ✅ 4.4 | Reads certificate text (grade/stream/year as printed → `DECLARED_VS_PRINTED`); explains the matched rule in B1 English **citing the row id** | Decide category/pathway/APS; cite a rule it was not shown (rule 7); name a category the engine did not produce (veto) |
| [[AdmissionRouteAgent]] | explains | `route.explain` | ✅ 4.5 | "Why UNI_ASSIST and not DIRECT" in plain words, citing the engine's `rule_id` + programme flags; the first-steps list narrated | Change the route/verdict; touch the ROUTE gate; add a step the engine did not emit |
| [[ProgrammeDiscoveryAgent]] | explains | `programme.match` | ✅ 4.6 | Turns "English-taught CS bachelor's, no tuition, winter intake" into a *ranked* shortlist with reasons, from the filtered set | Add a programme the filter excluded; select on the student's behalf |
| [[LanguageAgent]] | explains | `language.explain` | ✅ 4.11 | Plain-language "what your B2 means for this programme", naming only accepted certificates, citing `language_rules.json` ids | Mark a requirement MET; change the status; name an unaccepted certificate; estimate beyond the planning rows |
| [[VPDPreparationAgent]] | counts → narrates | `status.narrate` | ✅ 4.12 | Reads the decided VPD receipt aloud (id, status), citing `vpd:<id>` / `programme:<id>` | Request, pay, or date anything; state an outcome |
| [[UniAssistAgent]] | counts → narrates | `status.narrate` | ✅ 4.12 | Narrates the submission / decision receipt (`submission:UA-…`); may quote the receipt's own "4–6 weeks", nothing else | submit, pay, click; estimate; promise |
| [[UniversityPortalAgent]] | counts → narrates | `status.narrate` | ✅ 4.12 | Narrates the submission or decision; may say *admitted* only on a decision receipt | submit, pay, click; claim admission on a submission |
| [[PaymentAgent]] | pays → narrates | `status.narrate` | ✅ 4.12 | Reads the receipt back (purpose, amount, receipt no.), citing `payment:<rcpt>` + `money:<PURPOSE>@v`; every number must be on the receipt | anything near money: amount, retry, refund, "now pay X" |
| [[DeadlineManagerAgent]] | counts → narrates | `status.narrate` | ✅ 4.12 | Narrates the cascade (`cascade:<final>@<profile v>`, `deadline:<type>`) — dates only as pinned | move, add or estimate a date |
| [[TrackingAgent]] | explains | `case.explain` | ✅ 4.8 | "Where is my application and what happens next?" — answered from spine state, read-only, with the transition's evidence/deadline quoted | Assert a status the case does not hold; promise a date |
| [[FinanceAgent]] | counts → narrates | `status.narrate` | ✅ 4.12 | Repeats required / provided / gap from the record, citing `money:BLOCKED_ACCOUNT_STUDY@v`; INSUFFICIENT verdicts are narrated too | judge sufficiency; promise a visa ("as good as granted" is vetoed) |
| [[ConsularRoutingAgent]] | explains | `visa.dossier` | ✅ 4.7 | Explains why *this* mission (exception cases), citing `consular_missions.json` ids | Choose the mission |
| [[VisaAgent]] | reads + explains | `visa.dossier` | ✅ 4.7 | Dossier completeness against the mission's list (reads each item), interview-prep Q&A; money facts from `money_facts.json` verbatim | Declare the dossier complete over a floor BLOCK; book/submit (VISA gate) |
| [[InsuranceAgent]] | reads | `form.read` | ✅ 4.11 | Reads the insurer's confirmation / Mitgliedsbescheinigung into field proposals; floor blocks travel / private-without-exemption cover for enrolment (§ 5 / § 8 SGB V) | Issue/accept an M10; accept a policy; clear a floor BLOCK |
| [[HousingAgent]] | reads | `form.read` | ✅ 4.10 | Reads the Mietvertrag: rent, deposit, notice period, Wohnungsgeberbestätigung clause; scam-signal findings | Sign, pay, or mark secured |
| [[TravelAgent]] | plans → narrates | `status.narrate` | ✅ 4.12 | Narrates the itinerary and the caller-supplied semester start | book; add a date |
| [[AnmeldungAgent]] | reads | `form.read` | ✅ 4.10 | Pre-fills the Anmeldung form from confirmed case facts; reads the Meldebescheinigung back | Submit the form; alter a confirmed fact |
| [[ResidencePermitAgent]] | reads | `form.read` | ✅ 4.10 | Reads the appointment letter / permit for dates and conditions | Apply; change the expiry the floor extracted |
| [[EnrolmentAgent]] | pays → narrates | `status.narrate` | ✅ 4.12 | Narrates the matriculation record (`enrolment:<matr>`); *enrolled* is the one outcome it may assert | anything at the ENROLMENT gate or the fee |
| [[CourseRegistrationAgent]] | counts → narrates | `status.narrate` | ✅ 4.12 | Narrates the course list + count | register / drop |
| [[OrientationAgent]] | plans → narrates | `status.narrate` | ✅ 4.12 | Narrates the session plan + count | add a session or a date |
| [[StudentServicesAgent]] | counts → narrates | `status.narrate` | ✅ 4.12 | Narrates the linked services + count | link / unlink |
| [[CaseManagerAgent]] | explains | `case.explain` | ✅ 4.8 | The conversational layer over the state machine — read-only, quotes the transition spec (actor, evidence, deadline, recovery) | Emit an event; move a state; invent a next action |
| [[MonitoringAgent]] | watches | `case.anomaly` | ✅ 4.9 | Spots "stuck 3× median for this step" patterns and drafts the alert text | Decide an SLA breach (the clock does); silence an alert |
| [[EscalationAgent]] | watches | `case.anomaly` | ✅ 4.9 | Proposes the ticket (severity, recipient, summary) for a human to open | Auto-escalate money or submission; contact a student directly |
| [[PrivacyGDPRAgent]] | keeps the register → narrates | `status.narrate` | ✅ 4.12 | Narrates the consent record (categories, retention); export / erase are never narrated | grant / narrow / revoke consent; claim an erasure (`erased` vetoed) |
| [[OutreachAgent]] | proposes + drafts | `outreach.assist` | ✅ 5.0 | Research contacts from page text (address must be on the page), draft ONE mail with ONE question in the contact's language within the cap, classify pasted replies (class / summary / referral / deadline / documents) — all proposals until the owner confirms | Send anything (no SMTP path); write the contact book or thread log (owner-only records); invent a contact, a deadline or a promise |

**Kernel rules that apply to every harnessed chair** (`nansen/harness/__init__.py`):

1. the floor runs and the AI can only add findings
2. model output is a proposal until `student:{owner}` confirms
3. the model sees only what the task needs, never the case — 3b. an AI `BLOCK` below threshold becomes `WARN` + needs-human
4. provenance in ink (reader, model, prompt version, confidence, who agreed)
5. fallback, never failure
6. the harness imports nothing that can write
7. cite or be silent

**And across a phone line (5.1):** the callee's AI is bounded exactly as in its own chair, its voice is muted (`narrate=False`), and the root event's `basis.calls.needs_human` is `true` if **any** hop asked for a human. Asked values are the callee's *floor* outputs; a callee's AI suggestions are not consumed by the caller.

---

## 10. The switchboard — who may ask whom

> **Build 6.0 — Autopilot sits above all of this** ([doc](harness/AUTOPILOT.md)): a pure planner over the lifecycle states picks the next *service call*; the runner drives until a human (INPUT / UPLOAD / APPROVAL) or the world (EXTERNAL) must act and hands over a stop card. No agent changed. The five gates still need the owner's signature — minted PENDING, signed via `POST /approve`, executed on the next drive — and every drive is one `autopilot.drove` ledger row.
>
> **Build 6.1 — the UI renders the stop card** ([spec](ui/UX.md)): `/app` is a static page over the same routes; no agent changed. The one new service, `WorldService` (`svc:world`), holds no agent — it calls the existing decision methods (uni-assist, portal, visa poll, permit, first day, activation) and writes a `world.reported` row naming the human who reported the letter.

*(code:* `nansen/core/dispatch.py` · *directory:* `nansen/data/agent_graph.json` v2026.09.0 (10th key in `policy_versions()`) · *doc:* [[Nansen DISPATCH|docs/harness/DISPATCH.md]] · *tests:* `tests/test_dispatch.py`*)*

**The metaphor.** Before 5.1 each agent was a clerk in a closed office: it answered only with what was slid under its door. Now a clerk can pick up the phone — but the phone goes through a **switchboard, not a phone book**. The operator owns the only directory; a clerk cannot dial a number the operator does not have.

**Refused, in this order** (a refusal is a `NEEDS_INPUT` result with `data.refused = "<reason>"` — never an exception; the caller does what it did before 5.1):

1. callee is a `never_callee` — **Payment**, **PrivacyGDPR** (money and erasure are facts a *service* establishes behind an approval)
2. caller has no outgoing lines (Qualification, Escalation, Payment, PrivacyGDPR are leaves)
3. caller → callee line is not in the directory
4. unknown callee name
5. depth would exceed `max_depth` (3)
6. callee is already in the current chain (cycle)
7. more than `max_calls_per_root` (8) connected calls under one root
8. no dispatcher on the context at all (a bare agent run) — every ask is refused, so an agent's floor must always work alone

**What the callee gets:** only the payload the caller hands it, plus the root's `state` and `today`, and `narrate=False`. Never the case. It runs with `store=None` and a silent bus: no event, no write, no voice.

**The directory** (✱ = live in code today · † = listed for documentation, always refused):

| Caller | May ask | Is asked by |
|---|---|---|
| QualificationAgent | — | AdmissionRoute, ProgrammeDiscovery, DocumentVault, DeadlineManager ✱, Outreach ✱ |
| AdmissionRouteAgent | Qualification, ProgrammeDiscovery | DocumentVault, VPDPreparation, DeadlineManager ✱, Outreach |
| ProgrammeDiscoveryAgent | Qualification, Language | AdmissionRoute, Language, DocumentVault, DeadlineManager, Housing, CourseRegistration, Outreach |
| LanguageAgent | ProgrammeDiscovery | ProgrammeDiscovery, Outreach ✱ |
| DocumentVaultAgent | AdmissionRoute, Qualification, ProgrammeDiscovery | VPDPreparation, UniAssist, UniversityPortal, Visa |
| DocumentQCAgent | Translator | Translator |
| TranslatorAgent | DocumentQC | DocumentQC |
| VPDPreparationAgent | AdmissionRoute, DocumentVault | UniAssist, UniversityPortal |
| UniAssistAgent | VPDPreparation, DocumentVault, Payment † | Enrolment |
| UniversityPortalAgent | VPDPreparation, DocumentVault | Enrolment |
| PaymentAgent | — | **never** (4 lines listed †) |
| DeadlineManagerAgent | AdmissionRoute ✱, ProgrammeDiscovery, Qualification ✱ | Tracking, CaseManager, Monitoring, Outreach |
| TrackingAgent | DeadlineManager, CaseManager | CaseManager, Monitoring |
| FinanceAgent | Payment † | ConsularRouting, Visa ✱, ResidencePermit |
| ConsularRoutingAgent | Finance | Visa ✱ |
| VisaAgent | ConsularRouting ✱, Finance ✱, Insurance, DocumentVault, Payment † | Insurance, Travel |
| InsuranceAgent | Visa | Visa, ResidencePermit, Enrolment ✱ |
| HousingAgent | ProgrammeDiscovery, Travel | Travel, Anmeldung |
| TravelAgent | Visa, Housing, Orientation | Housing, Anmeldung, Orientation |
| AnmeldungAgent | Housing, Travel | ResidencePermit |
| ResidencePermitAgent | Anmeldung, Enrolment, Insurance, Finance | — |
| EnrolmentAgent | Payment †, Insurance ✱, UniversityPortal, UniAssist | ResidencePermit, CourseRegistration, Orientation, StudentServices |
| CourseRegistrationAgent | Enrolment, ProgrammeDiscovery | — |
| OrientationAgent | Enrolment, Travel | Travel |
| StudentServicesAgent | Enrolment | — |
| CaseManagerAgent | Tracking, DeadlineManager, Monitoring | Tracking |
| MonitoringAgent | DeadlineManager, Tracking, Escalation | CaseManager |
| EscalationAgent | — | Monitoring |
| PrivacyGDPRAgent | — | **never** |
| OutreachAgent | ProgrammeDiscovery, Qualification ✱, Language ✱, AdmissionRoute, DeadlineManager | — |

Mutual pairs (QC ⇄ Translator, Visa ⇄ Insurance, Housing ⇄ Travel, Tracking ⇄ CaseManager) are listed both ways on purpose — each direction is a real question — and the runtime cycle check keeps any single call from bouncing back.

**The seven live lines** (`grep -n "ctx.ask(" nansen/agents/*.py`):

| Caller | Rings | When | On refusal |
|---|---|---|---|
| DeadlineManager | Qualification | `route` not passed, `certificate` present | the old `UNI_ASSIST` default, now visible in `data.asked` |
| DeadlineManager | AdmissionRoute | after the category is known, `programme` present | same |
| Visa | ConsularRouting | `mission` missing, `residence_country` known | asks the caller for `mission` as before |
| Visa | Finance | `finance_proof` missing, `amount_provided` given | asks the caller for `finance_proof` as before |
| Enrolment | Insurance | `m10_receipt` missing, `insurance_policy` declared | `NEEDS_INPUT ["m10_receipt"]` as before |
| Outreach | Qualification | drafting with a `certificate` but no `hzb_category` | visible `[hzb_category]` placeholder |
| Outreach | Language | drafting with `profile.language_level` but no `language_status` | visible placeholder |

**What it looks like on the receipt** (the root event's `basis.calls`):

```json
{"graph_version": "2026.09.0", "n": 1, "refused": 0, "max_depth": 1, "needs_human": false,
 "tree": [{"caller": "DeadlineManagerAgent", "callee": "AdmissionRouteAgent", "depth": 1,
           "status": "OK", "refused": "", "reader": "none", "confidence": 0.0}]}
```

A refused hop reads `"status": "REFUSED", "refused": "edge QualificationAgent → AdmissionRouteAgent is not in agent_graph.json v2026.09.0"` — and the case is exactly as it would have been without the call. After the cascade above, `case.route.route` is still `""`: the colleague computed a route on the phone; nobody wrote one down.

> Known limits → [[F-21]]: only 7 lines in use; asked values are floor outputs; no per-callee timeout or cost budget; edges hand-derived from this atlas (regenerate and diff when a chair changes); trace entries are covered by the root event's hash chain only, not signed per hop.

---

## 11. Re-generating this atlas

```bash
cd nansen
python3 - <<'EOF'
import sys, json; sys.path.insert(0,'.')
from nansen.agents import REGISTRY
from nansen.core.lifecycle import TRANSITIONS, next_agents
for n,c in REGISTRY.items(): print(n, c.domain, getattr(c,'harness_task',''), c.key_inputs, c.key_outputs)
for t in TRANSITIONS: print(t.event, t.from_states, '->', t.to, t.actor)
g = json.load(open('nansen/data/agent_graph.json'))            # 5.1: the directory
print(g['version'], g['never_callees'], g['limits'])
for k,v in g['edges'].items(): print(' ', k, '->', v)
EOF
grep -n '_run("' nansen/services/*.py        # which service runs which agent (the root calls)
grep -n 'ctx.ask(' nansen/agents/*.py        # which agent rings which (the live phone lines)
```

**Related:**

- [[Nansen Harness README|docs/harness/README.md]] (status)
- [[Nansen Harness ROLLOUT|docs/harness/ROLLOUT.md]] (order + non-negotiables)
- [[Nansen DISPATCH|docs/harness/DISPATCH.md]] (the switchboard, 5.1)
- `docs/harness/agents/*.md` (per-agent deep docs)
- `nansen/agents/README_*.md` (per-agent READMEs)
