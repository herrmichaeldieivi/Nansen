# Build 4.11 — InsuranceAgent (`form.read` · mode `insurance`) and LanguageAgent (`language.explain`)

> **Insurance:** the clerk reads the insurer's letter; the rulebook says what enrolment accepts; the student confirms.
> **Language:** the ladder decides the status; the counsellor only says what it means — and may name only accepted certificates.

Two chairs the atlas had parked as "deterministic; maybe later". 4.10 built the leash they needed
(`form_read.py`, `confirm_form_reading`, the R-AI-ADVISORY form clause), so both now ride it with no
new kernel machinery. Prompt version `2026.09.11`. Data: `form_rules.json` **v2026.09.1** (+ `insurance.*`
rows) and NEW `language_rules.json` v2026.09.0. `policy_versions()` now has 8 keys.

---

## 1. InsuranceAgent — a *reads* chair

### Rulebook rows (`rule:insurance.<key>@2026.09.1`)

| key | value | source | illustrative |
|---|---|---|---|
| `enrolment_accepted_types` | `STATUTORY`, `PRIVATE_WITH_EXEMPTION` | § 5 / § 8 SGB V; university enrolment rules | no |
| `statutory_age_limit` | 30 years | § 5 Abs. 1 Nr. 9 SGB V | no |
| `private_needs_exemption` | true | § 8 Abs. 1 Nr. 5 SGB V | no |
| `m10_notification` | SKV-Meldeverfahren (electronic; sender number) | § 199a SGB V | no |
| `cover_from` | entry / semester start, no gap | mission checklists, enrolment practice | **yes** |

### Floor — on the student's **declared** policy

| code | severity | rests on |
|---|---|---|
| `INSURANCE_TYPE_NOT_ACCEPTED` | **BLOCK** | declared type (TRAVEL, or PRIVATE without exemption) not in `enrolment_accepted_types` |
| `INSURANCE_PRIVATE_NO_EXEMPTION` | WARN | `private_needs_exemption` |
| `INSURANCE_AGE_LIMIT` | WARN | age at semester start (or today) ≥ `statutory_age_limit` while declaring STATUTORY |
| `INSURANCE_COVER_GAP` | WARN | declared `start_date` after arrival / semester start (`cover_from`) |
| `FORM_NAME_MISMATCH` | **BLOCK** | declared insured person ≠ applicant |

`record_insurance` (the legacy act that writes the M10) **refuses while a review has blocking issues**, unless `human_override="staff:…"` is given — and that name is written into the ledger basis.

### Eyes — `fields` from the letter

`insurer, insured_name, insured_birthdate, policy_number, insurance_type (STATUTORY | PRIVATE | TRAVEL | UNKNOWN), start_date, end_date, skv_reference, university_named, monthly_premium, currency, exemption_certificate`. AI findings: `FORM_NAME_MISMATCH` (BLOCK, threshold-gated → WARN + `needs_human` below 0.75), `INSURANCE_TYPE_MISMATCH` (WARN — letter shows a different type than declared), `INSURANCE_NO_M10_REFERENCE` (WARN), `INSURANCE_COVER_GAP` (WARN), `FORM_ILLEGIBLE`.

Receipt: `insurance.reading` (`proposed[*].fields`, `confidence`, `reader`, `prompt_version`, `confirmed: False`). Declared facts + `blocking` + `enrolment_ready` go to `insurance.declared`.

### Signature

`confirm_form_reading(case_id, "insurance", actor, accept)` — accepted fields land **on the insurance section itself** (`insurance.policy_number`, `insurance.insurer`, …). Owner-only, write-once, `supersedes` history on re-read. R-AI-ADVISORY's form clause now lists `insurance.reading` with the record = the insurance section minus the reading.

