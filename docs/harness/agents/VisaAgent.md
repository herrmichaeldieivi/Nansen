# VisaAgent + ConsularRoutingAgent — harnessed (Build 4.7)

**Task:** `visa.dossier` (two modes: `mission`, `dossier`) · **Prompt version:** `2026.09.7` · **Chair types:** ConsularRouting = *explains*; Visa = *reads + explains*

## In one breath

The consular table decides the mission; the checklist engine decides what is missing; the **VISA approval gate** decides whether anything is booked or submitted at all. The AI explains where and why (citing the table entry), reads the uploaded visa documents (proposals), flags mismatches / expiry risks / below-fact amounts / wrong-person documents, and explains what to fix — **quoting money facts verbatim from `money_facts.json` by fact id**. An explanation that states an amount not in the facts is emptied. An AI BLOCK at threshold stops a submit for a human look — even a *signed* one — and is never silently cleared.

## Mode `mission` — ConsularRoutingAgent

**Floor** (unchanged): `consular_missions.json` entry by residence, fallback otherwise; Syria exception (Damascus closed → `accepts[]`). New provenance: `entry_id = consular:<Residence>|fallback`, `consular_version`. Floor findings: `MISSION_NOT_IN_TABLE` WARN, `MISSION_EXCEPTION_CASE` INFO.

**Voice**: sees only `{residence, nationality, entry (id, mission, route, booking, notes, accepts, source, in_table), consular_version}` — not other countries' entries. Citable: `[entry_id]`.

**Veto** `rejected:names_other_mission`: any mission in the table that is not this entry's own mission or on its `accepts` list — matched on full name, short form ("Embassy New Delhi") or bare city — empties the explanation. Compound table cells ("Consulate Mumbai / Embassy New Delhi (by jurisdiction)") are split so each mission is matched on its own.

Case: `visa.mission_entry`, `visa.mission_explanation`, `visa.mission_explanation_status`. Ledger `consulate.routed` basis `{engine: consular-table, entry_id, consular_version, reader, confidence, needs_human, explanation_status, cited, prompt_version}`.

## Mode `dossier` — VisaAgent

**Floor** (unchanged checklist): `CHECKLIST` 7 items + APS when required; `documents_submitted` or a `documents=[{ref,type,content}]` payload drives presence; missing ⇒ `DOSSIER_ITEM_MISSING` (WARN on review/book, BLOCK on submit). New: `action="review"` — dry run, no gate, no state change. Money facts come from `policy.get_money_fact` for `BLOCKED_ACCOUNT_STUDY` and `VISA_FEE`, ids `money:<PURPOSE>@<money_facts version>`.

**Eyes**: per-document extraction (`proposed`: ref, detected_type, holder_name, issuer, issue_date — `confirmed: False`), findings keyed by checklist item: `DOSSIER_ITEM_MISMATCH` WARN, `DOSSIER_EXPIRY_RISK` WARN, `DOSSIER_AMOUNT_BELOW_FACT` WARN, `DOSSIER_NAME_MISMATCH` BLOCK. Kernel rule 3b: an AI BLOCK below threshold becomes WARN + needs_human (does not stop a submit). Citable: checklist item ids + money fact ids.

**Voice**: ≤120 words, what is missing and in what order. Veto `rejected:states_amount_not_in_facts`: every euro amount in the text (`EUR 13.092`, `1.091 €`, `€992`) must equal a fact's `amount` or `monthly` — the model may repeat the facts, never introduce a number.

**Submit rule**: `need` (floor) ⇒ blocked. Else `ai_blocking` non-empty ⇒ blocked with the first block in the summary. Neither can be cleared by the model; both are cleared by a human fixing the file and asking again.

## Service (`PostAdmissionService`)
- `route_consular(case_id)` — as before + provenance.
- `visa_review(case_id, documents, today=None)` — **new**, free: records `visa.dossier_review` + basis, books nothing.
- `visa_book(case_id, date, approver, documents=None, today=None)` — VISA gate unchanged; basis gains dossier provenance.
- `visa_submit(case_id, documents_submitted, approver, documents=None, today=None)` — VISA gate unchanged. If the agent blocks after the human signed, the service records `visa.submit_blocked` (ledger, basis `ai_blocking=[...]`) and returns the error; `visa.status` stays `APPOINTMENT_SCHEDULED`. Recorded, not silent.

Basis for dossier events: `{engine: visa-checklist, checklist_version, missing, reader, confidence, needs_human, ai_blocking, explanation_status, cited, money_facts: [fact ids], prompt_version}`.

## Tests — `tests/test_harness_visa.py` (21)
mission ×5 (floor, fallback, cited, other-mission veto, invented id + input minimisation) · dossier floor ×3 · voice ×4 (read/flag/cite, input minimisation, amount veto, invented ids) · leash ×4 (AI BLOCK stops submit, low-confidence BLOCK→WARN, AI cannot clear a missing item, garbage/outage) · spine ×3 (routing provenance + declined approver books nothing; review free / book / submit basis; **signed submit stopped by AI block, recorded, then fixed**). The spine fixture walks a real case to FINANCING_READY through the services — no white-box seeding.

## Demo
`python3 -m demo.demo_harness_visa`

## Known limits (→ FOLLOW_UP F-14)
- The amount veto is a regex over euro-looking numbers; a number without a currency marker ("about 12 thousand") passes and relies on the prompt.
- `DOSSIER_EXPIRY_RISK` needs `planned_stay_until` in `applicant` to be meaningful; the service does not pass it yet.
- The mission veto is table-driven: a mission that is not in `consular_missions.json` at all (e.g. "Embassy Tehran") is not caught — add the row (data, not code).
- `visa.submit_blocked` is ledger-only (no lifecycle transition), like `translation.rejected`.

## Changelog
- **2026.09.7** — both agents harnessed on `visa.dossier`; `visa_review`; money-fact verbatim veto; signed-submit-blocked recording.
