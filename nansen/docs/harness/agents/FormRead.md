# Build 4.10 — `form.read`: HousingAgent · AnmeldungAgent · ResidencePermitAgent

> **The clerk reads the form aloud. The rulebook says the limits. The student signs.**

Three chairs share one harness task because they do the same job on three different pieces of paper:
a rental contract (Mietvertrag / Wohnungsgeberbestätigung), the registration certificate
(Meldebescheinigung), and the residence-permit letter or card (Aufenthaltstitel /
Fiktionsbescheinigung / Terminbestätigung). In each case the AI **reads** and **proposes**; a
versioned rule table **measures**; the student **confirms**; the spine **refuses** anything else.

Prompt version `2026.09.10` · rules `nansen/data/form_rules.json` v`2026.09.0` · shared plumbing
`nansen/agents/form_read.py`.

---

## 1. Vocabulary, with the metaphors we have been using

| Word | Metaphor | In this build |
|---|---|---|
| **Floor** | The robot on the ground floor who only uses a ruler | Deterministic checks on the *declared* form facts: deposit ≤ 3 × cold rent, notice ≤ 3 months, Anmeldung clause present, deadline = move-in + 14 days, renewal window = expiry − 8 weeks. Always runs, even with no model. |
| **Eyes** | The clerk who reads the paper aloud | The model reads the uploaded text and returns `fields` (a bounded dict, ≤ 40 keys), findings, and a short explanation. |
| **Rulebook** | The laminated card on the desk with the limits | `form_rules.json` — every number the chair may quote (3 months, 14 days, § 16b, 140/280 days, €100, 8 weeks) lives here with its statute and an `illustrative` flag. Rule ids look like `rule:lease.deposit_cap@2026.09.0`. |
| **Receipt** | The sticky note "clerk read this, not yet signed" | `<section>.<kind>_reading` on the case: `proposed[*].fields`, `confidence`, `reader`, `prompt_version`, `confirmed: False`. |
| **Signature** | The student initialling each field | `confirm_form_reading(case_id, kind, actor, accept)` — only then do values land on `housing.lease`, `residence.anmeldung`, `residence.permit`. Write-once. |
| **Leash** | What stops the clerk from doing the student's job | Vetoes on the voice (§4) + R-AI-ADVISORY in the spine (§5). |

---

## 2. What each chair does

### HousingAgent — mode `lease` (`action: "review"`)

Input: `documents` (lease text), `lease` (the student's declared facts: `rent_cold`, `deposit`,
`notice_period_months`, `anmeldung_ok`, `tenant`, `start_date`, `end_date`), case facts (applicant
name, city, semester start).

Floor findings (all cite the rule id in the message):

| code | severity | rule |
|---|---|---|
| `LEASE_DEPOSIT_EXCEEDS_CAP` | WARN | `lease.deposit_cap` (3 × cold rent, § 551 BGB) |
| `LEASE_NOTICE_EXCEEDS_LAW` | WARN | `lease.tenant_notice` (3 months, § 573c BGB) |
| `LEASE_NO_ANMELDUNG_CLAUSE` | **BLOCK** | `lease.anmeldung_confirmation` (§ 19 BMG) — no registration possible from that address |
| `LEASE_TERM_ENDS_EARLY` | WARN | < 6 months after semester start |
| `LEASE_TENANT_NAME_MISMATCH` | **BLOCK** | declared tenant ≠ applicant |

AI findings: `LEASE_SCAM_SIGNAL` (WARN), `LEASE_TENANT_NAME_MISMATCH` (BLOCK — below threshold → WARN + `needs_human`), `LEASE_NO_ANMELDUNG_CLAUSE`, `LEASE_DEPOSIT_EXCEEDS_CAP`, `FORM_ILLEGIBLE`.

Output: `securable` (no floor BLOCK, no confident AI BLOCK), `blocking[]`, `reading`. **`secure` refuses while `blocking` is non-empty** unless `human_override="staff:…"` is given — and that name is written into the ledger basis.

### AnmeldungAgent — modes `prefill` (no model) and `review`

* `prefill`: form draft from **confirmed** case facts only (name, birthdate, nationality, secured
  address, landlord, move-in) + `deadline = move_in + rule:anmeldung.deadline_days` +
  `bring[]` from `rule:anmeldung.documents`. Reports `missing_fields`. Event `anmeldung.prefilled`, basis `source: "case facts"`.
  `ANMELDUNG_DEADLINE_PASSED` (WARN) when `today` is past the deadline.
* `review`: the AI reads the Meldebescheinigung into `fields`; a deterministic cross-check lists
  `mismatches[]` (form value ≠ case fact, case-insensitive). AI findings `FORM_FIELD_MISMATCH` (WARN),
  `FORM_NAME_MISMATCH` (BLOCK, threshold-gated). Floor `FORM_MISSING` (BLOCK) when nothing was uploaded.
  The certificate number the office issued is never replaced by an AI value.

### ResidencePermitAgent — mode `review`

Floor on the **declared** permit dates: `PERMIT_RENEWAL_DUE` (WARN, `renew_by = valid_until − rule:permit.renewal_lead_weeks`), `PERMIT_SHORT_VALIDITY` (WARN, < 12 months), `PERMIT_APPOINTMENT_AFTER_VISA_EXPIRY` (WARN). `renew_by` is written to `residence.permit` because it is arithmetic on declared facts, not an AI reading.