### What the model never does here
Produce, guess or set the **M10 receipt** (it is what the insurer's notification returns); accept a policy for enrolment; pay a premium; clear a floor BLOCK; quote a limit or fee not in the rows.

---

## 2. LanguageAgent — an *explains* chair

### Rulebook rows (`lang:<key>@2026.09.0`, `language_rules.json`)

| key | value | illustrative |
|---|---|---|
| `cefr.ladder` | NONE 0 … C2 6 | no |
| `threshold.GERMAN` / `threshold.ENGLISH` | B2 (default when the catalogue row is silent) | yes |
| `accepted.GERMAN` | TestDaF 4x4, DSH-2 | no |
| `accepted.ENGLISH` | IELTS 6.5, TOEFL 88 | yes |
| `known_certificates` | TestDaF, DSH, Goethe, telc, ÖSD, DSD, IELTS, TOEFL, Cambridge, PTE, Duolingo | — (veto list) |
| `prep_weeks_per_level` | 12 | yes |
| `booking_lead_weeks` | 12 | yes |

### Floor (unchanged decision, now table-driven)
`READY` (certificate declared) · `CONDITIONAL` (level ≥ threshold, no certificate) · `PREPARATION_NEEDED` (gap × `prep_weeks_per_level`). The catalogue row's `language_cert_required` / `language_level_required` win over the defaults. Output gains `threshold`, `gap_levels`, `rules_cited`, `rules_version`. Legacy keys and the `test_agents.py` pins are untouched; a call without a `programme_id` never touches the model.

### Eyes — explanation only
Shown: the engine result (status, level, test, threshold, accepted list, gap, prep weeks, booking lead, deadline), programme facts, the rule rows, `citable_ids` (rule ids + `programme:<id>`). May raise `LANGUAGE_NOTE` (INFO) and `LANGUAGE_CERT_NOT_ON_LIST` comes from the floor when the declared certificate is not on the accepted list.

### Voice leash

| status | trigger |
|---|---|
| `rejected:names_unaccepted_certificate` | any `known_certificates` family mentioned (word-bounded) that is not on the accepted list — "an IELTS would also help" for a German-taught programme |
| `rejected:names_other_status` | mentions READY / CONDITIONAL / PREPARATION NEEDED other than the engine's |
| `rejected:claims_requirement_met` | "requirement is met / fulfilled / satisfied" while status ≠ READY |
| `rejected:estimates_duration` | any duration except the planning numbers it was given (prep weeks, booking lead) |
| `rejected:states_date_not_in_input` · `claims_outcome` | 4.8 case vetoes |
| `unverified*` | no rule id / programme id cited, or an invented id stripped |

Recorded on `language` (`explanation`, `explanation_status`, `explanation_cites`, `reading`) — advisory text only; `language.status` is the floor's. Ledger basis: `{engine: "language-rules", rules_version, cited[], reader, confidence, needs_human, explanation_status, prompt_version}`.

---

## 3. Service surface

| call | event | writes |
|---|---|---|
| `PostAdmissionService.insurance_review(case_id, documents, policy, today)` | `insurance.reviewed` | `insurance.declared`, `insurance.reading` |
| `PostAdmissionService.record_insurance(case_id, provider, policy_number, human_override="")` | `insurance.confirmed` | legacy `provider / policy_start / m10_receipt` (refuses on `blocking`) |
| `*.confirm_form_reading(case_id, "insurance", actor, accept)` | `insurance.reading_confirmed` | accepted fields on `insurance.*`; reading `confirmed` |
| `EligibilityService.check_language(case_id)` | `language.assessed` | `language.{status, required, plan, threshold, rules_version, explanation*, reading}` |

## 4. Limits (honest list) → FOLLOW_UP F-18
* `cover_from`, the ENGLISH threshold/accepted defaults and both planning rows are **illustrative**; calibrate against programme pages and the insurers' current sheets (data, not code).
* The insurance floor measures **declared** facts; the letter's type is only cross-checked by the AI (`INSURANCE_TYPE_MISMATCH`).
* The case has no `semester_start` on `programmes.selected` and no `arrival_date` on the itinerary yet, so `INSURANCE_COVER_GAP` fires only when a caller supplies them; `INSURANCE_AGE_LIMIT` falls back to `today`.
* Certificate veto is a family list: a certificate family not in `known_certificates` slips through.
* `language.reading` is advisory text with no confirmation step (nothing lands from it), so it is deliberately **not** under the R-AI-ADVISORY form clause.
