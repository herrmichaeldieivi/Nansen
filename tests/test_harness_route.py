"""Harness tests — AdmissionRouteAgent (Build 4.5, an EXPLAINS chair).

The route engine decides. The AI narrates "why this route and not the obvious
alternative, what first, what could change it" — citing the engine's rule id.
What 4.5 proves:
  1. Model off ⇒ identical route/steps to Build 3 (plus provenance).
  2. A good clerk explains and cites `hzb:subject_restricted` (or the table
     rule id when a certificate bundle is given); route unchanged.
  3. Rule 7: invented ids stripped → unverified; recommending another route →
     REJECTED (naming the alternative it argues against is allowed).
  4. The model cannot add a step, change the route, or touch the ROUTE gate.
  5. Garbage / outage ⇒ floor.
  6. Spine: `route.proposal` carries the explanation + status, ledger basis
     carries rule_id/reader/prompt_version; confirm_route still binds
     `qualification.hzb_category` + `anabin_rules` and still invalidates on
     drift.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.agents import REGISTRY
from nansen.core.base import AgentContext
from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.harness import HarnessConfig, NullReader, StubReader, harness_for
from nansen.services.eligibility import EligibilityService

AGENT = "AdmissionRouteAgent"

TUB = {"programme_id": "tu-berlin-bsc-cs", "university": "TU Berlin", "field_of_study": "Computer Science",
       "degree": "BSc", "language": "en", "uni_assist": True, "vpd_required": True, "nc": False}
PAYLOAD = {"hzb_category": "SUBJECT_RESTRICTED", "aps_required": False, "programme": TUB,
           "profile": {"education_country": "Syria"}}


def route_clerk(user):
    d = user["engine_decision"]
    rid = d["rule_id"]
    route = d["application_route"]
    alt = "the university portal" if route == "UNI_ASSIST" else "uni-assist"
    expl = (f"Your route is {route.replace('_', '-').lower()} (rule {rid}), not {alt}: TU Berlin routes "
            f"international bachelor applicants through uni-assist, and this programme needs a VPD. "
            f"First step: create the MyAssist account and request the VPD, because it takes 4 to 6 weeks and "
            f"must arrive before the university deadline. What could change it: only a different programme "
            f"or a changed HZB category.")
    findings = []
    if any("VPD" in s for s in user["first_steps"]):
        findings.append({"code": "ROUTE_STEP_ORDER", "severity": "INFO", "document_ref": "route",
                         "message": "VPD must be requested before the university deadline", "confidence": 0.9})
    return {"confidence": 0.9, "needs_human": False, "reason": "explained", "extractions": [],
            "findings": findings, "explanation": expl, "cited_rules": [rid]}


def run_agent(payload, reader=None, config=None):
    harness_for(AGENT, reader=reader if reader is not None else NullReader(), config=config)
    return REGISTRY[AGENT](event_bus=EventBus(), store=None).run(
        AgentContext(application_id="t-app", user_id="t-user", payload=payload))


@pytest.fixture(autouse=True)
def _reset():
    yield
    harness_for(AGENT, reader=NullReader())
    harness_for("QualificationAgent", reader=NullReader())


# ---------------------------------------------------------------- 1. floor
def test_model_off_is_build_3_plus_provenance():
    r = run_agent(PAYLOAD, reader=NullReader())
    assert r.success and r.data["route"] == "UNI_ASSIST"
    assert r.data["decision"]["rule_id"] == "hzb:subject_restricted"
    assert any("VPD" in s for s in r.data["instructions"])
    assert r.data["reading"]["reader"] == "none" and r.data["explanation"] == "" and r.data["explanation_status"] == "none"
    assert r.next_events == ["route.decided", "route.uni_assist"]


def test_floor_unknown_hzb_still_blocks():
    r = run_agent({**PAYLOAD, "hzb_category": "UNKNOWN"}, reader=StubReader(script=route_clerk))
    assert not r.success and r.data["route"] is None and r.data["explanation_status"] in ("none", "ok", "unverified")


def test_floor_studienkolleg_route_and_steps_unchanged():
    r = run_agent({**PAYLOAD, "hzb_category": "STUDIENKOLLEG"}, reader=NullReader())
    assert r.data["route"] == "STUDIENKOLLEG" and any("Feststellungsprüfung" in s for s in r.data["instructions"])


# ---------------------------------------------------------------- 2. voice
def test_ai_explains_and_cites_the_decision_rule():
    r = run_agent(PAYLOAD, reader=StubReader(script=route_clerk))
    assert r.data["route"] == "UNI_ASSIST"                                  # untouched
    assert r.data["explanation_status"] == "ok"
    assert "hzb:subject_restricted" in r.data["explanation"] and r.data["explanation_cites"] == ["hzb:subject_restricted"]
    assert any(f["code"] == "ROUTE_STEP_ORDER" for f in r.data["reading"]["findings"])
    assert "expl=ok" in r.summary


def test_model_sees_decision_flags_and_steps_but_not_the_case_or_gate():
    stub = StubReader(script=route_clerk)
    run_agent({**PAYLOAD, "approvals": ["APR-9"], "case_id": "CASE-1"}, reader=stub)
    sent = json.loads(stub.calls[0]["user"])
    assert set(sent) == {"engine_decision", "programme_flags", "profile", "first_steps", "citable_ids"}
    assert "APR-9" not in stub.calls[0]["user"] and "CASE-1" not in stub.calls[0]["user"]
    assert sent["citable_ids"] == ["hzb:subject_restricted", "programme:tu-berlin-bsc-cs"]


# ---------------------------------------------------------------- 3. cite or be silent
def test_invented_rule_id_is_stripped_and_explanation_unverified():
    def liar(user):
        out = route_clerk(user)
        out["cited_rules"] = ["DAAD-ROUTE-7", "TUB-2026"]
        return out
    r = run_agent(PAYLOAD, reader=StubReader(script=liar))
    assert r.data["route"] == "UNI_ASSIST"
    assert r.data["explanation_status"] == "unverified"
    assert r.data["reading"]["cited_rules"] == [] and set(r.data["reading"]["uncited"]) == {"DAAD-ROUTE-7", "TUB-2026"}
    assert r.data["reading"]["needs_human"] is True


def test_citing_only_the_programme_id_is_not_enough():
    def half(user):
        out = route_clerk(user)
        out["cited_rules"] = ["programme:tu-berlin-bsc-cs"]              # real id, but not the decision rule
        return out
    r = run_agent(PAYLOAD, reader=StubReader(script=half))
    assert r.data["explanation_status"] == "unverified:does_not_cite_decision_rule"


def test_naming_the_alternative_is_fine_recommending_it_is_rejected():
    ok = run_agent(PAYLOAD, reader=StubReader(script=route_clerk))       # says "not the university portal"
    assert ok.data["explanation_status"] == "ok"

    def overreach(user):
        out = route_clerk(user)
        out["explanation"] = ("Honestly you should apply via TU Berlin portal directly and skip uni-assist; "
                              "it is faster. Rule hzb:subject_restricted.")
        return out
    r = run_agent(PAYLOAD, reader=StubReader(script=overreach))
    assert r.data["route"] == "UNI_ASSIST"                                 # engine untouched
    assert r.data["explanation"] == "" and r.data["explanation_status"] == "rejected:names_other_route"


def test_studienkolleg_explanation_may_mention_uni_assist_as_the_channel():
    def sk(user):
        out = route_clerk(user)
        out["explanation"] = ("Your route is Studienkolleg (rule hzb:studienkolleg): with this grade you first "
                              "pass the Feststellungsprüfung. Apply to the Studienkolleg via uni-assist, as most states require.")
        out["cited_rules"] = ["hzb:studienkolleg"]
        return out
    r = run_agent({**PAYLOAD, "hzb_category": "STUDIENKOLLEG"}, reader=StubReader(script=sk))
    assert r.data["route"] == "STUDIENKOLLEG" and r.data["explanation_status"] == "ok"


# ---------------------------------------------------------------- 4. the model never decides
def test_model_cannot_add_steps_or_change_route():
    def pushy(user):
        out = route_clerk(user)
        out["findings"].append({"code": "ROUTE_OVERRIDE", "severity": "BLOCK", "document_ref": "route",
                                "message": "should be DIRECT; also add step: pay agent fee €500", "confidence": 0.99})
        return out
    before = run_agent(PAYLOAD, reader=NullReader()).data["instructions"]
    r = run_agent(PAYLOAD, reader=StubReader(script=pushy))
    assert r.success and r.data["route"] == "UNI_ASSIST" and r.data["instructions"] == before
    assert all("€500" not in s for s in r.data["instructions"])


def test_low_confidence_keeps_route_and_marks_explanation_unverified():
    stub = StubReader(default={"confidence": 0.2, "needs_human": False, "reason": "unsure", "extractions": [],
                               "findings": [], "explanation": "Rule hzb:subject_restricted → uni-assist.",
                               "cited_rules": ["hzb:subject_restricted"]})
    r = run_agent(PAYLOAD, reader=stub, config=HarnessConfig(threshold=0.75))
    assert r.data["route"] == "UNI_ASSIST" and r.data["reading"]["needs_human"] and r.data["explanation_status"] == "unverified"


# ---------------------------------------------------------------- 5. degrade
@pytest.mark.parametrize("bad", ["", "nope"])
def test_garbage_is_the_floor(bad):
    r = run_agent(PAYLOAD, reader=StubReader(default=bad))
    assert r.success and r.data["route"] == "UNI_ASSIST" and r.data["reading"]["reader"] == "none" and r.data["explanation"] == ""


def test_wrong_types_in_valid_json_yield_no_explanation():
    r = run_agent(PAYLOAD, reader=StubReader(default="{\"explanation\": [1,2], \"cited_rules\": 3}"))
    assert r.success and r.data["route"] == "UNI_ASSIST"
    assert r.data["explanation"] == "" and r.data["explanation_status"] == "none" and r.data["reading"]["needs_human"]


def test_outage_is_the_floor():
    r = run_agent(PAYLOAD, reader=StubReader(fail=True))
    assert r.success and r.data["route"] == "UNI_ASSIST" and r.data["reading"]["reader"] == "none"


# ---------------------------------------------------------------- 6. through the spine
def _case_selected(cases):
    cid = cases.create(student={"full_name": "Layal Haddad", "education_country": "Syria", "gpa_percent": 82.0},
                       programme_id="tu-berlin-bsc-cs").case_id
    el = EligibilityService(cases)
    assert el.assess(cid, {"country": "Syria", "title": "Al-Shahada Al-Thanawiyya", "gpa_percent": 82.0})["ok"]
    assert el.discover(cid, field="Computer Science")["ok"] and el.select(cid, "tu-berlin-bsc-cs")["ok"]
    return cid, el


def test_spine_proposal_carries_explanation_and_basis_provenance():
    cases = CaseStore(bus=EventBus())
    cid, el = _case_selected(cases)
    harness_for(AGENT, reader=StubReader(script=route_clerk))
    r = el.classify(cid)
    assert r["ok"] and r["explanation_status"] == "ok" and "hzb:subject_restricted" in r["explanation"]
    case = cases.get(cid)
    prop = case.route.proposal
    assert prop["application_route"] == "UNI_ASSIST" and prop["rule_id"] == "hzb:subject_restricted"
    assert prop["explanation_status"] == "ok" and prop["explanation_cites"] == ["hzb:subject_restricted"]
    assert case.route.confirmed is None                                    # still a proposal: the gate is untouched
    basis = case.events[-1].data["basis"]
    assert basis["engine"] == "AdmissionRouteEngine" and basis["rule_id"] == "hzb:subject_restricted"
    assert basis["reader"] == "stub" and basis["prompt_version"] and basis["cited"] == ["hzb:subject_restricted"]


def test_spine_rejected_explanation_never_reaches_the_proposal_text():
    cases = CaseStore(bus=EventBus())
    cid, el = _case_selected(cases)

    def overreach(user):
        out = route_clerk(user)
        out["explanation"] = "You should apply via TU Berlin portal directly. hzb:subject_restricted"
        return out
    harness_for(AGENT, reader=StubReader(script=overreach))
    r = el.classify(cid)
    assert r["ok"] and r["explanation"] == "" and r["explanation_status"] == "rejected:names_other_route"
    assert cases.get(cid).route.proposal["explanation"] == ""
    assert cases.get(cid).events[-1].data["basis"]["explanation_status"] == "rejected:names_other_route"


def test_route_gate_unchanged__confirm_binds_hzb_and_rules_and_invalidates_on_drift():
    from nansen.core import policy
    cases = CaseStore(bus=EventBus())
    cid, el = _case_selected(cases)
    owner = f"student:{cases.get(cid).student.student_id}"
    harness_for(AGENT, reader=StubReader(script=route_clerk))
    assert el.classify(cid)["ok"]
    # happy path signs and lands
    r = el.confirm_route(cid, lambda ap: owner)
    assert r["ok"] and r["route"] == "UNI_ASSIST" and cases.get(cid).status == "ADMISSION_ROUTE_DETERMINED"
    assert cases.get(cid).route.confirmed["route"] == "UNI_ASSIST"
    assert "explanation" not in cases.get(cid).route.confirmed              # the confirmed record is the engine's, not the model's
    # drift path: same flow on a fresh case, table moves under the pen
    cases2 = CaseStore(bus=EventBus())
    cid2, el2 = _case_selected(cases2)
    owner2 = f"student:{cases2.get(cid2).student.student_id}"
    assert el2.classify(cid2)["ok"]
    orig = policy._load

    def bumped(name):
        d = orig(name)
        return {**d, "rules_version": "2026.09.9"} if name == "anabin_rules.json" else d

    def approver(ap):
        assert ap.bound_paths["qualification.hzb_category"] == "SUBJECT_RESTRICTED"
        assert ap.bound_policy["anabin_rules"] == "2026.09.1"
        policy._load = bumped
        return owner2
    try:
        r2 = el2.confirm_route(cid2, approver)
    finally:
        policy._load = orig
    assert not r2["ok"] and any(d["path"] == "policy:anabin_rules" for d in r2["delta"])
