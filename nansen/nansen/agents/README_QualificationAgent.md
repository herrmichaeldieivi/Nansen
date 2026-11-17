# QualificationAgent — README (Build 4.4, harnessed)

| | |
|---|---|
| Module | `nansen/agents/pre_application.py` |
| Harness task | `qualification.read` |
| Chair type | reads + explains |
| Full documentation | [`docs/harness/agents/QualificationAgent.md`](../../docs/harness/agents/QualificationAgent.md) |
| Tests | `tests/test_harness_qualification.py (19)` |
| Demo | `python3 -m demo.demo_harness_qualification` |

## The three layers

1. **Robot floor** (deterministic, always runs, free) — rules engine over `anabin_rules.json` (versioned): country + title match → country-only fallback → GPA downgrade → unknown blocks. **Only** source of `hzb_category` / `pathway` / `aps_required`. Findings RULE_MATCHED_BY_COUNTRY_ONLY WARN, RULE_ILLUSTRATIVE INFO.
2. **AI eyes** (advisory: suggestion + confidence + needs-human flag) — reads certificate text (grade/stream/year as printed → proposals; DECLARED_VS_PRINTED WARN) and writes a ≤120-word explanation that must cite rule ids it was shown (kernel rule 7); agent veto empties any explanation naming another category. Model unavailable / garbage / outage ⇒ floor result, nothing lost.
3. **Human** — student sees the explanation only when `explanation_status == ok`; `unverified*` / `rejected*` go to staff; ROUTE stays a human-approved gate bound to `anabin_rules`.

## What the AI can never do here

- Clear a floor BLOCK (kernel rule 3).
- Write to the case record, the ledger, approvals, or policy facts — it returns proposals; the spine's `R-AI-ADVISORY` invariant rejects any actor copying a proposed value onto the record without the owner's confirmation.
- Act without provenance: every reading carries `reader`, `model`, `prompt_version`, `confidence`, `at`.

## Ledger

`qualification.done` basis `{engine, rule_id, rules_version, reader, confidence, needs_human, explanation_status, cited, prompt_version}`; raw text not stored.

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_qualification.py
NANSEN_READER=stub python3 -m demo.demo_harness_qualification     # stub clerk; NANSEN_READER=none → floor only
```

Configure a real model with `NANSEN_LLM_URL`, `NANSEN_LLM_KEY`, `NANSEN_LLM_MODEL` (see `nansen/harness/readers.py`). The harness imports nothing from the spine.
