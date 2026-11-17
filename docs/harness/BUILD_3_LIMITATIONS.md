# Build 3 — limitations and production blockers

- Entirely synthetic/local. No live provider adapter, uni-assist access,
  real applicant data, payment, CaseStore writes, or spine integration.
- Durable PostgreSQL state, cross-process row locks and stale result fencing are
  implemented and tested. This is not sufficient to fence a physical browser:
  there is no external worker supervisor, process termination proof or secure
  human takeover/control arbitration.
- Test worker HMACs, locally issued approval fixtures, loopback fixture cookies,
  and in-process evidence verification are not production authentication,
  independent attestation, a session vault or a privacy/security solution.
- `recover()` must be invoked explicitly. No persistent job broker, worker
  process service, authenticated network transport, outbox, retry scheduler,
  or automated startup service is supplied. The demo verifies restart state in a separate coordinator
  process against committed PostgreSQL; separate-process locks are also tested. Its two worker identities and browser contexts
  are in the same demo process.
- Only fixed, allowlisted mock commands and signals are supported. No real
  document content, external evidence objects, financial amount approval UI,
  bank authentication, mobile streaming, or real user identity is implemented.
- `NOT_PERFORMED` is represented but not automatically proven; there is no safe
  human resolution/rearm workflow or UI. Missing/mismatched receipt leads to
  `HUMAN_REVIEW`. No inference from absence is used to allow repeat payment.
- A real approval validator must bind actual signed owner identity and all
  relevant financial/document data to the request and current spine policy.
  The present digest binds only the synthetic fixture request fields, including
  fixed test amount and document hash, not a live checkout or approved real files.
- Event append-only behaviour is application-level; production DB roles,
  append-only privilege enforcement, backups, migrations rollback strategy,
  connection security, monitoring and sensitive-data retention are not built.
- Existing `ApplicationService.submit_uniassist()` remains a simulation; no
  connector results are allowed into it or the domain case lifecycle.
- Written uni-assist clarification, legal/terms/privacy review, controlled live
  testing and production deployment remain out of scope and are required later.

Therefore Build 3's complete production-style definition of done is **not** met.
This is a tested mock-only coordinator foundation, not a live integration.
