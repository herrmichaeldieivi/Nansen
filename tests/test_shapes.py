"""WS4 §2–§3 (S9 / B-06): the typed case shape.

Three obligations, one per section of this file:

1. *inventory* — every model in ``core.types`` is strict, every status is an
   enum, money is integer minor units, and ``schema_version`` is declared in
   exactly two places that must agree;
2. *round-trip* — a historical body survives ``load -> upgrade -> validate ->
   dump`` byte-for-byte against its golden (``tests/shapes/``);
3. *refusal* — a shape no migration recognises raises ``CaseShapeError``
   instead of being passed through to a strict model (or worse, tolerated).
"""
from __future__ import annotations

import copy
import json
from enum import Enum
from pathlib import Path

import pytest
from pydantic import BaseModel

from nansen.core import types as T
from nansen.core.case import ApplicationCase
from nansen.core.migrations import (SCHEMA_VERSION, CaseShapeError, _money,
                                    upgrade)

SHAPES = Path(__file__).parent / "shapes"


def _load(name: str) -> dict:
    return json.loads((SHAPES / name).read_text(encoding="utf-8"))


# ------------------------------------------------------------ 1. inventory
def test_schema_version_is_declared_in_exactly_two_places():
    assert SCHEMA_VERSION == 4
    assert ApplicationCase.model_fields["schema_version"].default == SCHEMA_VERSION


def test_every_core_model_is_strict_except_the_ws6_allowlist():
    """extra="forbid" everywhere in core.types; NarrationProvenance is the one
    deliberately open shape (harness metadata, WS6 tightens it)."""
    allow = {"NarrationProvenance"}
    seen = 0
    for name, obj in vars(T).items():
        if not (isinstance(obj, type) and issubclass(obj, BaseModel)
                and obj is not BaseModel and obj.__module__ == T.__name__):
            continue
        seen += 1
        extra = obj.model_config.get("extra")
        if name in allow:
            assert extra == "allow", f"{name} is the WS6 allowlist entry"
        else:
            assert extra == "forbid", f"{name} must reject unknown keys"
    assert seen >= 15, "the inventory found suspiciously few models"


def test_statuses_are_enums_and_fail_closed():
    for name in ("DocumentStatus", "TranslationStatus", "QcStatus", "VpdStatus",
                 "PreparedStatus", "ExecutedStatus", "FindingSeverity",
                 "UaStatus", "PortalStatus"):
        assert issubclass(getattr(T, name), Enum), name
    assert T.QcResult().status is T.QcStatus.FAIL          # fail-closed default
    assert T.PreflightResult().passed is None              # not run != failed


def test_money_is_integer_minor_units():
    assert _money(75.0) == {"amount_minor": 7500, "currency": "EUR"}
    assert _money({"amount": 75.0}) == {"amount_minor": 7500, "currency": "EUR"}
    assert _money({"amount_minor": 7500, "currency": "EUR"}) == \
        {"amount_minor": 7500, "currency": "EUR"}
    with pytest.raises(CaseShapeError):
        _money({"currency": "EUR"})     # a money object without an amount


def test_qc_verdict_has_one_spelling():
    assert T.QcResult(qc_status="PASS").status is T.QcStatus.PASS   # v1 spelling in
    assert T.QcResult(status="FAIL").status is T.QcStatus.FAIL      # current spelling in
    dumped = T.QcResult(qc_status="PASS").model_dump(mode="json")
    assert dumped["status"] == "PASS" and "qc_status" not in dumped  # one spelling out


# ------------------------------------------------------------ 2. round-trip
def test_v1_body_round_trips_through_every_migration():
    """load -> upgrade -> validate -> dump == golden. Every historical key the
    v1 writer left behind (qc_status, float money, executed_at, incidental
    `reader`/`v1_batch`/`legacy_note`) either becomes its current spelling or
    is projected away — nothing is silently tolerated on the way in."""
    legacy = _load("v1_case.json")
    golden = _load("golden.json")

    upgraded = upgrade(legacy)
    assert upgraded["schema_version"] == SCHEMA_VERSION
    restored = ApplicationCase.model_validate(upgraded)
    assert restored.model_dump(mode="json") == golden


