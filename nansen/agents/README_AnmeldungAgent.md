# AnmeldungAgent — README (Build 4.10, harnessed)

| | |
|---|---|
| Module | `nansen/agents/arrival.py` |
| Harness task | `form.read` (mode `anmeldung`) |
| Chair type | reads |
| Rules | `nansen/data/form_rules.json` v2026.09.0 (`anmeldung.*`: 14-day deadline § 17 BMG, documents to bring (illustrative)) |
| Full documentation | [`docs/harness/agents/FormRead.md`](../../docs/harness/agents/FormRead.md) |
| Tests | `tests/test_harness_forms.py` (19, shared by the three form chairs) |
| Demo | `PYTHONPATH=. python3 demo/demo_harness_forms.py` |

## The three layers

1. **Robot floor (the ruler)** — `prefill` builds the Anmeldung draft from **confirmed case facts only** (no model): name, birthdate, nationality, secured address, landlord, move-in; `deadline = move_in + 14 days`, `bring[]` from the rule table, `missing_fields[]`; `ANMELDUNG_DEADLINE_PASSED` when late. `review` blocks `FORM_MISSING` when nothing was uploaded and lists deterministic `mismatches[]` between what the AI read and the case facts.
2. **AI eyes + voice** (advisory) — reads the uploaded text into a bounded `fields` dict (≤ 40 keys), flags `FORM_FIELD_MISMATCH` (WARN), `FORM_NAME_MISMATCH` (BLOCK, threshold-gated), and explains in ≤ 120 plain words. Everything lands as a **receipt** (`residence.anmeldung_reading`, `confirmed: False`). An AI BLOCK below the 0.75 threshold becomes WARN + `needs_human`; an id the model was not shown is stripped into `uncited[]`; an explanation that tells the student to sign / pay / register / submit, quotes an amount or date not in the inputs, or estimates a duration that is not a rule value is withheld. Model unavailable ⇒ floor only, `reader: "none"`.
3. **Human** — the owning student confirms field by field: `confirm_form_reading(case_id, "anmeldung", actor, accept)`. Only then do values reach `residence.anmeldung`. Write-once; R-AI-ADVISORY in the spine rejects any other path (service, staff, agent).

## What the AI can never do here

- Register, book, or submit anything; replace the certificate number / date the Bürgeramt issued; alter a confirmed case fact (a mismatch is a WARN for the student, not a correction).
- Turn `prefill` into a guess: a missing fact stays missing (`needs_input`), it is never filled in by the model.
- Quote a limit, fee or deadline that is not a row in `form_rules.json`; cite a rule id it was not shown.
- Set a fact on the record, confirm its own reading, or undo a confirmation. Act without provenance (`reader`, `prompt_version`, `confidence`, `rules_version` in the ledger `basis`).

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_forms.py -k "anmeldung"
NANSEN_READER=stub PYTHONPATH=. python3 demo/demo_harness_forms.py
```
