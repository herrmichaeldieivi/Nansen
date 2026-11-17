# ResidencePermitAgent — README (Build 4.10, harnessed)

| | |
|---|---|
| Module | `nansen/agents/arrival.py` |
| Harness task | `form.read` (mode `permit`) |
| Chair type | reads |
| Rules | `nansen/data/form_rules.json` v2026.09.0 (`permit.*`: § 16b AufenthG, 140 full / 280 half work days, first-issue fee (illustrative), 8-week renewal lead (illustrative)) |
| Full documentation | [`docs/harness/agents/FormRead.md`](../../docs/harness/agents/FormRead.md) |
| Tests | `tests/test_harness_forms.py` (19, shared by the three form chairs) |
| Demo | `PYTHONPATH=. python3 demo/demo_harness_forms.py` |

## The three layers

1. **Robot floor (the ruler)** — on the **declared** permit dates: `PERMIT_RENEWAL_DUE` (`renew_by = valid_until − 8 weeks`, written to `residence.permit` because it is arithmetic on declared facts), `PERMIT_SHORT_VALIDITY` (< 12 months), `PERMIT_APPOINTMENT_AFTER_VISA_EXPIRY` (ask for a Fiktionsbescheinigung).
2. **AI eyes + voice** (advisory) — reads the uploaded text into a bounded `fields` dict (≤ 40 keys), flags `PERMIT_CONDITION_NOTE` (INFO, the Nebenbestimmung **verbatim**), short validity, appointment after visa expiry, `FORM_NAME_MISMATCH` (BLOCK, threshold-gated), and explains in ≤ 120 plain words. Everything lands as a **receipt** (`residence.permit_reading`, `confirmed: False`). An AI BLOCK below the 0.75 threshold becomes WARN + `needs_human`; an id the model was not shown is stripped into `uncited[]`; an explanation that tells the student to sign / pay / register / submit, quotes an amount or date not in the inputs, or estimates a duration that is not a rule value is withheld. Model unavailable ⇒ floor only, `reader: "none"`.
3. **Human** — the owning student confirms field by field: `confirm_form_reading(case_id, "permit", actor, accept)`. Only then do values reach `residence.permit`. Write-once; R-AI-ADVISORY in the spine rejects any other path (service, staff, agent).

## What the AI can never do here

- Apply, book, or issue; set `permit_status`, `valid_years`, `renewal_due` (owned by `apply`/`issue`); paraphrase a condition (quoted verbatim or not at all).
- State the legal basis, work-day allowance or fee from memory — only the rule rows it was shown.
- Quote a limit, fee or deadline that is not a row in `form_rules.json`; cite a rule id it was not shown.
- Set a fact on the record, confirm its own reading, or undo a confirmation. Act without provenance (`reader`, `prompt_version`, `confidence`, `rules_version` in the ledger `basis`).

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_forms.py -k "permit"
NANSEN_READER=stub PYTHONPATH=. python3 demo/demo_harness_forms.py
```
