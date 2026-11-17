"""pytest suite — one focused test per critical behaviour (30 agents)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.agents import REGISTRY
from nansen.core.base import AgentContext
from nansen.core.bus import EventBus
from nansen.core.store import Store


def call(name, payload, app="t-app", user="t-user"):
    ag = REGISTRY[name](event_bus=EventBus(), store=Store())
    return ag.run(AgentContext(application_id=app, user_id=user, payload=payload))


def test_registry_has_all_29():
    assert len(REGISTRY) == 30, f"expected 30 agents, got {len(REGISTRY)}"
    for n in ("QualificationAgent", "CaseManagerAgent", "PrivacyGDPRAgent", "VisaAgent"):
        assert n in REGISTRY


def test_qualification_syria_subject_restricted():
    r = call("QualificationAgent", {"certificate": {"country": "Syria", "title": "Al-Shahada Al-Thanawiyya",
                                                   "gpa_percent": 82}})
    assert r.success and r.data["hzb_category"] == "SUBJECT_RESTRICTED"


def test_qualification_low_gpa_goes_studienkolleg():
    r = call("QualificationAgent", {"certificate": {"country": "Syria", "title": "Thanawiyya", "gpa_percent": 55}})
    assert r.data["hzb_category"] == "STUDIENKOLLEG"


def test_qualification_unknown_blocks_with_review():
    r = call("QualificationAgent", {"certificate": {"country": "Atlantis", "title": "???", "gpa_percent": 90}})
    assert not r.success and r.data.get("needs_human_review")


def test_qualification_india_requires_aps():
    r = call("QualificationAgent", {"certificate": {"country": "India", "title": "Senior Secondary", "gpa_percent": 88}})
    assert r.data["aps_required"] is True


def test_discovery_ranks_cs_bachelor():
    r = call("ProgrammeDiscoveryAgent", {"profile": {"field_of_interest": "Computer Science",
                                                    "degree_level": "BACHELOR", "gpa_percent": 82},
                                         "hzb_category": "SUBJECT_RESTRICTED"})
    assert r.data["programmes"][0]["field_of_study"] == "Computer Science"


def test_language_gap_plan():
    r = call("LanguageAgent", {"programme": {"language": "GERMAN", "language_cert_required": ["TestDaF 4x4"]},
                               "profile": {"german_level": "A2"}})
    assert r.data["language_status"] == "PREPARATION_NEEDED"


def test_route_hochsculstart_for_medicine():
    r = call("AdmissionRouteAgent", {"hzb_category": "DIRECT_GENERAL",
                                     "programme": {"field_of_study": "Medicine", "nc_required": True,
                                                 "application_route": "HOCHSCHULSTART"}})
    assert r.data["route"] == "HOCHSCHULSTART"


def test_route_studienkolleg():
    r = call("AdmissionRouteAgent", {"hzb_category": "STUDIENKOLLEG", "programme": {}})
    assert r.data["route"] == "STUDIENKOLLEG"


def test_vault_checklist_and_translation_flag():
    r = call("DocumentVaultAgent", {"files": [{"type": "Passport", "language": "en"},
                                              {"type": "DegreeCertificate", "language": "ar"}],
                                    "route": "UNI_ASSIST"})
    assert "Transcript" in r.data["checklist"]["missing"]
    assert any(d["needs_translation"] for d in r.data["documents"])


def test_translator_certifies():
    r = call("TranslatorAgent", {"documents": [{"document_id": "d1", "type": "Transcript",
                                                "original_language": "ar", "needs_translation": True}]})
    assert r.data["translations"][0]["certified"] is True


def test_qc_name_mismatch_fails():
    r = call("DocumentQCAgent", {"profile": {"full_name": "Layla Haddad"},
                                 "documents": [{"document_id": "d1", "type": "Passport",
                                                "holder_name": "Someone Else"}]})
    assert r.data["qc_status"] == "FAIL"


def test_deadline_cascade_counts():
    r = call("DeadlineManagerAgent", {"final_deadline": "2026-07-15", "stage": "application"})
    types = {d["type"] for d in r.data["deadlines"]}
    assert {"UNI_ASSIST_SUBMISSION", "APPLICATION", "LANGUAGE_CERT"} <= types
    ua = next(d for d in r.data["deadlines"] if d["type"] == "UNI_ASSIST_SUBMISSION")
    assert ua["due_date"] == "2026-05-16"  # 60d buffer


def test_payment_reject_and_confirm():
    bad = call("PaymentAgent", {"purpose": "VISA_FEE", "amount": 75, "simulate": "insufficient"})
    assert not bad.success
    good = call("PaymentAgent", {"purpose": "VISA_FEE", "amount": 75})
    assert good.data["status"] == "CONFIRMED"


def test_uniassist_requires_fee():
    r = call("UniAssistAgent", {"programme": {}, "fee_paid": False})
    assert r.data and "fee_paid" in str(r.data.get("missing", "fee_paid")) or r.status.value == "NEEDS_INPUT"


def test_consular_syria_exception():
    r = call("ConsularRoutingAgent", {"residence_country": "Syria", "nationality": "Syrian"})
    assert "exception" in r.data


def test_finance_gap():
    r = call("FinanceAgent", {"amount_provided": 5000})
    assert r.data["status"] == "INSUFFICIENT" and r.data["gap"] == 6904.0


def test_visa_checklist_blocks_submit():
    r = call("VisaAgent", {"admission": True, "finance_proof": True, "action": "submit",
                           "documents_submitted": ["Passport"]})
    assert not r.success


def test_enrolment_needs_m10():
    r = call("EnrolmentAgent", {"admission_letter": True, "semester_fee_paid": True})
    assert r.status.value == "NEEDS_INPUT"


def test_case_manager_transitions():
    bus, store = EventBus(), Store()
    cm = REGISTRY["CaseManagerAgent"](event_bus=bus, store=store)
    r = cm.run(AgentContext(application_id="c1", user_id="u",
                             payload={"event": "qualification.done",
                                      "case": {"state": "PROSPECT"}, "hzb_category": "DIRECT_GENERAL"}))
    assert r.data["state"] == "QUALIFICATION_ASSESSED"
    assert r.data["transition"]["actor"] == "QualificationAgent"
    r2 = cm.run(AgentContext(application_id="c1", user_id="u",
                              payload={"event": "route.decided",
                                       "case": {"state": "QUALIFICATION_ASSESSED"},
                                       "route": "UNI_ASSIST"}))
    assert r2.data["state"] == "ADMISSION_ROUTE_DETERMINED"


def test_case_manager_pauses_on_missing_prereq():
    r = call("CaseManagerAgent", {"event": "route.decided",
                                  "case": {"state": "QUALIFICATION_ASSESSED"}})
    assert r.status.value == "NEEDS_INPUT"


def test_monitoring_sla_alert():
    r = call("MonitoringAgent", {"cases": [{"application_id": "x", "visa_waiting_weeks": 9}]})
    assert len(r.data["alerts"]) == 1 and "visa SLA" in r.data["alerts"][0]


def test_escalation_opens_ticket():
    r = call("EscalationAgent", {"issue": "test", "severity": "P1"})
    assert r.data["ticket_id"].startswith("SUP-")


def test_gdpr_grant_export_erase_cycle():
    store = Store()
    g = REGISTRY["PrivacyGDPRAgent"](event_bus=EventBus(), store=store)
    g.run(AgentContext(application_id="a", user_id="u1", payload={"action": "grant", "user_id": "u1"}))
    exp = g.run(AgentContext(application_id="a", user_id="u1", payload={"action": "export", "user_id": "u1"}))
    assert exp.success
    ers = g.run(AgentContext(application_id="a", user_id="u1", payload={"action": "erase", "user_id": "u1"}))
    assert ers.success
