# Build 3.1 — response to source review

**Status: OPEN. This is an incremental, fail-closed database prototype, not a completed worker lifecycle. Do not start Build 4.** No real portal was accessed.

## What changed

1. **Restricted coordinator role.** `containment/authority.py` now revokes direct table and column write privileges, sequence privileges and function privileges before granting the coordinator read access and execute access to two narrowly scoped mock functions. The coordinator cannot directly insert, update, delete or truncate protected tables, including actions, leases, account locks, events, evidence, termination evidence and the mutation gate. A verifier role alone may call the existing termination-evidence function. Provisioning requires a restricted `NOLOGIN NOINHERIT` schema owner and restricted `LOGIN NOINHERIT` runtime roles without memberships. Optional worker, launcher and reconciler roles are distinct and currently have **no operational authority**.
2. **Database-owned mutation-gate prototype.** Migration 012 adds a constrained `OPEN`/`BLOCKED` gate. A database-owned mock claim locks and checks the gate in the same transaction and blocks it before granting a write lease. It does not reopen the gate at all. On upgrade, every account with any historical write is conservatively blocked. This is intentionally more restrictive than the finished design and may require manual investigation. There is no authoritatively validated reconciliation or proof-driven release function yet.
3. **Offline migrations and runtime identity.** `restricted.migrate_offline()` and `python -m nansen.integrations.coordinator.migrate` are separate provisioning entry points; they require a dedicated non-login owner and a privileged provisioner. `RestrictedCoordinator` checks `session_user`, `current_user`, owner/superuser attributes, memberships, schema ownership, table and column privileges, and verifier-function access on each connection. The old `Coordinator` no longer migrates at startup or through its runtime method and requires an explicit restricted identity. Its startup deliberately fails until ported.
4. **Explicit legacy integration break.** The old `Coordinator` methods still expect direct DML and are not ported to the new procedures. The former strict demo and the legacy lifecycle tests therefore cannot currently execute under the new roles. This is deliberate fail-closed behaviour, but it is **not completion**: working contained execution, expiry, cancellation, staged-result processing, reconciliation and recovery remain to be integrated.
5. **Tests and audit trail for this review.** The previous 15 failures are individually classified in `BUILD_3_1_REGRESSION_CLASSIFICATION.md`. Both the previous and current full-suite traces are included in this directory and the review archive.

## Coordinator privilege-escape test: what it proves and what it does not

`tests/test_restricted_authority.py::test_privilege_escape_against_real_coordinator_login` constructs a mock uncertain action, a terminated-boundary evidence row and an execution-slot release **using the privileged test fixture**, then connects as the actual restricted coordinator role. PostgreSQL rejects attempts to alter the action's uncertain status, effect barrier or digest; delete termination or ordinary evidence/events; fabricate evidence; open the account gate; change the lock state; activate or insert a boundary; invoke the verifier function; and assume the verifier role. The database-owned claim rejects a second write while the account gate is blocked. Other tests try direct `INSERT`, `UPDATE`, `DELETE` and `TRUNCATE` on every protected table, test stale column grants, restricted identities, and competing mutation claims.

These tests use a disposable local PostgreSQL instance configured with **trust authentication**. They establish the tested PostgreSQL privileges and SQL transactions, not secure credentials, IAM, a real worker death or authoritative reconciliation. The action and termination evidence are fixtures, not evidence from an OS verifier. A separate test verifies a historical uncertain write becomes blocked during upgrade. A new gate can currently remain blocked forever; that is safer than reopening without proof, but is not an operational reconciliation workflow.

The SQL creation/claim API is deliberately incomplete: no worker claim authentication, nonce/replay checks, signed lease grants, launcher attestation, worker result handling or real approval/reconciliation authority exists in this API. It is mock-only. The SQL create function can be called directly with coordinator-supplied JSON/digest; although fixed once inserted, this does not establish independently authenticated command or approval provenance. Do not use it for real data or a live provider.

## Review findings: current disposition

- **F-01 — partial prototype only.** Direct coordinator table/column DML is revoked and the tested SQL claim respects a separate gate. The full coordinator is not integrated, event/history design is not fully ported, and no authorised reconciliation can reopen the gate. G5 remains open.
- **F-02 — partial privilege reduction only.** A restricted coordinator cannot directly set or insert `ACTIVE`, but no trusted launcher role, one-use reservation, signed worker-specific launch receipt or durable process identity has been implemented. G1 remains open.
- **F-03 — partial.** Offline migration and identity/privilege checks exist. Deployment secret distribution and authentication are not implemented; the legacy coordinator is intentionally disabled pending porting. Future migrations/default ACLs and all SECURITY DEFINER entry points still require independent review.
- **F-04 — open.** Existing one-pass mock watchdog still holds coordinator and verifier objects in the same process. It is not a secure separate service or authenticated IPC boundary and is not functional with the newly restricted legacy coordinator.
- **F-05 — open.** The root-assisted cgroup test helper still uses pathname operations, not an fd-based privileged broker or admission closure. Check/kill/check-to-record races are not resolved.
- **F-06 — open.** No integrated local monotonic lease watchdog terminates a running worker independently during a database outage.
- **F-07 — open.** Pre-effect approval expiry/reapproval has not been implemented in the new lifecycle; no silent approval extension is allowed.
- **F-08 — open.** The old one-pass watchdog has no durable work claim, retry schedule or idempotent verifier completion protocol.

The account mutation gate is not the execution-slot lock. The finished system must independently prove termination before execution-slot release **and** independently establish the operation's outcome before account mutation is rearmed. The current prototype never opens its blocked mutation gate and does not implement either full proof flow.

## Test result

On the disposable local PostgreSQL with Python dependencies installed:

```
NANSEN_TEST_POSTGRES_DSN=... NANSEN_READER=stub \
  python3 -m pytest -q tests/test_restricted_authority.py tests/test_containment_bridge_disabled.py
# 13 passed

NANSEN_TEST_POSTGRES_DSN=... NANSEN_READER=stub python3 -m pytest -q --disable-warnings
# 1 failed, 445 passed, 1 warning, 44 errors
```

The full-suite errors are predominantly old fixtures invoking the disabled runtime migration method; the one failed namespace-watchdog test does the same. They cannot be counted as successful lifecycle tests. `BUILD_3_1_REGRESSION_LOG.txt` contains the complete output. A test count is not a release criterion.

## Next work

Port the entire coordinator state-transition lifecycle to separately authorised, narrow database functions; add a separately authenticated worker/launcher/verifier/reconciler; implement a proof-bound non-reentrant containment broker and independent local expiry; then restore each classified regression with actual strict-lifecycle fixtures. Demonstrate privilege escapes, proof binding, crashes, concurrent launches and outages before considering Build 3.1 complete. Build 3.2 remains authoritative reconciliation/rearm; Build 3.3 is spine integration. No live automation without written external clarification and security review.
