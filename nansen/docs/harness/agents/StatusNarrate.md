# Build 4.12 — the twelve "counts & pays" chairs: a voice, never a hand (`status.narrate`)

**Agents:** PaymentAgent · FinanceAgent · DeadlineManagerAgent · UniAssistAgent · UniversityPortalAgent · VPDPreparationAgent · TravelAgent · EnrolmentAgent · CourseRegistrationAgent · OrientationAgent · StudentServicesAgent · PrivacyGDPRAgent
**Task id:** `status.narrate` · **Prompt version:** `2026.09.12` · **Chair type:** narrates (explain-only over a decided receipt)
**Code:** `nansen/agents/narrate.py` (the leash) · `nansen/agents/{application,documents,pre_arrival,arrival,platform}.py` (the twelve, unchanged decisions) · `nansen/services/__init__.py` (`_run` state/kill-switch, `_apply` basis) · `nansen/core/invariants.py` (R-AI-ADVISORY voice clause)
**Tests:** `tests/test_harness_narrate.py` (12) · **Demo:** `PYTHONPATH=. python3 demo/demo_harness_narrate.py`

---

## 1. In plain words

Twelve chairs in the office never think — they **count**. One counts the money on a receipt and stamps it paid. One counts backwards from a deadline and pins dates on the wall. One counts euros in a blocked account against the number in the rulebook. One files the uni-assist envelope. One writes the matriculation number on the card. One keeps the consent register. Until today they had no voice at all: the student got a receipt with codes on it — `FIN-0A2F23 INSUFFICIENT gap 6904.0` — and had to guess what it meant.

Build 4.12 gives each of those chairs a **narrator** who sits *behind* the counter, not at it. The clerk finishes, stamps the receipt, and slides it back. Only then does the narrator lean over and read it aloud in plain B1 English: *"The account shows 5000 EUR of the 11904 EUR required; the gap is 6904 EUR."*

The narrator's rules are stricter than any other voice in the building, because the receipts here are about money, dates and submissions:

- It may read **only the receipt** (and the handful of versioned ids the clerk stamped on it). It never sees the case, the student's file, or the other chairs' work.
- It may say **only numbers that are on the receipt** — not just money: counts, reference numbers, years, everything. One invented "30 EUR for postage" and the whole sentence is withheld.
- It may **not tell the student to do anything**: pay, transfer, refund, retry, submit, withdraw, cancel, sign, register, book, move, extend, delete, revoke. ("You do **not** need to pay again" is fine — negation is read.)
- It may **not promise an outcome** the receipt does not show: no "your visa is granted", no "as good as admitted", no "your data has been erased" from a consent record.
- It may not name a lifecycle state other than the case's, quote a date that is not on the receipt, or estimate a duration the receipt does not literally contain.
- It must **cite the receipt id** (and may cite the money/programme/deadline ids it was shown). An id it was not shown is stripped and the text is marked `unverified`, `needs_human`.

And the most important rule is not a veto but an absence: **the narrator runs after the decision, on a copy of the receipt, and returns text.** It has no code path to the payment, the cascade, the submission, the consent register or the matriculation number. `handle()` for all twelve agents is byte-for-byte the same decision code as before 4.12; the tests that pin those outputs (`test_agents.py`, `test_os.py`) did not change.

## 2. The three layers, per chair

