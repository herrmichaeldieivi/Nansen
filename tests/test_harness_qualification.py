"""Harness tests — QualificationAgent (Build 4.4, first READS-AND-EXPLAINS chair).

The shape is different from the Documents Desk. Here the danger is not a
missed page — it is a fluent, confident, WRONG sentence about eligibility.
What 4.4 proves:
  1. The rules engine is the floor and the ONLY classifier. Model off ⇒
     identical output to Build 3 (plus provenance).
  2. The AI explains the MATCHED rule to the student and must CITE it.
  3. Rule 7 — cite or be silent: invented rule ids are stripped and the
     explanation marked unverified; an explanation naming a category the
     engine did not produce is REJECTED outright.
  4. The AI can never change the category — not by explanation, not by
     extraction, not by finding. Declared-vs-printed differences surface as
     proposals + WARN, never as a re-classification.
  5. Garbage / outage ⇒ floor.
  6. Through the spine: the case stores the explanation with its status and
     the rule id / rules version in the ledger basis; ROUTE approval still
     binds to anabin_rules — a rules bump still invalidates it (unchanged).
"""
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

AGENT = "QualificationAgent"

LAYAL_CERT = {"country": "Syria", "year": 2020, "title": "Al-Shahada Al-Thanawiyya", "gpa_percent": 82.0,
              "subjects": ["Maths", "Physics"],
              "content": "الشهادة الثانوية العامة — الفرع العلمي — ليال حداد — المجموع 82.4% — دمشق 2020"}


def good_clerk(user):
    """Reads the text, explains the matched row, cites it."""
    rows = {r["id"]: r for r in user["rule_rows"]}
    rid = user["engine_result"]["matched_rule_id"]
    cat = user["engine_result"]["category"]
    findings = []
    declared = user["declared_certificate"]
    if declared.get("gpa_percent") not in (None, "") and "82.4" in user["certificate_text"] and float(declared["gpa_percent"]) != 82.4:
        findings.append({"code": "DECLARED_VS_PRINTED", "severity": "WARN", "document_ref": "certificate",
                         "message": "declared 82.0, certificate prints 82.4%", "confidence": 0.9})
    expl = (f"Your Syrian Thanawiyya (scientific stream) is listed under rule {rid}. With a grade at or above "
            f"{rows[rid].get('min_gpa')}% it gives {cat.replace('_', ' ').lower()} access: you can apply to programmes related "
            f"to your school subjects. Next step: confirm the programme is in your subject group and prepare "
            f"certified translations. This table is an illustrative extract — verify with anabin or uni-assist.")
    return {"confidence": 0.9, "needs_human": False, "reason": "read + explained",
            "extractions": [{"ref": "certificate", "detected_type": "DegreeCertificate", "country": "Syria", "year": "2020",
                             "stream": "scientific", "grade": "82.4%", "holder_name": "ليال حداد", "language": "ar",
                             "confidence": 0.9}],
            "findings": findings, "explanation": expl, "cited_rules": [rid]}


def run_agent(payload, reader=None, config=None):
    harness_for(AGENT, reader=reader if reader is not None else NullReader(), config=config)
    return REGISTRY[AGENT](event_bus=EventBus(), store=None).run(
        AgentContext(application_id="t-app", user_id="t-user", payload=payload))


@pytest.fixture(autouse=True)
def _reset():
    yield
    harness_for(AGENT, reader=NullReader())


# ---------------------------------------------------------------- 1. floor
def test_model_off_is_build_3_plus_provenance():
    r = run_agent({"certificate": LAYAL_CERT}, reader=NullReader())
    assert r.success and r.data["hzb_category"] == "SUBJECT_RESTRICTED"
    assert r.data["rule_id"] == "SY-THAN" and r.data["rules_version"] == "2026.09.1"
    assert r.data["reading"]["reader"] == "none" and r.data["explanation"] == "" and r.data["explanation_status"] == "none"
    assert r.next_events == ["qualification.done"]


def test_floor_low_gpa_still_goes_studienkolleg():
    r = run_agent({"certificate": {**LAYAL_CERT, "gpa_percent": 55}}, reader=NullReader())
    assert r.data["hzb_category"] == "STUDIENKOLLEG" and "below" in r.data["notes"]


def test_floor_unknown_certificate_still_blocks_for_a_human():
    r = run_agent({"certificate": {"country": "Atlantis", "title": "???", "gpa_percent": 90}}, reader=StubReader(script=good_clerk))
    assert not r.success and r.data["hzb_category"] == "UNKNOWN" and r.data["needs_human_review"]


