# HousingAgent — README (Build 4.10, harnessed)

| | |
|---|---|
| Module | `nansen/agents/pre_arrival.py` |
| Harness task | `form.read` (mode `lease`) |
| Chair type | reads |
| Rules | `nansen/data/form_rules.json` v2026.09.0 (`lease.*`: deposit cap § 551 BGB, tenant notice § 573c BGB, Anmeldung clause § 19 BMG, scam signals (illustrative)) |
| Full documentation | [`docs/harness/agents/FormRead.md`](../../docs/harness/agents/FormRead.md) |
| Tests | `tests/test_harness_forms.py` (19, shared by the three form chairs) |
| Demo | `PYTHONPATH=. python3 demo/demo_harness_forms.py` |

## The three layers

1. **Robot floor (the ruler)** — on the student's **declared** lease facts: `LEASE_DEPOSIT_EXCEEDS_CAP` (deposit > 3 × cold rent), `LEASE_NOTICE_EXCEEDS_LAW` (> 3 months), `LEASE_NO_ANMELDUNG_CLAUSE` (**BLOCK**), `LEASE_TERM_ENDS_EARLY`, `LEASE_TENANT_NAME_MISMATCH` (**BLOCK**). Each message names its rule id. `secure` refuses while anything blocks, unless a named human overrides (recorded).
2. **AI eyes + voice** (advisory) — reads the uploaded text into a bounded `fields` dict (≤ 40 keys), flags `LEASE_SCAM_SIGNAL`, a different tenant, a missing Anmeldung clause, illegible pages, and explains in ≤ 120 plain words. Everything lands as a **receipt** (`housing.lease_reading`, `confirmed: False`). An AI BLOCK below the 0.75 threshold becomes WARN + `needs_human`; an id the model was not shown is stripped into `uncited[]`; an explanation that tells the student to sign / pay / register / submit, quotes an amount or date not in the inputs, or estimates a duration that is not a rule value is withheld. Model unavailable ⇒ floor only, `reader: "none"`.
3. **Human** — the owning student confirms field by field: `confirm_form_reading(case_id, "lease", actor, accept)`. Only then do values reach `housing.lease`. Write-once; R-AI-ADVISORY in the spine rejects any other path (service, staff, agent).

## What the AI can never do here

- Sign, pay, transfer a deposit, accept an offer, or mark housing **secured** — `secure` is the student's declared act and the SECURED decision never depends on the model.
- Clear a floor BLOCK; decide that a contract is a scam (it may only raise a WARN signal).
- Quote a limit, fee or deadline that is not a row in `form_rules.json`; cite a rule id it was not shown.
- Set a fact on the record, confirm its own reading, or undo a confirmation. Act without provenance (`reader`, `prompt_version`, `confidence`, `rules_version` in the ledger `basis`).

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_forms.py -k "lease or secure or voice or owner or spine"
NANSEN_READER=stub PYTHONPATH=. python3 demo/demo_harness_forms.py
```
