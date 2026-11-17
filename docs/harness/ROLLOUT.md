# Harness rollout — the order the staff get their eyes

One agent per build. Each build ships: the agent on the leash, its tests
(floor / eyes / doubt / inviolable floor / degrade / vault holds), a demo
that tells the student's story, and its page under `docs/harness/agents/`.
Nothing ships without all five.

The three kinds of chair (from the conversation that started this):

| Kind | AI does | Who decides |
|---|---|---|
| **Reads & judges** | opens envelopes; extracts; spots missing/mismatched/fake | AI proposes → student confirms → spine records |
| **Explains & watches** | answers "why / what next / what does this letter mean"; notices anomalies | robot computes the number; AI explains it — never the reverse |
| **Counts & pays** | (almost) nothing — maybe plain-language status | robot only. No model near money, deadlines, or submission triggers |

## Order

| Build | Agent | Kind | Task id | Why this order |
|---|---|---|---|---|
| 4.1 ✅ | DocumentVaultAgent | reads | `document.read` | Layal's missing page lives here. Hardest chair; proves the leash. |
| 4.2 ✅ | DocumentQCAgent | reads | `document.qc` | 4.1 exposed the cross-script name false-positive; QC learned `NAME_SCRIPT_DIFFERS` (floor WARN) → `NAME_VARIANT`/`NAME_MISMATCH` (AI), grade/date consistency. Kernel gained rule 3b + ref matching. Strict xfail flipped. |
| 4.3 ✅ | TranslatorAgent | reads | `translation.check` | DISPATCH/VERIFY modes; floor digit-signature + language + attestation; clerk reads pairs for omissions/name swaps. `translation.rejected` on the ledger. Failure C has a detector. |
| 4.4 ✅ | QualificationAgent | reads+explains | `qualification.read` | Read the certificate the way anabin would; **cite** `anabin_rules.json` rule ids, never invent eligibility. Route stays a human-approved gate (ROUTE scope). Kernel rule 7 (cite-or-be-silent) + agent veto on explanations naming another category. |
| 4.5 ✅ | AdmissionRouteAgent | explains | `route.explain` | Plain-language "why UNI_ASSIST and not DIRECT", with the rule ids. Robot decides; AI narrates. Naming-vs-recommending veto; confirmed record carries no model text. |
| 4.6 ✅ | ProgrammeDiscoveryAgent | explains | `programme.match` | "English-taught CS bachelor's, no tuition, winter intake" → ranked shortlist with reasons. Selection remains the student's click. Catalogue is now a staff file (JSON/CSV/XLSX), validated + content-hash versioned; rule 7 covers `ranked`. |
| 4.7 ✅ | VisaAgent + ConsularRoutingAgent | reads+explains | `visa.dossier` | Dossier completeness against the mission's list; money facts from `money_facts.json` verbatim (amount veto). Mission veto table-driven. `visa_review` is free; a signed submit stopped by an AI BLOCK is recorded (`visa.submit_blocked`). Interview-prep Q&A deferred to 4.8 `case.explain`. |
| 4.8 ✅ | CaseManagerAgent / TrackingAgent | explains | `case.explain` | "Where's my application?" answered **from spine state, read-only** (`explain_slice`, `lifecycle:<hash>`). Vetoes: other state, false outcome, invented date, duration estimate. `tracking(question)` + `explain_transition` dry run; `/explain`, `/what-if`. One ledger line per question; polls free. |
| 4.9 ✅ | MonitoringAgent + EscalationAgent | watches | `case.anomaly` | Clocks from `sla_profile.json` (SLOW > median, STUCK > 3× median, stale approvals / prepared payments) raise alerts → tickets. AI adds PATTERN_* anomaly *proposals* (never alerts), drafts digest + ticket body, may only propose priority. Money/submission scopes human-only. |
| 4.10 ✅ | HousingAgent / AnmeldungAgent / ResidencePermitAgent | reads | `form.read` | Floor measures DECLARED form facts against `form_rules.json` (deposit cap § 551 BGB, notice § 573c, Anmeldung clause § 19 BMG, 14-day deadline § 17 BMG, renewal lead); AI reads Mietvertrag / Meldebescheinigung / permit letter into `fields` receipts; owner confirms via `confirm_form_reading`; R-AI-ADVISORY extended to the three `*_reading` records; `secure` refuses on blocking issues unless a named human overrides. |
| 4.11 ✅ | InsuranceAgent + LanguageAgent | reads · explains | `form.read` (mode insurance) · `language.explain` | Insurance: floor checks the DECLARED policy against `form_rules.json` `insurance.*` (accepted types § 5/§ 8 SGB V BLOCK, exemption, age limit, cover gap); AI reads the insurer's letter into `insurance.reading`; owner confirms; `record_insurance` refuses on blocking unless a named human overrides; M10 never from the model. Language: status from `language_rules.json` (ladder, thresholds, accepted lists, planning rows); AI explains only — vetoes on unaccepted certificates, other status, "met", free durations. |
| 6.1 ✅ | Student UI + the world answering | renders → reports | — | `nansen/ui/` static page (no build step) served at `/app`; the stop card is the screen; `GET /case/{id}/ui` pure bundle; `POST /case/{id}/world` runs the webhook-equivalent service method + `world.reported` provenance row; refusals become BLOCKED cards; document confirm/replace routes under R-AI-ADVISORY. Spec `docs/ui/UX.md`. |
| 6.0 ✅ | Autopilot (the whole spine) | drives → stops | — | `plan()` pure planner + `Autopilot.drive()` runner; six stop kinds (INPUT / UPLOAD / APPROVAL / EXTERNAL / BLOCKED / DONE); never invents a fact, never selects, never clears a BLOCK, never calls a model; gates mint PENDING approvals and stop, the owner signs, the next drive executes on the signature; ledger row `autopilot.drove` with journey + card + policy versions, empty patch. `POST /case/{id}/autopilot` + `/preview`. |
| 5.1 ✅ | the switchboard (all 30) | asks colleagues | — | `ctx.ask(callee, payload)` → `Dispatcher` → `agent_graph.json` v2026.09.0 (61 edges). Never Payment/Privacy; refused calls are `NEEDS_INPUT` + `data.refused`, caller falls back to its floor; sub-calls storeless + silent + `narrate=False`; whole tree in the root event's `basis.calls`. Four lines wired (DeadlineManager, Visa, Enrolment, Outreach). |
| 5.0 ✅ | OutreachAgent (new) | proposes + drafts | `outreach.assist` | The student's CRM: contact book + thread log + follow-up clock from `outreach_rules.json` (robot); research / draft / classify (AI, bounded to page text, case facts, one question, contact language, word caps); the student sends and confirms (owner-only records, hash-only reply text). 9 API endpoints. |
| 4.12 ✅ | PaymentAgent, FinanceAgent, DeadlineManagerAgent, UniAssistAgent, UniversityPortalAgent, VPDPreparationAgent, TravelAgent, EnrolmentAgent, CourseRegistrationAgent, OrientationAgent, StudentServicesAgent, PrivacyGDPRAgent | counts & pays → **narrates** | `status.narrate` | The "deterministic or nothing" chairs keep exactly that decision code; a narrator now reads the **decided receipt** aloud afterwards (`nansen/agents/narrate.py`). Strictest leash in the building: any number not on the receipt, any directive (pay/submit/cancel/revoke…), any promised or asserted outcome, other state, foreign date or estimated duration ⇒ withheld. Provenance in `basis.narration` on the existing events; text only in transient output + `payments/finance/travel.voice`; R-AI-ADVISORY forbids confirming or copying a voice. Kill switch `NANSEN_NARRATE=0`. **29/29 chairs harnessed — rollout complete.** |

