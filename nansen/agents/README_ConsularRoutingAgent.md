# ConsularRoutingAgent — README (Build 4.7, harnessed)

| | |
|---|---|
| Module | `nansen/agents/pre_arrival.py` |
| Harness task | `visa.dossier` (mode `mission`) |
| Chair type | explains |
| Full documentation | [`docs/harness/agents/VisaAgent.md`](../../docs/harness/agents/VisaAgent.md) (shared page) |
| Tests | `tests/test_harness_visa.py` (mission ×5 + spine) |
| Demo | `python3 -m demo.demo_harness_visa` |

## The three layers

1. **Robot floor** — `consular_missions.json` entry by residence country (fallback otherwise; Syria exception with `accepts[]`). Entry id `consular:<Residence>`, table version recorded. Floor findings `MISSION_NOT_IN_TABLE` WARN, `MISSION_EXCEPTION_CASE` INFO.
2. **AI voice** (advisory) — ≤120 words: where this student applies and why, what to book first, confirm jurisdiction; must cite the entry id (rule 7). Naming any *other* mission in the table — full name, "Embassy New Delhi", or bare city — ⇒ `rejected:names_other_mission`. Model unavailable ⇒ table only.
3. **Human** — the mission lands on the case; booking still requires the VISA signature.

## What the AI can never do here

- Clear a floor BLOCK; book or submit (VISA gate, human signature); choose the mission; state a money amount, fee or deadline that is not in `money_facts.json`.
- Write to the case record, the ledger, approvals, or policy facts — it returns proposals; `R-AI-ADVISORY` rejects any actor copying a proposed value onto the record without the owner's confirmation.
- Act without provenance: reader, model, prompt version, confidence, at.

## Ledger

`consulate.routed` basis `{engine: consular-table, entry_id, consular_version, reader, confidence, needs_human, explanation_status, cited, prompt_version}`; case `visa.mission_entry`, `visa.mission_explanation(_status)`.

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_visa.py -k mission
```
