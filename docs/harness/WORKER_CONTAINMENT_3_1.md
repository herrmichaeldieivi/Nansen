# Build 3.1 — Worker lifecycle and containment

> **Build 3.1.2 update:** The restricted coordinator now supports mock create/read/revoke, and separate mock approval/worker roles support claims and a fixture-only start barrier. The old registry and verifier evidence path are disabled. The full lifecycle and strict demo remain blocked; the current full suite has 1 failure and 44 errors. The latest source of truth is `BUILD_3_1_2_REPORT.md`.

> **Latest source-review response (supersedes older results below):** restricted role provisioning now removes direct coordinator DML; migration 012 adds a database-owned, fail-closed mutation-gate prototype; offline migration and explicit runtime role checks were added. The existing coordinator and strict demo are **not yet ported** to the restricted procedures and are intentionally nonfunctional under the restricted identity. The new prototype has only action creation and claim; there is no worker execution, trusted launcher, proof-driven rearm or reconciliation procedure. It cannot satisfy G1–G5. See `BUILD_3_1_AUTHORITY_UPDATE.md` and `BUILD_3_1_REGRESSION_CLASSIFICATION.md` for current details. The test results and runnable demo stated farther down are historical, not current.

**Status: OPEN. Mock-only experiment; not authorised for real portal use.** Do not advance to Build 4. The current implementation does not satisfy all five acceptance gates. The complete regression suite is failing after removal of the old bypass; details below.

## The rule

There are two separate decisions:

1. An execution slot can be released only after the old worker environment is independently verified dead and lease-bound evidence is durable.
2. An account can accept another consequential mutation only after the previous operation has been reconciled. Killing a browser does not undo a click, and a missing receipt does not prove the click did not happen.

On uncertainty, retain the lock or quarantine the account. Do not automatically retry a non-idempotent operation. This remains a mock-only foundation; it does not integrate with the application spine or CaseStore and does not contact uni-assist.

## What changed in this iteration

- Migration 008 and `containment/authority.py` introduce **separate restricted mock PostgreSQL coordinator and verifier identities**. The schema owner provisions them and remains a root of trust. The verifier checks cgroup identity and `cgroup.events` before invoking a `SECURITY DEFINER` evidence function. Under the tested roles, the coordinator cannot insert termination evidence, mark a boundary empty, call that function or assume the verifier role. Migration 011 pins the function's search path to `pg_catalog`, the owner schema, then `pg_temp`.
- Migration 009 rejects new leases without containment and refuses migration when an active legacy account lock points to an uncontained lease. The `unsafe_legacy_mock` coordinator option has been removed. An existing installation with such a lock needs operator investigation rather than automatic conversion. Migration 010 requires a newly inserted boundary to start `PREPARED`.
- `containment/watchdog.py` provides a **one-pass test watchdog**. It discovers expired/revoked leases in PostgreSQL, requests termination, checks the registered cgroup identity, kills if necessary, asks the mock verifier to record evidence, and invokes recovery or finalises an already-staged result. It has no in-memory list of workers. Missing or changed identities and verifier errors retain the lock. It is not yet a continuously running service, a deployed privilege boundary, or a complete outage strategy.
- The gated launch now uses the same action → account → lease → boundary lock order as recovery and termination. The launch remains a fixed synthetic test workload, not the general command worker.
- The former in-process durable Playwright bridge is disabled with `UNCONTAINED_DURABLE_WORKER_DISABLED`. `python -m demo.durable_execution` now runs the strict containment demo, not the old unsafe journey. The demo stages a **test-signed unknown result**; it does not execute a complete durable application or prove a synthetic receipt.

## What the local experiments actually show

With a disposable trust-authenticated PostgreSQL instance, root-assisted cgroup v2, Linux PID namespaces and real Chromium, the strict tests exercised:

- refusing to start without an active boundary; refusing SQL execution-lock release before matching evidence;
- cgroup-wide kill including browser descendants, concurrent fork activity, and rejecting changed boot/inode identities;
- a supervisor killed after issuing the kill but before writing evidence, followed by a separate verifier process and coordinator recovery;
- a fresh watchdog object discovering an abandoned lease from the database, two competing watchdog passes, a staged unknown result, and holds for missing identity, changed identity and verifier failure;
- an unavailable database causing the one-pass watchdog to raise rather than fabricate proof; this test does **not** show that an already-running browser is killed during a database outage;
- separate mock database roles denying the direct evidence-forgery and role-assumption attempts described above; and
- a write whose effect may have started remaining `OUTCOME_UNKNOWN` and blocking a subsequent mutation through the normal coordinator path.

