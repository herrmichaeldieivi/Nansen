# MonitoringAgent — README (Build 4.9, harnessed)

| | |
|---|---|
| Module | `nansen/agents/platform.py` |
| Harness task | `case.anomaly` (mode `watch`) |
| Chair type | watches |
| Full documentation | [`docs/harness/agents/CaseAnomaly.md`](../../docs/harness/agents/CaseAnomaly.md) |
| Tests | `tests/test_harness_anomaly.py` (25, shared with EscalationAgent) |
| Demo | `python3 -m demo.demo_harness_anomaly` |

## The three layers

1. **Robot floor (the clocks)** — legacy SLA flags + `sla_profile.json`: `CASE_SLOW` past the state's median, `CASE_STUCK` past 3× it, `APPROVAL_PENDING_STALE`, `PAYMENT_PREPARED_UNEXECUTED`, `DEADLINE_MISSED`, `AGENT_ERRORS`. Each alert carries its clock id, severity and scope from the profile. These become tickets.
2. **AI eyes + voice** (advisory) — over the same snapshots: `PATTERN_LOOP` / `PATTERN_REGRESSION` / `PATTERN_SILENT` / `ANOMALY_OTHER` as **proposals** (WARN at most, unseen cases dropped, clock codes remapped), plus a ≤120-word digest citing case + SLA ids. Vetoes empty a digest that silences an alert, instructs an action, or names an unseen case. Model unavailable ⇒ clocks only.
3. **Human** — triages proposals: `PlatformService.escalate_anomaly(case_id, index, by)` turns one into a real ticket. Money/submission never from an anomaly.

## What the AI can never do here

- Decide an SLA breach, a missed deadline or a stuck case (the clocks do); silence, downgrade or resolve an alert; open a ticket on its own; touch money or submission scopes (human-only).
- Contact or address the student; instruct anyone to pay, refund, cancel, submit or withdraw; estimate processing times or promise dates.
- Name a case it was not shown; cite an id it was not given; see documents, names, approvals or the ledger.
- Act without provenance: reader, model, prompt version, confidence, recorded on `monitoring.anomaly` / `escalation.opened`.

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_anomaly.py -k watch
NANSEN_READER=stub python3 -m demo.demo_harness_anomaly
```
