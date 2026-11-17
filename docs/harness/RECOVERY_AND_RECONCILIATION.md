# Historical Build 3 notes — strict containment added later

For the current strict mock path and remaining gaps, see `WORKER_CONTAINMENT_3_1.md`. The legacy mock path described below is unsafe for real execution.

# Recovery and reconciliation

Each account scope (tenant + mock provider + connection ID) has a PostgreSQL
lock row. A transaction locks the action then the account, increments the
persistent fencing token and creates a lease/attempt. Competing processes cannot
claim that account simultaneously. A lease is checked with database time for
start, heartbeat, result and cancellation; stale fences cannot change ledger
state. Expiry requires `recover()` to classify the old action before the account
lock is released. `startup()` applies migrations and calls `recover()`; the embedding service must
call it at each startup and schedule `recover()` periodically. There is no
background reaper daemon yet.

The coordinator records the write-effect barrier before the browser is invoked.
If the lease expires before this barrier, the action can be reassigned. If it
expires after, the original action becomes `OUTCOME_UNKNOWN`, blocks writes,
and needs a separate read. Reads can be retried after lease expiration. The
mock maps selection → account, form → form, upload → inventory and finalisation
→ receipt. An interrupted read can be reassigned. The receipt is matched against
the mock course and semester, not merely the worker's success flag.

**Critical limitation:** database fencing stops stale *database updates*, not
external browser clicks. PostgreSQL cannot revoke Playwright input or terminate
an orphaned browser process. A live design must stop/quiesce the old worker and
its browser before relying on absence, giving another worker control, or treating
reconciliation as final. Build 3 has no process supervisor or gateway that can
prove that. Do not use this mock as proof of safe live multi-worker execution.
There is no exactly-once external execution guarantee.
