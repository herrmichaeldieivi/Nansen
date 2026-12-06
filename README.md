# Nansen

*Formerly Nightfall.*

**An agent-based platform that takes an international student through German university admissions, from certificate recognition to enrolment.**

Applying to a German university from abroad is not one task. It is a chain of dependent steps with hard deadlines and many ways to fail: certificate recognition, language proof, translations, uni-assist, visa, blocked account, housing, insurance, registration, residence permit. Miss one and everything downstream stalls. Nansen models that chain explicitly and runs it with a fleet of agents under one source of truth.

> **Status: working prototype.** 485 tests pass and the full demo journey runs end to end. It is not ready for real student data. See [Security status](#security-status).

## What it does

- **Decides the admission route** with an explainable rules engine (direct admission, subject-restricted, Studienkolleg, prior study required, special procedure, or "needs human review"). Every verdict carries its source, date, confidence and reason.
- **Builds the deadline cascade** backwards from the final deadline (certificate check, language, translations, documents, uni-assist, buffer) and forwards from admission (visa, finance, housing, insurance, enrolment, Anmeldung, residence permit).
- **Runs 29 agents** (28 specialised agents plus one orchestrator), each an independent class with its own inputs, outputs, retries and audit trail.
- **Handles real-world routing**, such as consular rules for applicants from Syria (Beirut, Amman and others).
- **Pauses instead of failing:** a missing input pauses the case and notifies the student rather than breaking a downstream step.

## How it works

```
Student / API
      │
      ▼
CaseManager (orchestrator) ── six proposing services ── 29 stateless agents
      │                         eligibility · documents · application
      │                         post-admission · enrolment · platform
      ▼
CaseStore.apply()   ← the only write path
  schema check → version + idempotency → lifecycle gate
  → cross-entity invariants → approval check → commit
```

Three design rules hold the system together:

1. **One canonical `ApplicationCase`.** Agents never own state. They compute proposals; the case store is the single source of truth.
2. **Propose, validate, approve.** Filing, paying and sending are gated actions. Approvals are bound to exact facts and policy versions, so if anything changes, the approval is invalidated and the student is asked again with a readable diff.
3. **Rules are data.** Every rule table is versioned. Overrides are data updates, not deploys, and they invalidate stale approvals.

## Quickstart

Requires Python 3.11+.

```bash
pip install -r requirements.txt

python -m demo.demo_journey      # full journey: PROSPECT → ACTIVE_STUDENT
pytest -q                        # 485 passed, 11 skipped
uvicorn nansen.api.app:app       # API + fleet dashboard on :8000
```

The demo follows a Syrian student from first contact to active enrolment, with every state change passing through the single write path.

## Repository map

| Path | What is there |
| --- | --- |
| `nansen/agents/` | The 29 agents, grouped by phase |
| `nansen/core/` | Case model, case store, route engine, deadline cascade, lifecycle state machine, failure playbooks, pre-submit checks |
| `nansen/services/` | Six services that propose changes to a case |
| `nansen/harness/` | Agent execution kernel |
| `nansen/data/` | Versioned rule tables (qualification rules, programmes, consular missions, money facts) |
| `nansen/api/` | FastAPI control plane and dashboard |
| `demo/` | End-to-end demo scripts |
| `tests/` | Test suite |
| `docs/ARCHITECTURE.md` | Full build history, encoded rules and roadmap |
| `docs/AGENT_ATLAS.md` | Full agent reference |

## Security status

This is a prototype. Cases, keys and locks live in one process, so restarting loses them. Known open items include durable authentication, a database transaction layer, request-forgery protection on outbound fetches, and complete data erasure. Please do not run it with real student data.

## Roadmap

Postgres and encrypted storage in place of the in-memory store, a durable message bus, live connectors in place of the simulators, and a workflow engine behind the case manager.

## History

Nansen was first called Nightfall. The original TypeScript web app lives on in [Nightfall](https://github.com/herrmichaeldieivi/Nightfall).

## Author

Built by Muafaq Belaly in Damascus.
