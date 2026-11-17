"""Sourced, dated, VERSIONED policy data (manifesto: data updates, never code deploys).

Approvals bind to these versions; when policy changes, affected approvals
invalidate with a visible delta instead of silently carrying forward.
`set_override` simulates an admin policy update (e.g. a new blocked-account
figure) without touching code or data files.
"""
from __future__ import annotations

import copy
import json
import os

DATA = os.path.join(os.path.dirname(__file__), "..", "data")
_OVERRIDES: dict[str, dict] = {}


def _load(name: str) -> dict:
    with open(os.path.join(DATA, name)) as f:
        return json.load(f)


def set_override(name: str, payload: dict) -> None:
    """Admin policy update. Payload must carry its own version/source/date."""
    _OVERRIDES[name] = copy.deepcopy(payload)


def clear_overrides() -> None:
    _OVERRIDES.clear()


def policy_versions() -> dict[str, str]:
    from .cascade import PROFILE_VERSION as cascade_v
    money = _OVERRIDES.get("money_facts") or _load("money_facts.json")
    return {
        "anabin_rules": _load("anabin_rules.json").get("rules_version", "unversioned"),
        "money_facts": money.get("version", "unversioned"),
        "cascade_profile": cascade_v,
        "consular": _load("consular_missions.json").get("version", "unversioned"),
        "country_requirements": _load("country_requirements.json").get("version", "unversioned"),
        "sla_profile": _load("sla_profile.json").get("version", "unversioned"),
        "form_rules": (_OVERRIDES.get("form_rules") or _load("form_rules.json")).get("version", "unversioned"),
        "language_rules": (_OVERRIDES.get("language_rules") or _load("language_rules.json")).get("version", "unversioned"),
        "outreach_rules": (_OVERRIDES.get("outreach_rules") or _load("outreach_rules.json")).get("version", "unversioned"),
        "agent_graph": (_OVERRIDES.get("agent_graph") or _load("agent_graph.json")).get("version", "unversioned"),
        "write_policy": (_OVERRIDES.get("write_policy") or _load("write_policy.json")).get("version", "unversioned"),
    }


def get_form_rules(prefix: str | None = None) -> list[dict]:
    """Versioned form/lease/registration/permit rules (data, never code). Each row carries its
    statute source; `illustrative` rows are typical practice. Ids are `rule:<key>@<version>`."""
    data = _OVERRIDES.get("form_rules") or _load("form_rules.json")
    ver = data.get("version", "unversioned")
    out = []
    for key, row in (data.get("rules") or {}).items():
        if prefix and not key.startswith(prefix):
            continue
        out.append({**row, "key": key, "id": f"rule:{key}@{ver}", "version": ver})
    return out


def get_form_rule(key: str) -> dict:
    rows = [r for r in get_form_rules() if r["key"] == key]
    return rows[0] if rows else {"key": key, "id": f"rule:{key}@missing", "value": None, "illustrative": True, "version": "missing"}


def get_sla_profile() -> dict:
    return _OVERRIDES.get("sla_profile") or _load("sla_profile.json")


def get_sla(state: str) -> dict:
    """The clock for one lifecycle state: {id, state, expected_days, max_days, note, version}.
    expected_days None => no clock. Data, never code: edit sla_profile.json."""
    prof = get_sla_profile()
    row = (prof.get("states") or {}).get(str(state or "").upper()) or {}
    exp = row.get("expected_days")
    mult = prof.get("stuck_multiplier", 3)
    mx = row.get("max_days") if row.get("max_days") is not None else (exp * mult if exp is not None else None)
    return {"id": f"sla:{str(state).upper()}@{prof.get('version', 'unversioned')}", "state": str(state).upper(),
            "expected_days": exp, "max_days": mx, "note": row.get("note", ""), "version": prof.get("version", "unversioned"),
            "in_table": bool(row)}


def get_money_fact(purpose: str = "BLOCKED_ACCOUNT_STUDY", today: str | None = None) -> dict:
    if today is None:
        from datetime import date as _d
        today = _d.today().isoformat()
    blob = _OVERRIDES.get("money_facts") or _load("money_facts.json")
    facts = sorted([f for f in blob["facts"] if f.get("purpose", purpose) == purpose],
                   key=lambda x: x["effective"])
    current = [f for f in facts if f["effective"] <= today] or facts
    fact = dict(current[-1])
    fact["_policy_version"] = blob.get("version", "unversioned")
    return fact


def get_consular(residence: str) -> dict:
    db = _load("consular_missions.json")
    entry = db["missions"].get(residence, db["fallback"])
    return {**entry, "_policy_version": db.get("version", "unversioned")}


def get_country_extras(country: str) -> list[dict]:
    db = _load("country_requirements.json")
    return list(db.get("countries", {}).get(country, {}).get("extras", []))


# which policy versions each approval scope binds to
SCOPE_POLICIES: dict[str, list[str]] = {
    "ROUTE": ["anabin_rules"],
    "PAYMENT": ["money_facts"],
    "SUBMISSION": ["anabin_rules", "cascade_profile"],
    "VISA": ["money_facts", "consular"],
    "ENROLMENT": ["money_facts"],
}


def get_language_rules() -> list[dict]:
    """Rows of language_rules.json with `key`, `id` (= lang:<key>@<version>) and `version`."""
    data = _OVERRIDES.get("language_rules") or _load("language_rules.json")
    ver = data.get("version", "unversioned")
    out = []
    for key, row in data.get("rules", {}).items():
        out.append({**row, "key": key, "id": f"lang:{key}@{ver}", "version": ver})
    return out


def get_language_rule(key: str) -> dict:
    for r in get_language_rules():
        if r["key"] == key:
            return r
    return {"key": key, "id": f"lang:{key}@missing", "value": None, "unit": "", "source": "", "text": "", "illustrative": True, "version": "missing"}


def get_write_policy() -> dict:
    return _OVERRIDES.get("write_policy") or _load("write_policy.json")

