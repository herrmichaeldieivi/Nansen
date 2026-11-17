"""pytest suite — Build 2 OS pieces: route engine, cascade, preflight,
failures, spine, lifecycle gates, dated data."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.agents import REGISTRY
from nansen.core.base import AgentContext
from nansen.core.bus import EventBus
from nansen.core.cascade import build_cascade
from nansen.core.failures import advise, classify_rejection
from nansen.core.preflight import run_preflight
from nansen.core.route_engine import decide, from_hzb
from nansen.core.case import CaseMutation
from nansen.core.case_store import CaseStore, SpineRejected
from nansen.core.store import Store


def call(name, payload, app="os-app", user="os-user", store=None):
    ag = REGISTRY[name](event_bus=EventBus(), store=store or Store())
    return ag.run(AgentContext(application_id=app, user_id=user, payload=payload))


# ---- route engine ----
def test_engine_syria_subject_restricted_explained():
    d = decide(country="Syria", qualification="Al-Shahada Al-Thanawiyya",
               graduation_year=2020, gpa_percent=82.0)
    assert d.verdict.value == "DIRECT_SUBJECT_RESTRICTED"
    assert d.confidence == "high" and d.source and d.source_date and d.rule_id
    assert d.application_route == "UNI_ASSIST"


def test_engine_india_studienkolleg_aps():
    d = decide(country="India", qualification="Senior Secondary (CBSE)", gpa_percent=88.0)
    assert d.verdict.value == "STUDIENKOLLEG"
    assert any("APS" in s for s in d.supporting_documents)


def test_engine_usa_without_sat_needs_prior_study():
    d = decide(country="USA", qualification="High School Diploma", gpa_percent=85.0)
    assert d.verdict.value == "PRIOR_STUDY_REQUIRED"
    assert d.conditions and d.application_route is None


def test_engine_nigeria_prior_study_upgrades():
    d = decide(country="Nigeria", qualification="SSCE (WAEC)", gpa_percent=70.0,
               previous_university_study={"semesters": 4, "relevant": True})
    assert d.verdict.value == "DIRECT_SUBJECT_RESTRICTED"


def test_engine_medicine_is_special_procedure():
    d = decide(country="France", qualification="Baccalauréat",
               programme={"field_of_study": "Medicine", "nc_required": True,
                          "application_route": "HOCHSCHULSTART", "university": "Heidelberg"})
    assert d.verdict.value == "SPECIAL_PROCEDURE"
    assert d.application_route == "HOCHSCHULSTART"


def test_engine_unknown_flagged():
    d = decide(country="Atlantis", qualification="???")
    assert d.verdict.value == "UNKNOWN_REQUIRES_REVIEW"
    assert "counsellor" in d.reason


def test_engine_from_hzb_mapping():
    assert from_hzb("STUDIENKOLLEG", {}).verdict.value == "STUDIENKOLLEG"
    assert from_hzb("NOPE", {}).verdict.value == "UNKNOWN_REQUIRES_REVIEW"


def test_route_agent_uses_engine_and_blocks_prior_study():
    r = call("AdmissionRouteAgent", {"certificate": {"country": "USA", "title": "High School Diploma",
                                                     "gpa_percent": 85.0}, "programme": {}})
    assert not r.success and r.data["decision"]["verdict"] == "PRIOR_STUDY_REQUIRED"


# ---- cascade ----
def test_cascade_upstream_buffers():
    nodes = build_cascade("2026-07-15", "upstream", route="UNI_ASSIST")
    by_type = {n.type: n for n in nodes}
    assert by_type["UNI_ASSIST_SUBMISSION"].due_date == "2026-05-16"
    assert by_type["APPLICATION"].kind == "hard"
    assert "VPD_REQUEST" in by_type and by_type["VPD_REQUEST"].depends_on


def test_cascade_direct_drops_vpd_and_ua():
    types = {n.type for n in build_cascade("2026-07-15", "upstream", route="DIRECT")}
    assert "VPD_REQUEST" not in types and "UNI_ASSIST_SUBMISSION" not in types
    assert "APPLICATION" in types


def test_cascade_aps_adds_early_node():
    types = {n.type for n in build_cascade("2026-07-15", "upstream", aps_required=True)}
    assert "APS_CERTIFICATE" in types


def test_cascade_downstream_post_admission():
    nodes = build_cascade("2026-08-01", "downstream")
    by_type = {n.type: n for n in nodes}
    assert by_type["ENROLMENT"].due_date == "2026-10-30"
    assert by_type["VISA_SUBMISSION"].kind == "external"


# ---- preflight ----
def _good_bundle():
    return {"profile": {"full_name": "Layla Haddad", "birthdate": "2002-05-01", "email": "a@b.c"},
            "hzb_category": "SUBJECT_RESTRICTED",
            "programme": {"programme_id": "x", "university": "TU Berlin", "application_route": "UNI_ASSIST",
                          "vpd_required": True, "certification": {"translation": "certified"}},
            "route": "UNI_ASSIST",
            "documents": [{"type": "Passport", "holder_name": "Layla Haddad", "file_url": "v", "checksum": "c"},
                          {"type": "DegreeCertificate", "file_url": "v", "checksum": "c"},
                          {"type": "Transcript", "file_url": "v", "checksum": "c"}],
            "translations": [{"type": "Transcript", "certified": True}],
            "fee_paid": True, "vpd_id": "VPD-1", "final_deadline": "2026-07-15",
            "language": {"status": "READY"}, "today": "2026-04-01"}


def test_preflight_passes_good_bundle():
    assert run_preflight(_good_bundle())["passed"] is True


def test_preflight_catches_name_fee_vpd():
    b = _good_bundle()
    b["documents"][0]["holder_name"] = "Someone Else"
    b["fee_paid"] = False
    b["vpd_id"] = None
    pf = run_preflight(b)
    assert not pf["passed"]
    names = {f["check"] for f in pf["failures"]}
    assert {"name_matches_passport", "fee_ready", "vpd_if_required"} <= names


# ---- failures ----
def test_failure_playbook_and_classify():
    assert len(advise("E")["recovery"]) >= 5
    assert classify_rejection("below the NC ranking cutoff")["class"] == "NC_COMPETITIVE"
    assert classify_rejection("submitted after deadline")["class"] == "LATE"


# ---- spine ----
def test_spine_single_write_path_and_gate():
    cases = CaseStore(bus=EventBus())
    case = cases.create(student={"full_name": "S"}, programme_id="tu-berlin-bsc-cs")
    assert case.status == "PROSPECT" and case.version == 1
    owner = f"student:{case.student.student_id}"
    out = cases.apply(CaseMutation(case_id=case.case_id, actor=owner, event="case.noted",
                                   patch={"tickets": [{"issue": "x"}]}, expected_version=1))
    assert out.case.version == 2 and len(out.case.events) == 2
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(case_id=case.case_id, actor=owner, event="case.noted",
                                 patch={"enrolment.matriculation_number": "1"},
                                 expected_version=2))
    # WS1 refuses the owner's write to a CONFIRMED path before the gate runs.
    assert e.value.details["rule"] == "R-WRITE-POLICY"
    assert cases.consistency_scan()["clean"]


# ---- lifecycle gates ----
def test_lifecycle_enrolment_gate():
    bus, store = EventBus(), Store()
    cm = REGISTRY["CaseManagerAgent"](event_bus=bus, store=store)
    r = cm.run(AgentContext(application_id="g", user_id="u",
                             payload={"event": "enrolment.completed",
                                      "case": {"state": "ANMELDUNG", "facts": {}},
                                      "admission_letter": True}))
    assert r.status.value == "NEEDS_INPUT" and "m10_receipt" in r.data["missing"]


def test_lifecycle_remediation_loop():
    bus, store = EventBus(), Store()
    cm = REGISTRY["CaseManagerAgent"](event_bus=bus, store=store)
    r1 = cm.run(AgentContext(application_id="g", user_id="u",
                              payload={"event": "documents.qc_failed",
                                       "case": {"state": "UNDER_REVIEW", "facts": {}}}))
    assert r1.data["state"] == "REMEDIATION"
    r2 = cm.run(AgentContext(application_id="g", user_id="u",
                              payload={"event": "documents.validated",
                                       "case": {"state": "REMEDIATION", "facts": {}},
                                       "qc_status": "PASS"}))
    assert r2.data["state"] == "UNDER_REVIEW"


def test_lifecycle_vpd_issued_branches():
    bus, store = EventBus(), Store()
    cm = REGISTRY["CaseManagerAgent"](event_bus=bus, store=store)
    r = cm.run(AgentContext(application_id="g", user_id="u",
                             payload={"event": "uniassist.decided",
                                      "case": {"state": "APPLICATION_SUBMITTED", "facts": {}},
                                      "ua_status": "VPD_ISSUED"}))
    assert r.data["state"] == "VPD_RECEIVED"


# ---- dated data ----
def test_consular_syria_accepts_list_dated():
    r = call("ConsularRoutingAgent", {"residence_country": "Syria", "nationality": "Syrian"})
    assert "German Embassy Amman" in r.data["accepts"] and r.data["source_date"] == "2026-09"


def test_finance_uses_dated_fact():
    r = call("FinanceAgent", {"amount_provided": 11904})
    assert r.data["fact"]["source"].startswith("Make it in Germany")
    assert r.data["fact"]["effective"] == "2026-01-01"


def test_vault_country_overlay_adds_aps():
    store = Store()
    r = call("DocumentVaultAgent", {"files": [{"type": "Passport", "language": "en"}],
                                    "route": "UNI_ASSIST", "country": "India"}, store=store)
    assert "APS certificate" in r.data["checklist"]["missing"]


def test_vault_country_variants_satisfied_by_base_types():
    store = Store()
    r = call("DocumentVaultAgent",
             {"files": [{"type": t, "language": "en"} for t in
                        ["Passport", "DegreeCertificate", "Transcript", "LanguageCertificate", "CV"]],
              "route": "UNI_ASSIST", "country": "India"}, store=store)
    missing = r.data["checklist"]["missing"]
    assert "Class X board certificate" not in missing  # covered by DegreeCertificate
    assert "Class XII mark sheets" not in missing      # covered by Transcript
    assert "APS certificate" in missing                # genuinely separate upload
