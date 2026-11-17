# DocumentVaultAgent — README (Build 4.1, harnessed)

| | |
|---|---|
| Module | `nansen/agents/documents.py` |
| Harness task | `document.read` |
| Chair type | reads (intake) |
| Full documentation | [`docs/harness/agents/DocumentVaultAgent.md`](../../docs/harness/agents/DocumentVaultAgent.md) |
| Tests | `tests/test_harness_vault.py (23)` |
| Demo | `python3 -m demo.demo_harness_vault` |

## The three layers

1. **Robot floor** (deterministic, always runs, free) — required/known type, checksum, `content` present when the key exists → BLOCK/WARN; statuses UPLOADED | HOLD | SUPERSEDED.
2. **AI eyes** (advisory: suggestion + confidence + needs-human flag) — detected type, holder name, issue date, language, page count → `reading.proposed` (never the record); R-AI-ADVISORY: only the owning student confirms, write-once. Model unavailable / garbage / outage ⇒ floor result, nothing lost.
3. **Human** — student confirms each reading; HOLD when the model disagrees with the declared label above threshold.

## What the AI can never do here

- Clear a floor BLOCK (kernel rule 3).
- Write to the case record, the ledger, approvals, or policy facts — it returns proposals; the spine's `R-AI-ADVISORY` invariant rejects any actor copying a proposed value onto the record without the owner's confirmation.
- Act without provenance: every reading carries `reader`, `model`, `prompt_version`, `confidence`, `at`.

## Ledger

`documents.collected|partial` basis `{reader, confidence, needs_human, blocking, prompt_version}`.

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_vault.py
NANSEN_READER=stub python3 -m demo.demo_harness_vault     # stub clerk; NANSEN_READER=none → floor only
```

Configure a real model with `NANSEN_LLM_URL`, `NANSEN_LLM_KEY`, `NANSEN_LLM_MODEL` (see `nansen/harness/readers.py`). The harness imports nothing from the spine.
