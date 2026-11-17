# DocumentQCAgent — README (Build 4.2, harnessed)

| | |
|---|---|
| Module | `nansen/agents/documents.py` |
| Harness task | `document.qc` |
| Chair type | reads (cross-check) |
| Full documentation | [`docs/harness/agents/DocumentQCAgent.md`](../../docs/harness/agents/DocumentQCAgent.md) |
| Tests | `tests/test_harness_qc.py (19)` |
| Demo | `python3 -m demo.demo_harness_qc` |

## The three layers

1. **Robot floor** (deterministic, always runs, free) — NAME_MISMATCH BLOCK (same script) / NAME_SCRIPT_DIFFERS WARN (cross-script) / MISSING_PAGE BLOCK when `pages_seen < pages_expected`.
2. **AI eyes** (advisory: suggestion + confidence + needs-human flag) — NAME_VARIANT, NAME_MISMATCH, GRADE_MISMATCH, DATE_INCONSISTENT, DOCUMENT_TAMPERED; kernel rule 3b: AI BLOCK below threshold → WARN + needs_human; ref-based matching. Model unavailable / garbage / outage ⇒ floor result, nothing lost.
3. **Human** — low-confidence blocks go to a human; QC failures set `failure_code` by what BLOCKED.

## What the AI can never do here

- Clear a floor BLOCK (kernel rule 3).
- Write to the case record, the ledger, approvals, or policy facts — it returns proposals; the spine's `R-AI-ADVISORY` invariant rejects any actor copying a proposed value onto the record without the owner's confirmation.
- Act without provenance: every reading carries `reader`, `model`, `prompt_version`, `confidence`, `at`.

## Ledger

`documents.validated|qc_failed` basis `{reader, confidence, needs_human, blocking, prompt_version}`; `doc.qc_findings` on each item.

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_qc.py
NANSEN_READER=stub python3 -m demo.demo_harness_qc     # stub clerk; NANSEN_READER=none → floor only
```

Configure a real model with `NANSEN_LLM_URL`, `NANSEN_LLM_KEY`, `NANSEN_LLM_MODEL` (see `nansen/harness/readers.py`). The harness imports nothing from the spine.