| Chair | Robot floor (unchanged) | The receipt the voice reads | Receipt id | Also citable | Outcomes it may assert |
|---|---|---|---|---|---|
| PaymentAgent | fee from `money_facts.json`, execute, `CONFIRMED` | purpose, amount, status, receipt no., date | `payment:RCPT-…` | `money:<PURPOSE>@v` | none |
| FinanceAgent | required vs provided from `money_facts.json`, gap, `CONFIRMED / PENDING / INSUFFICIENT` | the finance record incl. `gap`, `monthly_amount`, `policy_version` | `finance:FIN-…` | `money:BLOCKED_ACCOUNT_STUDY@v` | none |
| DeadlineManagerAgent | `build_cascade` from `PROFILES` (`PROFILE_VERSION`) | final deadline, stage, route, APS, typed items with due dates | `cascade:<final>@<profile v>` | `deadline:<type>` per item | none |
| UniAssistAgent | submit / decision (no fee ⇒ NEEDS_INPUT; formal rejection ⇒ BLOCKED, no voice) | ua id, status, submitted_at, expected weeks / decision detail | `submission:UA-…` | `programme:<id>` | none |
| UniversityPortalAgent | submit / decision | submission id, portal, status / decision, conditions | `submission:…` / `decision:…` | `programme:<id>` | **admitted** — only on a decision receipt |
| VPDPreparationAgent | required? → submit | vpd id, status, route, note | `vpd:VPD-…` | `programme:<id>` | none |
| TravelAgent | itinerary from visa + semester | itinerary (flights, temp stay, notes) + facts (semester start, origin, destination) | `itinerary:<o>-<d>-<sem>` | — | none |
| EnrolmentAgent | three gates (admission letter, fee, M10) → matriculation | matriculation no., semester, IT accounts, enrolled_at | `enrolment:<matr>` | — | **enrolled** |
| CourseRegistrationAgent | course list for field | courses with exam ids + count | `courses:<matr>:<sem>` | — | none |
| OrientationAgent | schedule for university | sessions + count | `orientation:<uni>` | — | none |
| StudentServicesAgent | service list + SSO | services + count | `services:<uni>` | — | none |
| PrivacyGDPRAgent | consent categories, retention | action, categories, retention_until (the consent record only — never an erasure claim) | `consent:<user>` | — | none |

Common to all twelve: the floor result — `success`, `status`, `data` keys, `next_events` — is the same with or without a voice; the narration is added under `data["narration"]` and a short `[voice=… conf=…]` tail on the summary. An agent **error** (a failed payment simulation, a blocked uni-assist) is not a receipt and gets no voice; a floor **verdict** that is not a success (`INSUFFICIENT` funding) *is* narrated — that is exactly when the student needs the plain words.

## 3. What the voice sees and what comes back

Payload to the model (rule 3 — only what the task needs):

```json
{"mode": "finance", "hint": "a funding-proof check (required vs provided, gap, monthly amount) …",
 "state": "FINANCING", "today": null,
 "receipt": {"id": "finance:FIN-0A2F23", "finance_case_id": "FIN-0A2F23", "type": "BLOCKED_ACCOUNT",
             "amount_required": 11904.0, "amount_provided": 5000.0, "monthly_amount": 992.0, "status": "INSUFFICIENT", "gap": 6904.0, …},
 "facts": {}, "citable_ids": ["finance:FIN-0A2F23", "money:BLOCKED_ACCOUNT_STUDY@2026.09.1"]}
```

Receipts are flattened and capped (`MAX_RECEIPT` 4000 chars, 40 list items); nested blobs never reach the prompt.

The block attached to the agent result and (via the service) to the case:

```
narration = {mode, receipt_id, explanation, explanation_status, explanation_cites, notes[NARRATION_NOTE],
             reader, confidence, needs_human, reason, uncited, provenance{model, prompt_version, …}, prompt_version,
             advisory: True, confirmed: False}
```

`explanation_status` values: `ok` · `none` (model unavailable / nothing said) · `unverified*` (cited nothing it was shown — text kept, flagged) · `rejected:states_number_not_in_input` · `rejected:directs_student_to_act` · `rejected:asserts_outcome_not_in_state` · `rejected:promises_outcome` · `rejected:asserts_other_state` · `rejected:states_date_not_in_input` · `rejected:estimates_duration`. A rejection **withholds the text** and keeps the status, so a reviewer can see what the model tried to say by re-running it, but the student never does.