AI: `fields` (holder, legal basis, validity, appointment, fee, `conditions` **verbatim**), `PERMIT_CONDITION_NOTE` (INFO), `FORM_NAME_MISMATCH` (BLOCK, threshold-gated). `permit_status`, `valid_years`, `renewal_due` stay owned by `apply`/`issue`.

---

## 3. What the clerk is shown (payload minimisation)

```
{ mode, today,
  documents: [{ref, declared_type, text[:6000]}],
  facts: {applicant_name | family_name, given_names, birthdate, nationality, address, move_in_date, visa_expiry, declared_lease | declared_permit},
  rules: [{id, key, value, unit, source, text, illustrative}] }
```
No ledger, no approvals, no other cases. `citable = rule ids + document refs`. Anything else the model cites is stripped into `uncited[]` and flips `needs_human`.

---

## 4. The voice leash (`form_voice`)

An explanation is withheld (status recorded, text emptied) when it:

| status | trigger |
|---|---|
| `rejected:directs_student_to_act` | sign / pay / transfer / submit / register now / accept the offer — unless negated or conditional in the 5 words before ("do **not** pay before…") |
| `rejected:states_amount_not_in_input` | a € amount whose digits appear in neither the documents, the declared facts, nor the rule values |
| `rejected:states_date_not_in_input` | a date not in the inputs (4.8 veto) |
| `rejected:estimates_duration` | "within 2 weeks" etc. — **except** durations that are rule values (3 months, 14 days, 8 weeks, 140 days) or literally in the document |
| `rejected:claims_outcome` | "you are enrolled / granted" (4.8 veto) |
| `unverified:does_not_cite_rule` | text kept, but no rule id or doc ref cited |

`explanation_cites[]` records the ids the surviving text rests on.

---

## 5. Spine guard — R-AI-ADVISORY extended

`nansen/core/invariants.py::check_ai_advisory` now covers `housing.lease_reading`,
`residence.anmeldung_reading`, `residence.permit_reading` with the same three clauses as 4.1:

* (a) only the **owning student** may set `confirmed: True`, and `confirmed_by` must be that actor with a timestamp;
* (b) a value the AI had **already proposed** on the case may land on `housing.lease` / `housing.secured` / `residence.anmeldung` / `residence.permit` only in a mutation by the owner with the reading confirmed (the mutation that first records a reading is exempt: declared facts may agree with what the clerk read);
* (c) a confirmed reading is **write-once**; a later re-read must carry the confirmed reading verbatim under `supersedes` (services do this automatically), so history stays in the case and not only in the ledger.

Enforced at `CaseStore.apply` — a service, a staff account or a clever agent cannot get round it.

---

## 6. Provenance (ledger `basis`)

`housing.reviewed` / `anmeldung.reviewed` / `permit.reviewed`:
`{engine: "form-rules", rules_version, reader, confidence, needs_human, ai_blocking[], blocking[], explanation_status, cited[], prompt_version}`
`lease|anmeldung|permit.reading_confirmed`: `{kind, accepted[], corrected[], reader, prompt_version}`
`housing.secured` (after a review): `{engine, lease_review{…}, human_override}`
`anmeldung.prefilled`: `{engine, rules_version, cited[], source: "case facts"}`

---

## 7. Service surface

| call | event | writes |
|---|---|---|
| `PostAdmissionService.housing_review(case_id, documents, lease, today)` | `housing.reviewed` | `housing.lease` (declared + `blocking`, `securable`), `housing.lease_reading` |
| `PostAdmissionService.housing_secure(..., human_override="")` | `housing.secured` | unchanged legacy record; refuses on `blocking` |
| `*.confirm_form_reading(case_id, "lease"|"anmeldung"|"permit", actor, accept)` | `<kind>.reading_confirmed` | accepted fields onto the record; reading `confirmed` |
| `EnrolmentService.anmeldung_prefill(case_id, move_in_date, today)` | `anmeldung.prefilled` | `residence.anmeldung_prefill` |
| `EnrolmentService.anmeldung_review(case_id, documents, today)` | `anmeldung.reviewed` | `residence.anmeldung_reading` |
| `EnrolmentService.permit_review(case_id, documents, permit, today, visa_expiry)` | `permit.reviewed` | `residence.permit_reading`, `residence.permit{valid_from, valid_until, appointment_date, renew_by}` (declared arithmetic) |

Legacy calls (`housing_search`, `anmeldung`, `permit_apply`, `permit_issue`) and their outputs/events are unchanged.

---

## 8. Limits (honest list)

* `lease.scam_signals`, `anmeldung.documents`, `permit.fee_first_issue_eur`, `permit.renewal_lead_weeks` are marked **illustrative** in the table — calibrate against the office's current sheet before go-live (data change, not code). → FOLLOW_UP F-17.
* The floor measures **declared** facts. If the student declares 700 and the contract says 1,400, only the AI (or the human) sees it — that is the point of the reading + `mismatches`, but it is not a guarantee.
* Amount veto works on digits; a model that writes "twelve hundred euros" in words is not caught (same class as F-12/F-13 lexical limits).
* `LEASE_TERM_ENDS_EARLY` needs a semester start on the case; the demo fixture has none, so it is exercised only by unit input.
* No OCR: `documents[*].content` must already be text (4.1's vault provides it).
* `case.visa` has no `expiry` field yet; `permit_review` takes `visa_expiry` as an argument until the visa record grows one.