## Prerequisites carried forward from 4.1

- **Vision/OCR reader** — needed before 4.2/4.3 add real value on scanned
  PDFs. It is a `Reader`, not a kernel change: `content` becomes a data-URI
  or object key; `HttpLLMReader` gains an image-part encoder.
- ~~**Ref-based extraction matching** (prompt v2)~~ — done in 4.2 (`PROMPT_VERSION 2026.09.2`).
- **Deterministic transliteration table** (ICAO 9303 Arabic→Latin, then
  Devanagari/CJK) — lets the QC floor clear common cross-script names
  without a model. Small, high-value.
- **Labelled bundle set** — ~50 anonymised/synthetic bundles with ground
  truth, to calibrate `threshold` and measure prompt versions. Without it,
  every threshold is an opinion.
- **Reading blobs off-case** — when `proposed`/`findings` volume grows, move
  to a blob store with hashes on the case (ledger keeps the hash).

## Non-negotiables (repeat them at every build)

1. The robot floor runs. The AI can add findings, not remove them.
2. Model output is a proposal until `student:{owner}` confirms — enforced by
   R-AI-ADVISORY, tested from every direction we can think of.
3. The model sees only what the task needs. Never the case.
4. Provenance in ink: reader, model, prompt version, confidence, who agreed.
5. Fallback, never failure. `Harness.read` does not raise.
6. Nothing in `nansen/harness/` imports anything that can write.