def test_upgrade_is_idempotent_and_current_bodies_pass_through():
    golden = _load("golden.json")
    once = upgrade(_load("v1_case.json"))
    assert upgrade(once) == once                     # a second run changes nothing
    assert upgrade(golden) == golden                 # a current body is untouched


def test_v2_body_upgrades_documents_only():
    """A payments-typed v2 body must run exactly step 2 on documents."""
    golden = _load("golden.json")
    v2 = copy.deepcopy(golden)
    v2["schema_version"] = 2
    v2["documents"]["qc"]["qc_status"] = v2["documents"]["qc"].pop("status")
    v2["documents"]["items"][0]["reader"] = "vault-v1"

    upgraded = upgrade(v2)
    assert upgraded["schema_version"] == SCHEMA_VERSION
    assert ApplicationCase.model_validate(upgraded).model_dump(mode="json") == golden


def test_v3_body_upgrades_submissions_to_typed():
    """A v3 body carries dict submissions. v3_to_v4 projects them onto the
    typed channels: known fields survive, incidental legacy keys are dropped,
    an empty status becomes None (never submitted, not submitted-as-empty)."""
    golden = _load("golden.json")
    v3 = copy.deepcopy(golden)
    v3["schema_version"] = 3
    v3["submissions"] = {
        "ua": {"uni_assist_id": "UA-1", "status": "UNDER_REVIEW",
               "submitted_at": "2026-01-02T10:00:00+00:00",
               "approval_id": "ap-1", "reader": "legacy-v3-writer"},
        "portal": {"submission_id": "", "status": ""},
    }

    upgraded = upgrade(v3)
    assert upgraded["schema_version"] == SCHEMA_VERSION
    assert upgraded["submissions"]["ua"] == {
        "uni_assist_id": "UA-1", "status": "UNDER_REVIEW",
        "submitted_at": "2026-01-02T10:00:00+00:00", "approval_id": "ap-1"}
    assert upgraded["submissions"]["portal"]["status"] is None
    assert "reader" not in upgraded["submissions"]["ua"]

    case = ApplicationCase.model_validate(upgraded)
    assert case.submissions.ua.status is T.UaStatus.UNDER_REVIEW
    assert case.submissions.portal.status is None
    assert case.submissions.ua.uni_assist_id == "UA-1"


def test_golden_is_canonical():
    """The golden itself validates and re-dumps identically (no hidden
    coercion, no default that only appears on the second pass)."""
    golden = _load("golden.json")
    assert ApplicationCase.model_validate(golden).model_dump(mode="json") == golden


def test_unknown_legacy_keys_are_projected_away_not_fatal():
    legacy = _load("v1_case.json")
    upgraded = upgrade(legacy)
    item = upgraded["documents"]["items"][0]
    qc = upgraded["documents"]["qc"]
    tr = upgraded["documents"]["translations"][0]
    assert "reader" not in item            # incidental v1 metadata
    assert "v1_batch" not in qc
    assert "legacy_note" not in tr
    assert "qc_status" not in qc and qc["status"] == "PASS"


# ------------------------------------------------------------ 3. refusal
@pytest.mark.parametrize("payload", [
    "not a case body",
    {"documents": [1, 2]},                              # documents not an object
    {"payments": "nope"},                               # payments not an object
    {"payments": {"prepared": [42]}},                   # prepared entry not an object
    {"payments": {"executed": [42]}},                   # executed entry not an object
    {"payments": {"voice": "sung"}},                    # voice not an object
    {"documents": {"items": [42]}},                     # items not objects
    {"documents": {"translations": ["nope"]}},          # translations not objects
    {"documents": {"vpd": {"status": "MAYBE"}}},        # unknown VPD status
    {"documents": {"checklist": {"missing": "DegreeCertificate"}}},
    {"documents": {"preflight": {"failures": {"a": 1}}}},
    {"submissions": "nope"},                           # submissions not an object
    {"submissions": {"ua": [1]}},                      # channel not an object
    {"submissions": {"ua": {"status": "MAYBE"}}},      # unknown ua status
    {"submissions": {"portal": {"status": "MAYBE"}}},  # unknown portal status
])
def test_unrecognised_shapes_are_refused(payload):
    with pytest.raises(CaseShapeError):
        upgrade(payload)
