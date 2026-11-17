# Build 3 historical documentation — strict containment changes

Historical Build 3 description below: see `WORKER_CONTAINMENT_3_1.md` for current status. The old in-process durable bridge is disabled and the old unsafe demo has been replaced. The current strict demonstration is not a full durable browser journey; the full regression suite is not green.

# Build 3 — durable mock execution coordinator

## Audit and architecture

The repository's `CaseStore` stores cases in a Python dictionary; it is not a
transactional database and has no DB migration framework. Existing `Approval`
and CaseStore's bound-facts checks remain the authority for domain commitments,
but Build 3 does not connect to them. There is no existing durable worker lease
or account lock. `ExecutionAdapter` and the Build 2 `Command`, `Result` and
`MockWorker` are reused through `coordinator/bridge.py`; the earlier proposed
`MyAssistAdapter` is still a separate domain facade, not an implementation.
Agents, Autopilot, ApplicationService and CaseStore were not changed.

The coordinator uses PostgreSQL and psycopg, isolated in its own schema. It is
mock-only and rejects production mode and live provider requests. It does not
write to CaseStore. `migrations/001_initial.sql` creates actions, append-only-at-the-application-level
events, account locks, leases, attempts, mock approvals, evidence and claim
nonces. `002_mock_bindings.sql` adds synthetic fee and document bindings. The
coordinator maintains a schema migration ledger. `migrate()` applies
it transactionally under a PostgreSQL advisory lock. Migrations are independent
of the in-memory case store and are not a new persistence layer for cases.

A canonical JSON digest binds tenant, provider, account, resource, complete
validated command, parent action and the fixed synthetic fee/document bindings. PostgreSQL's action primary key enforces
idempotency: identical requests return the current row; changes conflict. A
central, versioned mock operation registry fails closed. All supported writes
are conservatively non-idempotent; none is claimed retry-safe.

The mock adapter bridge records a durable start/effect barrier before calling
Playwright, validates the existing browser's local signature, then submits a
separately test-signed result. Only predefined synthetic evidence signals are
stored. A successful write remains `SUCCEEDED` until a separate read operation
checks the postcondition. A reconciliation action is linked to the original.
No agent or arbitrary URL can be dispatched by the coordinator.

## Local setup (disposable database only)

```sh
python -m pip install -r requirements-coordinator.txt
python -m playwright install chromium
# Linux systems missing browser libraries:
python -m playwright install-deps chromium
# Start a local disposable PostgreSQL 15+ instance using your system's tools.
# Example connection; replace credentials/database for your LOCAL instance:
export NANSEN_TEST_POSTGRES_DSN='postgresql://localhost/nansen_mock_test'
python -m demo.durable_execution
NANSEN_READER=stub python -m pytest -q
```

The demo creates and drops a uniquely named test schema. Never point this at a
production database. PostgreSQL tests skip if the DSN is absent; browser tests
skip if Playwright's Python package is absent. A skipped test is not a release
pass. Chromium must also be installed. The mock portal is served on loopback,
and uses synthetic data only.

Related: `EXECUTION_STATE_MACHINE.md`, `WORKER_TRUST.md`,
`RECOVERY_AND_RECONCILIATION.md`, `BUILD_3_LIMITATIONS.md`.
