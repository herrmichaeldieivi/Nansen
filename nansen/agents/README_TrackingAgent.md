# TrackingAgent — README (Build 4.8, harnessed)

| | |
|---|---|
| Module | `nansen/agents/application.py` |
| Harness task | `case.explain` (mode `status`) |
| Chair type | explains (read-only) |
| Full documentation | [`docs/harness/agents/CaseExplain.md`](../../docs/harness/agents/CaseExplain.md) |
| Tests | `tests/test_harness_case.py` (31, shared with CaseManagerAgent) |
| Demo | `python3 -m demo.demo_harness_case` |

## The three layers

1. **Robot floor** — `lifecycle.explain_slice(state, facts)`: current state id, the next transition (who acts, evidence, missing facts), alternatives, `lifecycle:<hash>`; deadline findings `CASE_DEADLINE_OVERDUE` WARN / `CASE_DEADLINE_SOON` INFO; `CASE_STALE` WARN after 21 quiet days. The legacy 13-bucket view is kept.
2. **AI voice** (advisory) — ≤120 words: where, what happened last, what happens next and who acts, and the student's question answered *only from the state*. Must cite the state/transition/deadline ids. Vetoes empty it when it names another state, claims an outcome, states an unknown date, or estimates a duration. Model unavailable ⇒ the slice alone.
3. **Human** — reads it. Nothing to confirm: nothing was changed.

## What the AI can never do here

- Move a state, emit an event, add a required fact, clear a floor finding, or write to the case, ledger, approvals or policy facts.
- Say the case is somewhere it is not; claim an outcome (admitted / granted / enrolled / rejected) the state does not hold; state a date it was not given; estimate a duration or processing time.
- See the ledger, approvals, or other students; cite an id it was not shown.
- Act without provenance: reader, model, prompt version, confidence, at — recorded on the `case.explained` ledger line.

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_case.py -k status
NANSEN_READER=stub python3 -m demo.demo_harness_case
```
