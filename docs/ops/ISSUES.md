# M0 baseline issues

Filed before product containment / CI land. Fix or re-verify after M0.

## M0-ISSUE-1 — anmeldung bring-list encoding (FAILED)

- **Test:** `tests/test_harness_forms.py::test_anmeldung_prefill_is_deterministic_and_cites_rules`
- **Symptom:** expected substring `Wohnungsgeberbestätigung` is absent; list contains a mangled token (`Wohnungsgeberbest\u0623\xa4tigung` observed on Win/Python 3.14).
- **Impact:** one product-suite failure; deadline/missing assertions otherwise pass.
- **Status:** tracked; marked `xfail` in CI relative to this baseline until fixed (do not “fix” by weakening the assertion without root-causing the source string).
- **Likely area:** form/rule data or prefill path under enrolment / form rules (not investigated in M0).

## M0-ISSUE-2 — collection hard-fails without Playwright

- **Test module:** `tests/test_containment_bridge_disabled.py` (and other myassist imports that pull Playwright at import time)
- **Symptom:** `ModuleNotFoundError: playwright` when installing only `requirements.txt`
- **Mitigation (M0):** CI ignores parked integration test modules (see `pyproject.toml` / workflow). Prefer `pytest.importorskip` at module top when un-parking.

## M0-ISSUE-3 — BETA_PLAN test count unverified

- **Claim:** `docs/beta/BETA_PLAN.md` cites 369 tests.
- **Observed:** 415 collected in the spine suite alone (integrations excluded); claim is stale or scoped differently.

## M0-ISSUE-4 — `/run` arbitrary file read (FIXED)

- **Symptom:** `POST /run` forwards its payload to an agent; `ProgrammeDiscoveryAgent` loaded `payload["catalogue"]["path"]` via `open()`, allowing any readable file to be pulled into the response.
- **Cause:** filesystem path accepted from a request-controlled payload.
- **Fix:** the `path` branch is removed. Only inline `bytes` (already sent by the caller) or the server's active catalogue are accepted. `services/eligibility.discover` docstring updated to match.
- **Regression:** `tests/test_agent_layer.py` (sentinel file is never read, missing path falls back safely).

