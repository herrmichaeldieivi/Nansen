# AdmissionRouteAgent — README (Build 4.5, harnessed)

| | |
|---|---|
| Module | `nansen/agents/pre_application.py` |
| Harness task | `route.explain` |
| Chair type | explains (robot decides; AI narrates) |
| Full documentation | [`docs/harness/agents/AdmissionRouteAgent.md`](../../docs/harness/agents/AdmissionRouteAgent.md) |
| Tests | `tests/test_harness_route.py (18)` |
| Demo | `python3 -m demo.demo_harness_route` |

## The three layers

1. **Robot floor** — the explainable route engine (`nansen/core/route_engine.py`): verdict, application route, procedure, `rule_id`, conditions, supporting documents, first steps. **Only** source of the route. Floor findings `ROUTE_LOW_CONFIDENCE` WARN, `ROUTE_HAS_CONDITIONS` INFO.
2. **AI voice** (advisory) — ≤120-word B1 explanation: why this route and not the alternative, what first, what could change it; must cite the decision `rule_id` (kernel rule 7). Optional findings `ROUTE_CONDITION_UNMET` WARN, `ROUTE_STEP_ORDER` INFO. Recommending another route → `rejected:names_other_route` (text emptied). Model unavailable / garbage / outage ⇒ floor result.
3. **Human** — the explanation is shown only when `explanation_status == ok`. The ROUTE approval gate is unchanged: the student signs the engine's facts, bound to the `anabin_rules` version; drift invalidates.

## What the AI can never do here

- Change route, verdict, procedure, or steps; add a document or condition.
- See or sign the ROUTE approval; write to `route.confirmed`.
- Cite an id it was not shown; act without provenance (reader, model, prompt version, confidence).

## Ledger

`route.proposed` basis `{engine, rule_id, reader, confidence, needs_human, explanation_status, cited, prompt_version}`; `route.proposal` carries the explanation + status; `route.confirmed` carries the engine decision only.

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_route.py
NANSEN_READER=stub python3 -m demo.demo_harness_route     # NANSEN_READER=none → floor only
```
