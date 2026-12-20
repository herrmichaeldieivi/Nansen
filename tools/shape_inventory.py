"""Shape inventory — dev tool for WS4 (typed case model).

Walks every JSON fixture that contains an ``ApplicationCase`` body and reports
the leaf paths actually present, with the value types seen for each. This is
how the typed model is derived: no field is guessed from ``case.py``, and no
field written by a demo or service is missed.

Usage:
    python tools/shape_inventory.py            # human-readable report
    python tools/shape_inventory.py --json     # machine-readable
    python tools/shape_inventory.py --section payments

Exit code is 0 even when extra paths are found; this is a reporting tool, the
enforcement lives in tests/test_shapes.py.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]

# Fixtures that hold a whole case body.
CASE_FIXTURES = [
    ROOT / "demo" / "spine_case_sample.json",
]

# Fixtures that hold {"cases": {id: body}}.
STORE_FIXTURES = [
    ROOT / "demo" / "demo_store.json",
]

_CASE_KEYS = {
    "case_id", "student", "university", "programme_id", "status", "version",
    "qualification", "programmes", "language", "route", "documents", "deadlines",
    "submissions", "payments", "admission", "finance", "visa", "insurance",
    "housing", "travel", "residence", "enrolment", "outreach", "consents",
    "tickets", "grants", "approvals", "events", "policy_versions",
    "idempotency_keys", "created_at", "updated_at", "schema_version",
}


def _typename(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def walk(value: Any, prefix: str, out: dict[str, set[str]], depth: int = 0) -> None:
    if depth > 8:
        out.setdefault(prefix, set()).add("…")
        return
    if isinstance(value, dict):
        if not value:
            out.setdefault(prefix, set()).add("object{}")
            return
        for key, child in value.items():
            walk(child, f"{prefix}.{key}" if prefix else key, out, depth + 1)
    elif isinstance(value, list):
        if not value:
            out.setdefault(prefix, set()).add("list[]")
            return
        kinds = {_typename(v) for v in value}
        if kinds == {"object"}:
            for item in value:
                walk(item, f"{prefix}[]", out, depth + 1)
        else:
            out.setdefault(prefix, set()).add(f"list[{','.join(sorted(kinds))}]")
    else:
        out.setdefault(prefix, set()).add(_typename(value))


def _case_bodies() -> list[tuple[str, dict]]:
    bodies: list[tuple[str, dict]] = []
    for path in CASE_FIXTURES:
        if path.exists():
            blob = json.loads(path.read_text(encoding="utf-8"))
            bodies.append((path.name, blob))
    for path in STORE_FIXTURES:
        if not path.exists():
            continue
        blob = json.loads(path.read_text(encoding="utf-8"))
        cases = blob.get("cases")
        if isinstance(cases, dict):
            for cid, case in cases.items():
                if isinstance(case, dict):
                    bodies.append((f"{path.name}:{cid}", case))
    return bodies


def inventory() -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for _, body in _case_bodies():
        walk(body, "", out)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--section", default=None)
    ap.add_argument("--leaves-only", action="store_true")
    args = ap.parse_args(argv)

    inv = inventory()
    if args.section:
        inv = {k: v for k, v in inv.items()
               if k == args.section or k.startswith(args.section + ".")}
    if args.leaves_only:
        inv = {k: v for k, v in inv.items() if not any(
            other.startswith(k + ".") for other in inv)}

    if args.json:
        print(json.dumps({k: sorted(v) for k, v in sorted(inv.items())}, indent=2))
    else:
        width = max((len(k) for k in inv), default=0)
        for path, kinds in sorted(inv.items()):
            print(f"{path.ljust(width)}  {', '.join(sorted(kinds))}")
        print(f"\n{len(inv)} paths across {len(_case_bodies())} case bodies", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
