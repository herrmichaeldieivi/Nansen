# InsuranceAgent — README (Build 4.11, harnessed)

| | |
|---|---|
| Module | `nansen/agents/pre_arrival.py` |
| Harness task | `form.read` (mode `insurance`)` |
| Chair type | reads |
| Rules | `nansen/data/form_rules.json` v2026.09.1 `insurance.*`: accepted types § 5 / § 8 SGB V, student-rate age limit § 5 SGB V, exemption § 8 SGB V, SKV/M10 notification § 199a SGB V, cover-from (illustrative) |
| Full documentation | [`docs/harness/agents/InsuranceLanguage.md`](../../docs/harness/agents/InsuranceLanguage.md) |
| Tests | `tests/test_harness_forms2.py` (10, shared by the two 4.11 chairs) |
| Demo | `PYTHONPATH=. python3 demo/demo_harness_forms2.py` |

## The three layers

1. **Robot floor** — on the student's **declared** policy: `INSURANCE_TYPE_NOT_ACCEPTED` (**BLOCK** — travel cover, or private cover without an exemption certificate), `INSURANCE_PRIVATE_NO_EXEMPTION`, `INSURANCE_AGE_LIMIT`, `INSURANCE_COVER_GAP`, `FORM_NAME_MISMATCH` (**BLOCK**). Each message names its rule id. `record_insurance` (the M10 act) refuses while anything blocks, unless a named human overrides (recorded).
2. **AI eyes + voice** (advisory) — reads the insurer's letter / Mitgliedsbescheinigung / Befreiungsbescheinigung into a bounded `fields` receipt (`insurance.reading`, `confirmed: False`): insurer, insured name, type, dates, policy number, SKV/M10 reference, premium. Flags a different insured person (BLOCK, threshold-gated), a type that differs from the declared one, a missing notification reference, a cover gap. Voice withheld if it tells the student to pay / sign / submit, quotes an amount or date not in the inputs, or estimates a duration. Model unavailable ⇒ floor only.
3. **Human** — the owning student confirms field by field — `confirm_form_reading(case_id, "insurance", actor, accept)` — and only then do values land on `insurance.*`. Owner-only, write-once, `supersedes` history; R-AI-ADVISORY rejects any other path.

## What the AI can never do here

- Produce, guess or set the **M10 receipt** (it is what the insurer's notification returns); mark a policy accepted for enrolment; pay a premium; clear a floor BLOCK.
- Quote a limit, age, fee or procedure that is not a row in `form_rules.json`.
- Cite an id it was not shown (stripped into `uncited[]`, `needs_human`); act without provenance (`reader`, `prompt_version`, `confidence`, `rules_version` in the ledger `basis`).

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_forms2.py -k "insurance"
NANSEN_READER=stub PYTHONPATH=. python3 demo/demo_harness_forms2.py
```
