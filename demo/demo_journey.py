"""End-to-end Nansen journey — Layla Haddad, PROSPECT → ACTIVE_STUDENT.

Build 3: the journey runs on the one spine. Six services propose, CaseStore
validates + gates, approvals are version-bound. See demo_spine for the full
saga with deliberate violation proofs; this module keeps the classic
`run()` entrypoint and the journey narrative.

Run:  python -m demo.demo_journey        (from /home/user/nansen)
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from demo.demo_spine import run_saga  # noqa: E402


def run(verbose: bool = True):
    if verbose:
        print("Layla Haddad · Syrian Thanawiyya 82% · TU Berlin BSc Computer Science")
        print("one case, five services, nine approvals — nothing filed, paid or sent unasked\n")
    out = run_saga(verbose=verbose)
    if verbose:
        print(f"\njourney: PROSPECT → {out['status']} "
              f"(v{out['version']}, {out['events']} spine events)")
    return out


if __name__ == "__main__":
    run()
