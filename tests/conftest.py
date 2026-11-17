"""Test defaults: fail-closed prod is the app default; the suite runs as dev."""
from __future__ import annotations

import os

# Must run before nansen.api.app is imported by any test module.
os.environ.setdefault("NANSEN_ENV", "dev")
os.environ.setdefault("NANSEN_ADMIN_KEY", "test-admin-key-m0")
