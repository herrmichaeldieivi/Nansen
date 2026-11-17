# TranslatorAgent — README (Build 4.3, harnessed)

| | |
|---|---|
| Module | `nansen/agents/documents.py` |
| Harness task | `translation.check` |
| Chair type | reads (pair verification) |
| Full documentation | [`docs/harness/agents/TranslatorAgent.md`](../../docs/harness/agents/TranslatorAgent.md) |
| Tests | `tests/test_harness_translator.py (21)` |
| Demo | `python3 -m demo.demo_harness_translator` |

## The three layers

1. **Robot floor** (deterministic, always runs, free) — DISPATCH mode (no `translations` payload → Build-3 behaviour, no model call) / VERIFY mode: TRANSLATION_EMPTY, _WRONG_LANGUAGE, _NUMBER_MISMATCH (digit-run multiset) BLOCK; _UNCERTIFIED, _PARTIAL WARN.
2. **AI eyes** (advisory: suggestion + confidence + needs-human flag) — TRANSLATION_OMISSION, _NAME_MISMATCH, _WRONG_LANGUAGE BLOCK; _NAME_VARIANT INFO — on the source/translation pair. Model unavailable / garbage / outage ⇒ floor result, nothing lost.
3. **Human** — a REJECTED pair is Failure C → `translation.rejected` on the ledger, case does not advance; a human re-dispatches.

## What the AI can never do here

- Clear a floor BLOCK (kernel rule 3).
- Write to the case record, the ledger, approvals, or policy facts — it returns proposals; the spine's `R-AI-ADVISORY` invariant rejects any actor copying a proposed value onto the record without the owner's confirmation.
- Act without provenance: every reading carries `reader`, `model`, `prompt_version`, `confidence`, `at`.

## Ledger

`translation.done|rejected` basis `{mode, reader, confidence, needs_human, blocking, prompt_version}`.

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_translator.py
NANSEN_READER=stub python3 -m demo.demo_harness_translator     # stub clerk; NANSEN_READER=none → floor only
```

Configure a real model with `NANSEN_LLM_URL`, `NANSEN_LLM_KEY`, `NANSEN_LLM_MODEL` (see `nansen/harness/readers.py`). The harness imports nothing from the spine.
