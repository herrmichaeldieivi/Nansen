# CaseManagerAgent — README (Build 4.8, harnessed)

| | |
|---|---|
| Module | `nansen/agents/platform.py` |
| Harness task | `case.explain` (mode `transition`) |
| Chair type | explains (read-only voice over a deterministic state machine) |
| Full documentation | [`docs/harness/agents/CaseExplain.md`](../../docs/harness/agents/CaseExplain.md) (shared page) |
| Tests | `tests/test_harness_case.py` (transition ×5 + spine) |
| Demo | `python3 -m demo.demo_harness_case` |

## The three layers

1. **Robot floor** — `lifecycle.step(event, state, payload, facts)` decides **moved / held / paused / observed** exactly as before (the spine's `CaseStore.apply` uses the same function; it never calls the model). Floor findings `CASE_PAUSED_MISSING_FACTS`, `CASE_EVENT_OUT_OF_ORDER`.
2. **AI voice** (advisory, opt-in with `explain=True`) — explains what the event did or did not do, why, what the student must provide (only the listed missing facts) and who acts next; cites `transition:<event>-><to>` and state ids. Same four vetoes as TrackingAgent. Cannot unpause, cannot move.
3. **Human** — uses `PlatformService.explain_transition` / `POST /case/{id}/what-if` as a dry run before acting.

## What the AI can never do here

- Move a state, emit an event, add a required fact, clear a floor finding, or write to the case, ledger, approvals or policy facts.
- Say the case is somewhere it is not; claim an outcome (admitted / granted / enrolled / rejected) the state does not hold; state a date it was not given; estimate a duration or processing time.
- See the ledger, approvals, or other students; cite an id it was not shown.
- Act without provenance: reader, model, prompt version, confidence, at — recorded on the `case.explained` ledger line.

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_case.py -k transition
```