The numeric PID-reuse test has **not** been forced. The identity tests check mismatched boot ID and inode. The watchdog restart test uses fresh Python objects after a supervisor process is killed; it is not a service-manager restart test. Trust authentication is used locally; these experiments do not prove secure credentials or deployment IAM.

## Open blockers against acceptance gates

| Gate | Current assessment |
|---|---|
| G1 — every worker and browser descendant in its dedicated boundary | **Not demonstrated.** The controlled test workload is contained, but a general durable Playwright command lifecycle is not implemented; the old bridge is disabled. Coordinator-controlled registry updates alone do not prove which worker was launched in a cgroup. |
| G2 — supervisor terminates the whole environment | **Demonstrated for the fixed local test workload, not a deployment guarantee.** The helper uses `sudo`; cgroup delegation, privilege isolation and protection against later re-entry or path-replacement races are not established. |
| G3 — independent verifier establishes emptiness | **Partial mock role/process test.** The verifier role can invoke a database function that trusts it; PostgreSQL cannot itself inspect cgroups. The one-pass watchdog currently holds both coordinator and verifier credentials in one process, so it is not an independently secured runtime trust boundary. Cgroup check-to-record and re-entry races remain to be closed. |
| G4 — PostgreSQL refuses execution-slot release without evidence | **Demonstrated for strict leases and tested SQL operations, not a full trust-boundary proof.** The schema owner can change grants/triggers. Coordinator-controlled boundary registration does not establish the identity of the real workload. A trustworthy launcher, immutable binding and constrained transactions need independent review. |
| G5 — account mutations remain blocked until reconciliation | **Open: known authority bypass.** The coordinator has broad `UPDATE` permission on `actions`, and its claim policy reads that mutable status. A compromised coordinator can erase `OUTCOME_UNKNOWN` rather than reconcile it. `test_database_must_reject_coordinator_erasing_unknown_outcome` is an explicit expected failure. Move reconciliation and mutation release behind separately authorised, constrained database transitions; do not claim this gate is enforced. |

Other blockers: the watchdog is not deployed or continuously supervised; it cannot terminate an existing browser while its initial database lookup is unavailable because it has no independent local fail-closed lease enforcement; no formal leader/election or crash-loop policy exists. Its tests do not establish complete concurrency, TOCTOU, and network-partition safety. The mock portal's in-memory state and HMAC/test approvals do not constitute independent production evidence. No `NOT_PERFORMED` proof or human resolution/rearm workflow is implemented; that belongs to Build 3.2. Root-assisted tests are not a security sandbox or a production cgroup service.

## Tests and commands

Latest targeted run on this local machine:

```
NANSEN_TEST_POSTGRES_DSN=... NANSEN_READER=stub \
  python3 -m pytest -q tests/test_cgroup_gate.py tests/test_containment_bridge_disabled.py
# 19 passed, 1 xfailed (the known G5 authority bypass)

NANSEN_TEST_POSTGRES_DSN=... python3 -m demo.durable_execution
# Demonstrates a staged test result, refused early release, separate mock
# verifier evidence and mutation block through the normal coordinator API.
```

The latest full suite is **not green: 15 failed, 462 passed, 1 xfailed, 1 warning**. The 15 failures are in `tests/test_durable_execution.py`: historical tests assume an uncontained worker, immediate completion/cancellation, or immediate recovery. They must be rewritten around the actual strict lifecycle and its separate termination/reconciliation decisions; they have not been silently skipped or treated as passing. See `/home/user/full_containment_final.log` for this run. A test count is not a reliability or release metric. Tests requiring local PostgreSQL, Chromium, PID namespaces and cgroup privileges may skip when those prerequisites are unavailable; skipped tests are not evidence.

## Remaining sequence

1. Finish 3.1: design and implement a separately authenticated trusted launcher/verifier/watchdog with immutable lease-to-environment binding, close the database action-state/mutation-release privilege gap, handle outages and restart races, integrate a real durable mock command lifecycle, and migrate the failing regression tests. Demonstrate all G1–G5 under adversarial, concurrency and restart tests.
2. Build 3.2: authoritative reconciliation, human review and safe rearming; no inference of absence from a missing receipt.
3. Build 3.3: integrate durable execution with the application spine and CaseStore.
4. Only then Build 4 student-controlled sessions/takeover, Build 5 full synthetic journey, and Build 6 authorised real integration, subject to written clarification from uni-assist and security review. There has been no real portal access.
