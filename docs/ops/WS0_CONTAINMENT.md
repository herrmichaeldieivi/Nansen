# WS0 Emergency Containment Implementation

- **Restricted `/run`, `/demo`, `/cases/demo`**: Mounted only when `NANSEN_ENV=dev`. In production, these return 404.
- **Admin Key**: No longer printed to stdout in production unless `NANSEN_ENV=dev`.
- **Atomic Store Save**: Implemented atomic writes (temp file + rename) for JSON storage to prevent file corruption.
- **`/run` arbitrary file read (B-01 item 1)**: `/run` forwards its payload straight to an agent. `ProgrammeDiscoveryAgent` used to load `payload["catalogue"]["path"]` with `open()`, so a request could read any file the server can read. The `path` branch is removed: only inline `bytes` (already supplied by the caller) or the server's active catalogue are accepted. Regression: `tests/test_agent_layer.py`.