Identifiers are handled whole: `RCPT-3A30BC12`, `EX-7CC91`, `FIN-0A2F23` are scrubbed from both the receipt and the voice before the number scan, so the hex inside an id can neither be "invented" by the voice nor license an unrelated "30 EUR".

## 4. Through the spine

- **`_run` adds `state` and `narrate`** to every agent payload (agents that do not narrate ignore both). `narrate` is `False` when `NANSEN_NARRATE=0` in the environment or `service.narrate = False` — a process-wide kill switch that silences all twelve without touching a decision.
- **`_apply` copies the voice's provenance into the event `basis`** (`basis.narration = {mode, receipt_id, reader, confidence, needs_human, explanation_status, cited, uncited, prompt_version}`) whenever the transient output carries an advisory narration — **never the text**. Ledger lines stay auditable and short.
- **Where the text lives:** in the transient output (what the API call returns) and, for the three chairs whose services copy the whole agent record onto the case, in a sibling `voice` record: `payments.voice`, `finance.voice`, `travel.voice`. The receipt lists themselves stay receipt lists (`payments.executed[-1]` has no narration key), so R-COVER / R-LEDGER counting is untouched. Consent, enrolment, submission and deadline records never receive the text.
- **R-AI-ADVISORY, new clause:** a `*.voice` record is advisory text with a receipt — it proposes nothing, so nothing may ever land from it: it cannot be marked `confirmed` (by anyone, owner included), and its `explanation` text may not appear as a value anywhere else on the case. Both are `SpineRejected` at the gate.
- **No new lifecycle rows, no new events.** The voice rides on the existing `payment.confirmed`, `finance.confirmed|pending`, `deadlines.cascaded`, `uniassist.*`, `portal.*`, `admission.decided`, `vpd.submitted`, `travel.planned`, `enrolment.completed`, `courses.registered`, `orientation.planned`, `services.linked`, `privacy.consent_updated`.

## 5. What the AI can never do here (the atlas non-negotiables, kept)

- Decide, change, retry, reverse or delay a **payment**; change an **amount** (they come from `money_facts.json` v2026.09.1 and are quoted by id).
- Move or add a **deadline** (the cascade profile is versioned data; `deadline:<type>` ids are citable, not editable).
- **Submit** anything to uni-assist or a portal, or read a decision into the case — decisions arrive through `record_ua_decision` / `record_portal_decision` as before.
- Judge **funding sufficiency** — the arithmetic is the floor's; the narrator may repeat `gap` but not interpret it into a visa promise.
- Grant, widen or narrow **consent**; claim an **erasure** (the outcome veto list includes `erased`/`deleted`).
- Issue or alter a **matriculation number**; register a course; book a flight.
- See the **case** (only the receipt), cite an id it was not shown, or act without provenance.

## 6. Graceful degrade

`NullReader` (no `NANSEN_LLM_URL`, or `NANSEN_READER=none`) ⇒ `reader: "none"`, `explanation: ""`, `explanation_status: "none"`, the basis still records that no voice ran. `NANSEN_READER=stub` ⇒ the stub's default dict (JSON) — useful for smoke tests, will usually be withheld by the vetoes since it quotes nothing. A model timeout is `FAILED_RETRYABLE` inside the harness and becomes the same `none` block; the payment is still paid, the cascade still built.

## 7. Known limits → FOLLOW_UP F-19

- The vetoes are regex leashes, not understanding: a paraphrased directive ("it would be wise to settle the semester fee") passes; a number written in words ("thirty euros") passes. Real model runs should be sampled by staff — `needs_human` and `unverified` are the queue.
- Single-digit counts are checked only when followed by a unit/plural noun; "step 3" style ordinals are not vetoed.
- `payments.voice` holds only the *latest* payment's voice (one record, overwritten per execution); older voices survive in the transient outputs and ledger basis, not on the case.
- Travel's `semester_start` still comes from the caller payload (F-18) — the voice can quote it only when the caller supplied it.
