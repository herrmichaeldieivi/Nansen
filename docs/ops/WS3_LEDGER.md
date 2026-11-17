# WS3 Implementation Ledger — case persistence

## Objective
Give `CaseStore` a durable representation so a case (facts, events, approvals,
version) survives a process restart, without changing the in-memory default used
by demos and tests.

## Changes
- `CaseStore(bus=None, path=None)`: when `path` is set, the store loads a JSON
  snapshot at construction and writes it after every successful `create()` and
  `apply()`.
- `CaseStore.save(path=None)` writes atomically (temp file + `fsync` +
  `os.replace`), so a crash cannot leave a half-written snapshot.
- Snapshot shape: `{"version": 1, "cases": {case_id: ApplicationCase}}`.
- Corrupt or schema-invalid snapshots raise `StoreCorruptError` instead of
  silently starting empty (fail closed).
- `path=None` (the default everywhere in demos/tests) remains memory-only.
- The API still uses the in-memory store; wiring it to a durable path and
  persisting bearer keys is a deployment decision, not done here.

## Tests
`tests/test_persistence.py`:
1. a case created + mutated in one store is fully reloaded by a second store,
   and the reloaded store still enforces the gates;
2. no path → no files written;
3. a corrupt snapshot is refused with `StoreCorruptError`;
4. the snapshot shape is explicit (`version`, `cases`).

## Result
`pytest tests/test_persistence.py` — 4 passed. Full suite stays green.

## Follow-ups
- Persisting API keys (`KEYS`) so restart does not drop owner authentication.
- Concurrency across processes still needs a transactional store; the current
  lock is process-local.
