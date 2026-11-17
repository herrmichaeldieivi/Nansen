# Mock execution state machine

`CREATED → VALIDATED → APPROVAL_REQUIRED → APPROVED → LEASED → EXECUTING`.
Read-only commands skip approval. A successful worker operation reaches
`SUCCEEDED`; a separate linked inspection is necessary to promote a write to
`CONFIRMED`. `OUTCOME_UNKNOWN` and `SUCCEEDED` may move to `RECONCILING`.
A matching mock postcondition gives `CONFIRMED`; missing, failed or mismatching
inspection gives `HUMAN_REVIEW`. A missing receipt is never `NOT_PERFORMED`.

Cancellation before an effect is `CANCELLED`; after a write's barrier it becomes
`OUTCOME_UNKNOWN`. A cancelled reconciliation returns to `APPROVED` for a fresh
read, while the parent remains `RECONCILING`. Expired reads or pre-effect leases
return to `APPROVED`; expired writes after the barrier become `OUTCOME_UNKNOWN`.
Every transition is checked against an explicit state table and writes an event
in the same transaction. The `NOT_PERFORMED` state exists in the transition
table, but there is no automated path to it: this mock has not demonstrated an
authoritative absence/quiescence proof sufficient for a safe reattempt. There
is no human-review resolution UI or automatic retry/rearm path.

Confirmed synthetic submissions prevent a new synthetic finalisation for the
same account and resource. An unresolved write blocks other writes to that
account, conservatively; read-only reconciliation can still run.
