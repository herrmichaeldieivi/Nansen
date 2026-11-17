# EscalationAgent — README (Build 4.9, harnessed)

| | |
|---|---|
| Module | `nansen/agents/platform.py` |
| Harness task | `case.anomaly` (mode `ticket`) |
| Chair type | watches (drafts; never decides) |
| Full documentation | [`docs/harness/agents/CaseAnomaly.md`](../../docs/harness/agents/CaseAnomaly.md) (shared page) |
| Tests | `tests/test_harness_anomaly.py` (ticket ×9 + spine) |
| Demo | `python3 -m demo.demo_harness_anomaly` |

## The three layers

1. **Robot floor** — the ticket: id, severity (as given by the clock or the human), recipients from `sla_profile.json`, scope, `human_only`, status OPEN. Recorded on the case with a basis. Opens whether or not the model answers.
2. **AI voice** (advisory) — a ≤120-word draft for the **advisor**: what is wrong, since when, the documented recovery (from the lifecycle transition spec), who acts next; cites case id, `sla:<STATE>@<v>`, `transition:<event>-><to>`. May propose a priority in `reason` → `proposed_severity`; the floor's stands. Vetoes: addresses the student, instructs a money/submission action, silences the alert, invents a date/state/duration.
3. **Human** — reads the draft, changes the priority if warranted, acts. Tickets never go to the student from here.

## What the AI can never do here

- Decide an SLA breach, a missed deadline or a stuck case (the clocks do); silence, downgrade or resolve an alert; open a ticket on its own; touch money or submission scopes (human-only).
- Contact or address the student; instruct anyone to pay, refund, cancel, submit or withdraw; estimate processing times or promise dates.
- Name a case it was not shown; cite an id it was not given; see documents, names, approvals or the ledger.
- Act without provenance: reader, model, prompt version, confidence, recorded on `monitoring.anomaly` / `escalation.opened`.

## Run it

```bash
cd nansen
python3 -m pytest -q tests/test_harness_anomaly.py -k ticket
```
