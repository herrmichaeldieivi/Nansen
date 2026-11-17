# VisaAgent — README (Build 4.7, harnessed)

| | |
|---|---|
| Module | `nansen/agents/pre_arrival.py` |
| Harness task | `visa.dossier` (mode `dossier`) |
| Chair type | reads + explains |
| Full documentation | [`docs/harness/agents/VisaAgent.md`](../../docs/harness/agents/VisaAgent.md) |
| Tests | `tests/test_harness_visa.py (21, shared with ConsularRoutingAgent)` |
| Demo | `python3 -m demo.demo_harness_visa` |

## The three layers

1. **Robot floor** — the checklist (`Passport, AdmissionLetter, BlockedAccountProof, HealthInsurance, BiometricPhotos, VisaForms, CV_Motivation` + APS when required) decides what is missing; missing ⇒ `DOSSIER_ITEM_MISSING` (BLOCK on submit). Money facts from `money_facts.json` by id. The **VISA approval gate** (human signature, bound to `money_facts` + `consular` versions) decides whether anything is booked or submitted.
2. **AI eyes + voice** (advisory) — reads each uploaded visa document (proposals: type, holder, issuer, date), flags `DOSSIER_ITEM_MISMATCH` / `_EXPIRY_RISK` / `_AMOUNT_BELOW_FACT` (WARN) and `_NAME_MISMATCH` (BLOCK), explains what to fix quoting the facts verbatim. An amount not in the facts ⇒ explanation emptied. An AI BLOCK at threshold stops a submit for a human look — even a signed one (`visa.submit_blocked` on the ledger). Below threshold ⇒ WARN + needs_human (rule 3b). Model unavailable ⇒ checklist only.
3. **Human** — signs VISA approvals; fixes the file and asks again after a block. `visa_review()` lets the student see gaps before booking, free.

## What the AI can never do here

- Clear a floor BLOCK; book or submit (VISA gate, human signature); choose the mission; state a money amount, fee or deadline that is not in `money_facts.json`.
- Write to the case record, the ledger, approvals, or policy facts — it returns proposals; `R-AI-ADVISORY` rejects any actor copying a proposed value onto the record without the owner's confirmation.
- Act without provenance: reader, model, prompt version, confidence, at.

## Ledger

`visa.reviewed` / `visa.appointment_booked` / `visa.submitted` / `visa.submit_blocked` basis `{engine: visa-checklist, checklist_version, missing, reader, confidence, needs_human, ai_blocking, explanation_status, cited, money_facts, prompt_version}`.

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_visa.py
NANSEN_READER=stub python3 -m demo.demo_harness_visa
```