def test_floor_flags_country_only_match_and_illustrative_rows():
    r = run_agent({"certificate": {"country": "Syria", "title": "Some Other Paper", "gpa_percent": 80}}, reader=NullReader())
    codes = {f["code"] for f in r.data["reading"]["findings"]}
    assert "RULE_MATCHED_BY_COUNTRY_ONLY" in codes
    assert "RULE_ILLUSTRATIVE" not in codes                                 # SY rows were corroborated in F-4
    r = run_agent({"certificate": {"country": "Egypt", "title": "Thanawiyya Amma", "gpa_percent": 80}}, reader=NullReader())
    codes = {f["code"] for f in r.data["reading"]["findings"]}
    assert "RULE_ILLUSTRATIVE" in codes and "RULE_MATCHED_BY_COUNTRY_ONLY" not in codes
    assert r.data["rule_illustrative"] is True


# ---------------------------------------------------------------- 2. voice
def test_ai_explains_and_cites_the_matched_rule():
    r = run_agent({"certificate": LAYAL_CERT}, reader=StubReader(script=good_clerk))
    assert r.data["hzb_category"] == "SUBJECT_RESTRICTED"                 # unchanged by the model
    assert r.data["explanation_status"] == "ok"
    assert "SY-THAN" in r.data["explanation"] and r.data["explanation_cites"] == ["SY-THAN"]
    assert r.data["reading"]["proposed"]["grade"] == "82.4%"               # a proposal, not the record
    assert r.data["reading"]["confirmed"] is False
    assert any(f["code"] == "DECLARED_VS_PRINTED" for f in r.data["reading"]["findings"])


def test_model_only_sees_rows_for_that_country_and_no_case():
    stub = StubReader(script=good_clerk)
    run_agent({"certificate": LAYAL_CERT, "approvals": ["APR-1"]}, reader=stub)
    import json
    sent = json.loads(stub.calls[0]["user"])
    assert {r["country"] for r in sent["rule_rows"]} == {"Syria"}
    assert "APR-1" not in stub.calls[0]["user"] and "engine_result" in sent


# ---------------------------------------------------------------- 3. cite or be silent
def test_invented_rule_id_is_stripped_and_explanation_unverified():
    def liar(user):
        out = good_clerk(user)
        out["cited_rules"] = ["SY-THAN-2019", "ANABIN-§4"]            # neither exists
        return out
    r = run_agent({"certificate": LAYAL_CERT}, reader=StubReader(script=liar))
    assert r.data["hzb_category"] == "SUBJECT_RESTRICTED"
    assert r.data["explanation_status"] == "unverified"
    assert r.data["reading"]["cited_rules"] == [] and set(r.data["reading"]["uncited"]) == {"SY-THAN-2019", "ANABIN-§4"}
    assert r.data["reading"]["needs_human"] is True
    assert r.data["explanation_cites"] == []


def test_explanation_without_any_citation_is_unverified():
    def vague(user):
        out = good_clerk(user)
        out["cited_rules"] = []
        return out
    r = run_agent({"certificate": LAYAL_CERT}, reader=StubReader(script=vague))
    assert r.data["explanation_status"] == "unverified" and r.data["reading"]["needs_human"]


def test_explanation_naming_another_category_is_rejected():
    def overreach(user):
        out = good_clerk(user)
        out["explanation"] = ("Good news: with 82% your Thanawiyya counts as direct general access, so you can apply "
                              "to any programme. Cited SY-THAN.")
        return out
    r = run_agent({"certificate": LAYAL_CERT}, reader=StubReader(script=overreach))
    assert r.data["hzb_category"] == "SUBJECT_RESTRICTED"                 # engine untouched
    assert r.data["explanation"] == ""                                     # the sentence never reaches the student
    assert r.data["explanation_status"] == "rejected:names_other_category"
    assert "expl=rejected" in r.summary


def test_explanation_that_skips_the_matched_rule_is_unverified():
    def wrong_row(user):
        out = good_clerk(user)
        out["cited_rules"] = ["SY-BAC"]                                    # exists for Syria, but not the matched row
        out["explanation"] = "Under SY-BAC your certificate gives subject restricted access."
        return out
    r = run_agent({"certificate": LAYAL_CERT}, reader=StubReader(script=wrong_row))
    assert r.data["explanation_status"] == "unverified:does_not_cite_matched_rule"
    assert r.data["reading"]["cited_rules"] == ["SY-BAC"]                  # a real id: kept, but not the right one


# ---------------------------------------------------------------- 4. the model never classifies
def test_extraction_cannot_change_the_category():
    def upgrader(user):
        out = good_clerk(user)
        out["extractions"][0]["grade"] = "99%"
        out["extractions"][0]["detected_type"] = "Abitur"
        out["findings"].append({"code": "CATEGORY_OVERRIDE", "severity": "BLOCK", "document_ref": "certificate",
                                "message": "should be DIRECT_GENERAL", "confidence": 0.99})
        return out
    r = run_agent({"certificate": {**LAYAL_CERT, "gpa_percent": 55}}, reader=StubReader(script=upgrader))
    assert r.data["hzb_category"] == "STUDIENKOLLEG"                       # engine: 55 < 70
    assert r.data["reading"]["proposed"]["grade"] == "99%"                 # recorded as a proposal…
    assert r.success                                                       # …and a BLOCK finding does not block classification


