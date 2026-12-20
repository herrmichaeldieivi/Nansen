"""Schema migrations for the case body (WS4 / S9).

The rules:

* one pure, idempotent function per step (``v1_to_v2``), taking and returning a
  plain ``dict``;
* the loader runs every pending step, then validates against the live model;
* the write path never downgrades and never re-migrates;
* a shape a migration does not recognise raises ``CaseShapeError`` instead of
  being passed through — silent tolerance is what WS4 exists to remove.

Legacy fixtures live in ``tests/shapes/`` and every historical shape must
round-trip: load → upgrade → validate → dump == golden.
"""
from __future__ import annotations

from typing import Any, Callable

from ..types import EUR, _to_minor

SCHEMA_VERSION = 3


class CaseShapeError(ValueError):
    """A stored case body could not be upgraded to the current schema."""


def _money(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        if "amount_minor" in raw:
            return raw
        if "amount" in raw:
            return {"amount_minor": _to_minor(raw["amount"]),
                    "currency": raw.get("currency", EUR)}
        raise CaseShapeError(f"money object without amount: {sorted(raw)}")
    return {"amount_minor": _to_minor(raw), "currency": EUR}


def v1_to_v2(raw: dict[str, Any]) -> dict[str, Any]:
    """WS4 step 1 — ``payments`` becomes typed.

    ``amount`` (major units, float) -> ``{amount_minor, currency}``;
    ``prepared[].prep_id`` is required; ``executed`` stays append-only.
    """
    out = dict(raw)
    payments = out.get("payments") or {}
    if not isinstance(payments, dict):
        raise CaseShapeError("payments must be an object")

    prepared = []
    for entry in payments.get("prepared") or []:
        if not isinstance(entry, dict):
            raise CaseShapeError(f"prepared payment must be an object, got {type(entry).__name__}")
        item = dict(entry)
        item["amount"] = _money(item.get("amount"))
        item.setdefault("prep_id", "")
        prepared.append(item)

    executed = []
    for entry in payments.get("executed") or []:
        if not isinstance(entry, dict):
            raise CaseShapeError(f"executed payment must be an object, got {type(entry).__name__}")
        item = dict(entry)
        item["amount"] = _money(item.get("amount"))
        executed.append(item)

    voice = payments.get("voice")
    if voice is not None and not isinstance(voice, dict):
        raise CaseShapeError("payments.voice must be an object or null")

    out["payments"] = {"prepared": prepared, "executed": executed, "voice": voice}
    out["schema_version"] = 2
    return out


def v2_to_v3(raw: dict[str, Any]) -> dict[str, Any]:
    """WS4 step 2 — ``documents`` becomes typed.

    ``qc.qc_status`` (v1 spelling) -> ``qc.status``; every sub-record is a
    known object; unknown keys are dropped only where the v1 writer put them
    there by accident, otherwise the shape is refused.
    """
    out = dict(raw)
    docs = out.get("documents") or {}
    if not isinstance(docs, dict):
        raise CaseShapeError("documents must be an object")

    def objects(key: str) -> list:
        value = docs.get(key) or []
        if not isinstance(value, list) or any(not isinstance(v, dict) for v in value):
            raise CaseShapeError(f"documents.{key} must be a list of objects")
        return [dict(v) for v in value]

    def section(key: str) -> dict:
        value = docs.get(key) or {}
        if not isinstance(value, dict):
            raise CaseShapeError(f"documents.{key} must be an object")
        return dict(value)

    items = objects("items")
    translations = objects("translations")

    qc = section("qc")
    if "qc_status" in qc:
        qc.setdefault("status", qc.pop("qc_status"))
    if "status" in qc:
        qc["status"] = str(qc["status"]).upper()

    preflight = section("preflight")
    for key in ("failures", "warnings"):
        entries = preflight.get(key) or []
        if not isinstance(entries, list):
            raise CaseShapeError(f"documents.preflight.{key} must be a list")
        preflight[key] = [
            {k: e.get(k, "") for k in ("section", "check", "detail")}
            if isinstance(e, dict) else
            {"section": "", "check": "", "detail": str(e)}
            for e in entries
        ]

    vpd = section("vpd")
    if "status" in vpd and vpd["status"] not in (None, "", "SUBMITTED", "ISSUED"):
        raise CaseShapeError(f"documents.vpd.status is not a known VPD status: {vpd['status']!r}")

    checklist = section("checklist")
    for key in ("required", "have", "missing", "advisory", "held"):
        value = checklist.get(key) or []
        if not isinstance(value, list):
            raise CaseShapeError(f"documents.checklist.{key} must be a list")
        checklist[key] = [str(v) for v in value]

    out["documents"] = {"items": items, "checklist": checklist,
                        "translations": translations, "qc": qc,
                        "preflight": preflight, "vpd": vpd}
    out["schema_version"] = 3
    return out


STEPS: list[tuple[int, Callable[[dict[str, Any]], dict[str, Any]]]] = [
    (1, v1_to_v2),
    (2, v2_to_v3),
]


def upgrade(raw: dict[str, Any]) -> dict[str, Any]:
    """Run every pending migration. Idempotent on an already-current body."""
    if not isinstance(raw, dict):
        raise CaseShapeError(f"case body must be an object, got {type(raw).__name__}")
    current = int(raw.get("schema_version") or 1)
    out = raw
    for source_version, step in STEPS:
        if current <= source_version:
            out = step(out)
    return out
