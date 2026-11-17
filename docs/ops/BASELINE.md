# Test baseline (M0 / WS0)

Recorded before spine product changes. Do not treat docs/beta/BETA_PLAN.md “369 tests” as authoritative.

## Environment

| Field | Value |
|-------|-------|
| Date | 2026-11-15 |
| OS | Windows 10 (win32 10.0.19045) |
| Python | 3.14.0 |
| Command root | repo venv from `requirements.txt` |
| Pytest | 9.2.0 |

## Full collection (`pytest -q`, requirements.txt only)

| Result | Detail |
|--------|--------|
| Outcome | **Interrupted at collection** |
| Error | `tests/test_containment_bridge_disabled.py` → `ModuleNotFoundError: No module named 'playwright'` |
| Note | Parked integrations import Playwright at module import time. Not in `requirements.txt`. |

## Spine / product suite (integrations ignored)

```text
pytest -q --ignore=tests/test_containment_bridge_disabled.py \
  --ignore=tests/test_cgroup_fd.py \
  --ignore=tests/test_cgroup_gate.py \
  --ignore=tests/test_durable_execution.py \
  --ignore=tests/test_myassist_mock.py \
  --ignore=tests/test_myassist_browser_mock.py \
  --ignore=tests/test_worker_containment.py \
  --ignore=tests/test_restricted_lifecycle_312.py \
  --ignore=tests/test_restricted_authority.py
```

| Metric | Value |
|--------|-------|
| Collected | 415 |
| Passed | 414 |
| Failed | 1 |
| Skipped | 0 (this run) |
| Errors | 0 |
| Runtime | ~72 s wall (pytest reported 71.80 s) |

### Failure

See [ISSUES.md](ISSUES.md#m0-issue-1).

## Parked tests (not in M0 CI)

Coordinator / MyAssist / cgroup / restricted-authority suites require `requirements-coordinator.txt` (Playwright + psycopg) and often a live Postgres DSN. Out of scope until containment is un-parked. Ignored by default via `[tool.pytest.ini_options]` in `pyproject.toml`.

## Post-containment verification (same machine, after M0 patches)

```text
pytest -q
→ 422 passed, 1 xfailed (~143 s)
```

M0-ISSUE-1 remains xfailed. Eight new tests in `tests/test_m0_containment.py`.
