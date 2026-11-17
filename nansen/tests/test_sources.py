"""F-4: policy data stays sourced, dated, versioned, and structurally sound.

Structural only: these tests pin SHAPE (every fact carries source+date,
no duplicate purpose/effective pairs, fee defaults resolve from data) and
never pin euro amounts — amounts change with the real world, the shape must not.
"""
import json
import re
from datetime import date
from pathlib import Path

from nansen.agents.application import PaymentAgent
from nansen.core.policy import get_money_fact

DATA = Path(__file__).resolve().parent.parent / "nansen" / "data"
VER = re.compile(r"^\d{4}\.\d{2}(\.\d+)?$")
FEES = ["UNI_ASSIST_FEE", "VPD_FEE", "VISA_FEE", "SEMESTER_FEE"]


def _load(name):
    return json.loads((DATA / name).read_text())


def test_money_facts_structure_and_unique():
    blob = _load("money_facts.json")
    assert VER.match(blob["version"]), blob["version"]
    seen = set()
    for f in blob["facts"]:
        for key in ("purpose", "amount", "currency", "effective", "source", "source_date"):
            assert key in f and f[key] not in (None, ""), f"fact missing {key}: {f}"
        assert f["amount"] > 0
        date.fromisoformat(f["effective"])  # parses as a real date
        pair = (f["purpose"], f["effective"])
        assert pair not in seen, f"duplicate purpose/effective: {pair}"
        seen.add(pair)


def test_fee_purposes_present_in_data():
    purposes = {f["purpose"] for f in _load("money_facts.json")["facts"]}
    assert set(FEES) <= purposes, purposes


def test_fee_defaults_resolve_from_versioned_data():
    for purpose in FEES:
        wired = PaymentAgent.fee_default(purpose)
        sourced = float(get_money_fact(purpose)["amount"])
        assert wired == sourced > 0, (purpose, wired, sourced)


def test_fee_fallback_for_unknown_purpose():
    assert PaymentAgent.fee_default("NONSENSE_FEE") == 0


def test_anabin_rules_structure():
    blob = _load("anabin_rules.json")
    assert VER.match(blob["rules_version"]), blob["rules_version"]
    ids = set()
    for r in blob["rules"]:
        for key in ("id", "country", "category", "pathway", "source", "source_date"):
            assert key in r and r[key] not in (None, ""), f"rule missing {key}: {r}"
        assert r["id"] not in ids, f"duplicate rule id: {r['id']}"
        ids.add(r["id"])


def test_country_requirements_structure():
    blob = _load("country_requirements.json")
    assert VER.match(blob["version"]), blob["version"]
    assert blob.get("source") and blob.get("source_date")
    for country, entry in blob["countries"].items():
        assert "notes" in entry and isinstance(entry["extras"], list), country
        for ex in entry["extras"]:
            assert "name" in ex and "satisfied_by" in ex, (country, ex)
            assert ex["name"], (country, ex)


def test_aps_routing_by_country():
    blob = _load("country_requirements.json")["countries"]

    def needs_aps(c):
        return any("APS" in e["name"] for e in blob[c]["extras"])

    for c in ("India", "China", "Vietnam", "Mongolia"):
        assert needs_aps(c), f"{c} must route through APS"
    for c in ("Syria", "USA", "Turkey"):
        assert not needs_aps(c), f"{c} must not require APS"
