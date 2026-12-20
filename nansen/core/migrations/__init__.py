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

import logging
from typing import Any, Callable

from ..types import EUR, PortalStatus, UaStatus, _to_minor

log = logging.getLogger("nansen.migrations")

SCHEMA_VERSION = 4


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


def _project(obj: dict[str, Any], model: Any, label: str) -> dict[str, Any]:
    """Keep only keys the live model declares.

    v1 writers left incidental metadata on records (a `reader` here, an
    `application_id` there). Passing it through would make the strict model
    reject a perfectly good legacy store, so the migration projects the shape
    explicitly — the keys that survive are exactly the ones we still read.
    """
    known = set(model.model_fields)
    unknown = sorted(set(obj) - known)
    if unknown:
        log.debug("%s: dropping legacy keys %s", label, unknown)
    return {k: v for k, v in obj.items() if k in known}


def _item(d: dict[str, Any]) -> dict[str, Any]:
    from ..types import DocumentFinding, DocumentItem, DocumentReading
    out = _project(d, DocumentItem, "documents.items")
    if isinstance(out.get("reading"), dict):
        out["reading"] = _project(out["reading"], DocumentReading,
                                  "documents.items.reading")
    for key in ("findings", "qc_findings"):
        entries = out.get(key)
        if isinstance(entries, list):
            out[key] = [_project(e, DocumentFinding, f"documents.items.{key}")
                        if isinstance(e, dict) else e for e in entries]
    return out


def _translation(t: dict[str, Any]) -> dict[str, Any]:
    from ..types import DocumentFinding, TranslationItem
    out = _project(t, TranslationItem, "documents.translations")
    entries = out.get("findings")
    if isinstance(entries, list):
        out["findings"] = [_project(e, DocumentFinding, "documents.translations.findings")
                           if isinstance(e, dict) else e for e in entries]
    return out


def v2_to_v3(raw: dict[str, Any]) -> dict[str, Any]:
    """WS4 step 2 — ``documents`` becomes typed.

    ``qc.qc_status`` (v1 spelling) -> ``qc.status``; every sub-record is a
    known object; unknown legacy keys are projected away instead of being
    passed through to a strict model.
    """
    from ..types import Checklist, PreflightResult, QcResult, VpdState

    out = dict(raw)
    docs = out.get("documents") or {}
    if not isinstance(docs, dict):
        raise CaseShapeError("documents must be an object")

    def objects(key: str, project) -> list:
        value = docs.get(key) or []
        if not isinstance(value, list) or any(not isinstance(v, dict) for v in value):
            raise CaseShapeError(f"documents.{key} must be a list of objects")
        return [project(dict(v)) for v in value]

    def section(key: str) -> dict:
        value = docs.get(key) or {}
        if not isinstance(value, dict):
            raise CaseShapeError(f"documents.{key} must be an object")
        return dict(value)

    items = objects("items", _item)
    translations = objects("translations", _translation)

    qc = section("qc")
    if "qc_status" in qc:
        qc["status"] = qc.pop("qc_status")
    qc = _project(qc, QcResult, "documents.qc")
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
    preflight = _project(preflight, PreflightResult, "documents.preflight")

    vpd = section("vpd")
    if "status" in vpd and vpd["status"] not in (None, "", "SUBMITTED", "ISSUED"):
        raise CaseShapeError(f"documents.vpd.status is not a known VPD status: {vpd['status']!r}")
    vpd = _project(vpd, VpdState, "documents.vpd")

    checklist = section("checklist")
    for key in ("required", "have", "missing", "advisory", "held"):
        value = checklist.get(key) or []
        if not isinstance(value, list):
            raise CaseShapeError(f"documents.checklist.{key} must be a list")
        checklist[key] = [str(v) for v in value]
    checklist = _project(checklist, Checklist, "documents.checklist")

    out["documents"] = {"items": items, "checklist": checklist,
                        "translations": translations, "qc": qc,
                        "preflight": preflight, "vpd": vpd}
    out["schema_version"] = 3
    return out




_SUB_FIELDS = {
    "ua": ("uni_assist_id", "status", "submitted_at", "approval_id"),
    "portal": ("submission_id", "status", "vpd_used", "approval_id"),
}


def _submission(raw: Any, channel: str) -> dict[str, Any]:
    """Project one legacy submission channel onto its typed model.

    Unknown record keys are debug-logged and dropped (v1 writers left
    incidental metadata behind); an unknown *status* is refused — a status the
    enum does not know is exactly the silent tolerance WS4 exists to remove.
    """
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise CaseShapeError(
            f"submissions.{channel} must be an object, got {type(raw).__name__}")
    fields = _SUB_FIELDS[channel]
    out = {k: v for k, v in raw.items() if k in fields}
    unknown = sorted(set(raw) - set(out))
    if unknown:
        log.debug("v3_to_v4: dropping unknown submissions.%s keys %s", channel, unknown)
    status = out.get("status")
    if status is None or status == "":
        out["status"] = None       # None = never submitted, not "submitted"
    else:
        known = {m.value for m in (UaStatus if channel == "ua" else PortalStatus)}
        if status not in known:
            raise CaseShapeError(
                f"submissions.{channel}.status is not a known status: {status!r}")
    return out


def v3_to_v4(raw: dict[str, Any]) -> dict[str, Any]:
    """WS4 step 3 — ``submissions`` becomes typed.

    Both channels become models with a nullable status (None = never
    submitted); legacy record keys are projected away, unknown statuses are
    refused with ``CaseShapeError`` instead of reaching a strict model.
    """
    out = dict(raw)
    subs = out.get("submissions")
    if subs is None:
        subs = {}
    if not isinstance(subs, dict):
        raise CaseShapeError(
            f"submissions must be an object, got {type(subs).__name__}")
    out["submissions"] = {"ua": _submission(subs.get("ua"), "ua"),
                          "portal": _submission(subs.get("portal"), "portal")}
    out["schema_version"] = 4
    return out

STEPS: list[tuple[int, Callable[[dict[str, Any]], dict[str, Any]]]] = [
    (1, v1_to_v2),
    (2, v2_to_v3),
    (3, v3_to_v4),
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
