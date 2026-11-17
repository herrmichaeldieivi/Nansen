# My assist connector — mock execution harness (Build 2)

## The boundary

This is a **synthetic local test**, not uni-assist, a real portal adapter, a
production worker or a payment system. Sample courses, the test fee, questions,
receipt and status are fictional. Do not enter real credentials, documents,
financial details or applicant data. Never deploy the mock publicly or connect
its observations to a live Nansen case.

The existing `ApplicationService.submit_uniassist` still records a simulated
submitted state. It is **not** a My assist connection or live submission and
must be isolated from any real path before release. The mock execution harness
does not alter that service or write to CaseStore.

## Install, demonstrate, test

```sh
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
# On Linux if browser system libraries are missing:
python -m playwright install-deps chromium
python -m demo.mock_execution
NANSEN_READER=stub python -m pytest -q
```

The demo starts a private loopback mock server, runs Chromium through a
lost-confirmation scenario, reconciles the synthetic receipt, and shuts down.
Browser tests require Playwright **and** its matching Chromium installation;
the browser test module is skipped if the Python Playwright package is absent.
A test run that skips browser tests is not a browser release gate.

## What Build 2 implements

- `nansen/integrations/myassist_mock/app.py`: local in-memory synthetic portal
  with deterministic `create_app(scenario=...)`. Scenarios: `normal`,
  `ambiguous_courses`, `session_expired`, `recoverable_expiry`, `upload_failure`,
  `unknown_question`, `lost_confirmation`, `existing_document`, `layout_drift`,
  `ambiguous_control`.
- `nansen/integrations/myassist_mock/execution.py`: async Chromium test worker
  with Pydantic-validated commands/results, semantic locator checks, mock marker,
  per-worker browser context, explicit close, reauthentication, synthetic fixed
  inputs, upload inventory read-back, checkout stop, and receipt inspection.
- `ExecutionAdapter` in `nansen/integrations/contracts.py`: preliminary narrow
  request/response execution seam. The separate domain-specific
  `MyAssistAdapter` protocol remains a proposed interface, not yet implemented
  by this harness. Convergence and live-adapter contract tests remain work.
- Writes are serialised within one worker. Replaying the same action ID with
  the same command returns the cached result; different payloads with the same
  ID are rejected. A simulated interruption after a write creates
  `OUTCOME_UNKNOWN`, prevents a repeat and requires an appropriate fresh
  portal read. Cancellation after an effect begins also blocks a repeat while
  that worker lives. Finalisation always requires receipt reconciliation.
- Mock-only HMAC-signed result envelopes bind worker/session, sequence, full
  command digest and observation. A separate test receiver verifies the signature,
  expected command and one-use/in-order delivery. Its evidence is **only**
  minimised structured mock observations, not a tamper-proof portal record.
- Tests exercise Chromium against a fresh loopback server, including ambiguous
  controls/course choices, unknown fields, isolated sessions, expiry/relogin,
  interrupted writes, duplicate attempts, receipt loss, signature tampering,
  and replay. The synthetic finalisation action simulates a student click: it
  is NOT an actual human takeover.

## Security and recovery limitations — not production guarantees

The mock has no real authentication, persistence, CSRF protection, malware
scanning, external evidence vault, payment system or production security.
`MockWorker` only accepts a literal loopback HTTP origin and filters browser
requests to that origin, but Playwright routing is **not an OS/network sandbox**.
Use it only against the local synthetic server. Inputs are built-in fixtures; no
real files or applicant input are supported.

The worker, HMAC key, replay registry, session and operation cache are in one
process and memory only. They do **not** establish production worker identity,
independent evidence provenance, durable jobs, distributed locks or crash-safe
recovery. A process crash loses uncertainty and replay state. Reconciliation here
is a new portal read within the test harness, not an independently operated
production verifier. No actual human streaming/control gateway exists. The mock
portal stores no real uploaded bytes; its inventory proof is deliberately limited
to its synthetic name and category. Receipt and course matching do not replace
real-world approval binding.

Written clarification from uni-assist is required before enabling **any** real
portal automation, including attended automation. Production work also needs
persistent action/uncertainty state, authenticated worker transport and scoped
leases, trusted evidence storage/validation, cross-process account locks,
spine approval and invariant integration, secure live takeover with control
arbitration, and security/privacy review. Typed input to a remote browser passes
through infrastructure; never log, store, record, or send credentials, MFA codes
or payment information to an AI.