def test_low_confidence_forces_needs_human_but_keeps_the_classification():
    stub = StubReader(default={"confidence": 0.3, "needs_human": False, "reason": "blurry", "extractions": [],
                               "findings": [], "explanation": "Rule SY-THAN applies.", "cited_rules": ["SY-THAN"]})
    r = run_agent({"certificate": LAYAL_CERT}, reader=stub, config=HarnessConfig(threshold=0.75))
    assert r.data["hzb_category"] == "SUBJECT_RESTRICTED"
    assert r.data["reading"]["needs_human"] and r.data["explanation_status"] == "unverified"


# ---------------------------------------------------------------- 5. degrade
@pytest.mark.parametrize("bad", ["", "no json here", "{\"cited_rules\": \"SY-THAN\", \"explanation\": 5, \"findings\": {}}"])
def test_garbage_is_the_floor(bad):
    r = run_agent({"certificate": LAYAL_CERT}, reader=StubReader(default=bad))
    assert r.success and r.data["hzb_category"] == "SUBJECT_RESTRICTED"
    assert r.data["reading"]["reader"] == "none" and r.data["explanation"] == ""


def test_outage_is_the_floor():
    r = run_agent({"certificate": LAYAL_CERT}, reader=StubReader(fail=True))
    assert r.success and r.data["hzb_category"] == "SUBJECT_RESTRICTED" and r.data["reading"]["reader"] == "none"


# ---------------------------------------------------------------- 6. through the spine
def test_spine_stores_explanation_with_status_and_rule_in_basis():
    cases = CaseStore(bus=EventBus())
    cid = cases.create(student={"full_name": "Layal Haddad", "education_country": "Syria", "gpa_percent": 82.0},
                       programme_id="tu-berlin-bsc-cs").case_id
    harness_for(AGENT, reader=StubReader(script=good_clerk))
    r = EligibilityService(cases).assess(cid, LAYAL_CERT)
    assert r["ok"] and r["hzb"] == "SUBJECT_RESTRICTED" and r["explanation_status"] == "ok"
    case = cases.get(cid)
    q = case.qualification
    assert q.hzb_category == "SUBJECT_RESTRICTED"
    assert getattr(q, "explanation_status") == "ok" and "SY-THAN" in getattr(q, "explanation")
    assert "content" not in q.certificate                                   # raw text is not stored on the case
    basis = case.events[-1].data["basis"]
    assert basis["rule_id"] == "SY-THAN" and basis["rules_version"] == "2026.09.1"
    assert basis["reader"] == "stub" and basis["cited"] == ["SY-THAN"] and basis["prompt_version"]


def test_spine_rejected_explanation_is_kept_for_audit_but_empty_for_student():
    cases = CaseStore(bus=EventBus())
    cid = cases.create(student={"full_name": "L", "education_country": "Syria", "gpa_percent": 82.0}).case_id

    def overreach(user):
        out = good_clerk(user)
        out["explanation"] = "This is direct general access. SY-THAN."
        return out
    harness_for(AGENT, reader=StubReader(script=overreach))
    r = EligibilityService(cases).assess(cid, LAYAL_CERT)
    assert r["ok"] and r["explanation"] == "" and r["explanation_status"] == "rejected:names_other_category"
    assert cases.get(cid).events[-1].data["basis"]["explanation_status"] == "rejected:names_other_category"


def test_route_approval_still_binds_to_rules_version_unchanged():
    """4.4 adds a voice; it must not loosen the ROUTE gate. A rules bump between
    request and signing still invalidates the approval (Build 3 behaviour)."""
    from nansen.core import policy
    cases = CaseStore(bus=EventBus())
    cid = cases.create(student={"full_name": "L", "education_country": "Syria", "gpa_percent": 82.0},
                       programme_id="tu-berlin-bsc-cs").case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    harness_for(AGENT, reader=StubReader(script=good_clerk))
    el = EligibilityService(cases)
    assert el.assess(cid, LAYAL_CERT)["ok"]
    assert el.discover(cid, field="Computer Science")["ok"] and el.select(cid, "tu-berlin-bsc-cs")["ok"]
    assert el.classify(cid)["ok"]
    orig = policy._load

    def bumped(name):
        d = orig(name)
        return {**d, "rules_version": "2026.09.9"} if name == "anabin_rules.json" else d

    def approver(ap):
        assert ap.bound_policy["anabin_rules"] == "2026.09.1"
        policy._load = bumped                                              # the table moves under the pen
        return owner
    try:
        r = el.confirm_route(cid, approver)
    finally:
        policy._load = orig
    assert not r["ok"] and any(d["path"] == "policy:anabin_rules" for d in r["delta"])
    assert cases.get(cid).status != "ADMISSION_ROUTE_DETERMINED"
