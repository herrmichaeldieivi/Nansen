# Build 3.1.2 — mock containment and restricted coordinator

**INCOMPLETE. Do not advance to Build 4.** No real portal access or CaseStore integration was performed. The strict mock journey is still blocked.

## Repairs in this pass

- Added an execution-slot release procedure. It consumes a separately stored, boundary-matched termination record and keeps the account mutation gate blocked. In tests only, an offline privileged fixture inserts the termination record; it is not proof of a real worker's death. No runtime verifier can yet record such proof.
- Fixed the PostgreSQL mock document hash: the prior database constant represented literal backslash characters rather than the newline bytes used by the registered fixture. Finalisation requests previously failed validation despite being valid fixtures.
- Restored atomic creation/validation/routing audit events and protected mock event/evidence history against ordinary update, delete and truncate SQL. Offline database ownership remains a root of trust and can change schema or disable triggers.
- Added database-login-bound worker nonce replay protection and explicit policy-drift rejection. Multiple separately provisioned worker roles can race; a targeted test verifies only one lease is admitted for the same account.
- Added a descriptor-relative cgroup test helper and changed the local root-assisted kill helper to operate via an identity-checked directory descriptor. This reduces path reopening risk; it does **not** establish independent service authentication, close admission or prevent the check-to-record race. Sudo test helpers are not a production trust boundary.
- Ported applicable old tests to restricted identities, including migration idempotence, persisted action across a separate coordinator process, duplicate-creation race, policy/approval checks, no-boundary watchdog hold and DB-discovery failure. A test of rejection of an uncontained lease now reaches the intended database trigger without bypassing the mutation-gate trigger.

## Results and limits

Full suite using disposable local PostgreSQL trust authentication and installed Chromium:

```
NANSEN_TEST_POSTGRES_DSN=postgresql://user@127.0.0.1:55432/postgres NANSEN_READER=stub python3 -m pytest -q
485 passed, 27 errors, 1 warning
```

The 27 errors remain unresolved; the fixture fails before each historical assertion runs. See `BUILD_3_1_2_FAILURE_CLASSIFICATION.md` and `BUILD_3_1_2_REGRESSION_LATEST.txt`. No required tests were deliberately skipped. Trust authentication proves local PostgreSQL privilege separation, **not** real secret isolation or authenticated service communication.

`python3 -m demo.strict_containment` still exits 1 with `STRICT_MOCK_DEMO_BLOCKED: trusted launcher, independent termination and reconciliation are not implemented`. No restricted end-to-end lost-confirmation/receipt journey has been demonstrated.

## Remaining acceptance blockers

1. A separately authenticated trusted launcher and admission protocol that physically contains every worker, binds the exact environment to a lease and revokes execution authority on lease loss, including database outages.
2. An independently secured verifier/reconciler, with safe no-reentry and check-to-record semantics, no coordinator-issued proof, receipt provenance and bounded authenticated service communications.
3. Durable termination and crash/restart recovery, including supervisor death and concurrent watchdogs. The current watchdog discovers and revokes but **does not kill or verify** a worker.
4. Authenticated outcome reconciliation and safe mutation-gate rearm. A missing receipt is not proof of non-performance. Verified death releases only the execution slot; it cannot establish whether an already-sent action happened.
5. Restore the remaining historical regression invariants without skips or unsafe bypasses; run the full suite and the strict browser journey; demonstrate G1–G5 and isolation from the real application.

The existing synthetic SQL fixtures and local root-assisted cgroup tests are useful partial checks, not evidence that these blockers are solved.
