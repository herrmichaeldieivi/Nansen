# Historical snapshot — superseded

The results and demo described below predate Build 3.1. The old in-process bridge is now disabled, the demo has changed, and the current full suite is not green. See `WORKER_CONTAINMENT_3_1.md` for current findings and blockers.

# Build 3 implementation report — mock only

## Status

A PostgreSQL-backed mock coordinator foundation is implemented and tested. The
full handoff is **not complete**: process-level browser quiescence, a persistent
worker service/scheduler and authoritative `NOT_PERFORMED`/rearm are not built.
Mock evidence is not production-grade independent attestation. See
`BUILD_3_LIMITATIONS.md` and `RECOVERY_AND_RECONCILIATION.md`.

## Files created

- `requirements-coordinator.txt`
- `nansen/integrations/coordinator/__init__.py`
- `nansen/integrations/coordinator/contracts.py`
- `nansen/integrations/coordinator/trust.py`
- `nansen/integrations/coordinator/store.py`
- `nansen/integrations/coordinator/bridge.py`
- `nansen/integrations/coordinator/migrations/001_initial.sql`
- `nansen/integrations/coordinator/migrations/002_mock_bindings.sql`
- `tests/test_durable_execution.py`
- `demo/durable_execution.py`
- `docs/harness/DURABLE_EXECUTION.md`, `EXECUTION_STATE_MACHINE.md`,
  `WORKER_TRUST.md`, `RECOVERY_AND_RECONCILIATION.md`, `BUILD_3_LIMITATIONS.md`,
  and this report.

## Files modified

- `nansen/integrations/myassist_mock/execution.py`: mock-only synthetic cookie
  transfer to a fresh browser context for the demo; no disk session persistence.
- `README.md`: points to setup and limitations.

## Implemented

The mock-only coordinator uses PostgreSQL transactions for actions, events,
mock approval references, locks, monotonic fences, leases, attempts, claim
nonces and minimised mock evidence. Migrations are versioned and idempotent.
Canonical request digests bind account, mock command, target, test amount and
fixture document hash. The registered operation policy is conservative; all
supported mock writes require a mock approval and are non-idempotent.

Transitions are explicit. Success does not automatically mean confirmation.
Effect barriers, expired leases, cancellation and separate reconciliation are
recorded durably. Database fencing rejects stale worker writes. HMAC worker
identities and approval authorities are **test-only**; production mode fails
closed, and no integration with the case spine is present.

## Tested

With the optional browser and coordinator dependencies installed, PostgreSQL 17
running locally, and Chromium installed:

```
NANSEN_TEST_POSTGRES_DSN=postgresql://user@127.0.0.1:55432/postgres \
NANSEN_READER=stub python -m pytest -q
453 passed, 1 warning
```

This includes 26 dedicated coordinator tests, 19 Chromium mock-browser tests,
the prior mock tests and the existing case/agent suite. PostgreSQL tests include
separate-process lock contention, duplicate creation, process death after the
effect barrier, restart persistence, lease expiry, stale fences, signatures,
approvals, and read reconciliation. Browser tests were not skipped. The warning
is Starlette's `httpx`/TestClient deprecation warning.

`python -m demo.durable_execution` (with the same DSN) completed: the synthetic
finalisation returned unknown, a separate coordinator process recovered its
state, a second mock browser context/worker identity confirmed the synthetic
receipt, duplicate finalisation was refused, account contention was blocked,
and a stale result was fenced. `demo.mock_execution`, `demo.demo_autopilot` and
`demo.demo_spine` also exited successfully.

## Proposed / not implemented

A separate worker service, gateway/supervisor capable of killing orphaned
browsers and proving quiescence, continuously scheduled recovery, real approval
and authentication, secure session handling, production evidence vault,
authoritative absence proof and explicit rearm, network isolation, and
production operational controls are not implemented. Database fencing alone
cannot stop stale browser input. No live portal automation is permitted in this
build. The existing `submit_uniassist` simulation is unchanged and is not a
live connection.
