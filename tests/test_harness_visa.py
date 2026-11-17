"""Harness tests — VisaAgent + ConsularRoutingAgent (Build 4.7, `visa.dossier`).

One task, two chairs:
  mission  (ConsularRoutingAgent) — the consular table decides the mission; the AI explains
           WHERE and WHY, citing the table entry id. Naming a different mission ⇒ rejected.
  dossier  (VisaAgent) — the checklist engine decides what is missing and whether the file
           may be submitted; the VISA gate decides whether anything is booked or submitted
           at all. The AI reads the uploaded visa documents, flags mismatches / expiry /
           below-fact amounts / wrong person, and explains — quoting money facts VERBATIM
           by fact id. An amount that is not in the facts ⇒ explanation emptied. An AI
           BLOCK at threshold stops a submit for a human look; it is never silently cleared.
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
from nansen.services.application import ApplicationService
from nansen.services.eligibility import EligibilityService
from nansen.services.postadmission import PostAdmissionService

CONSUL, VISA = "ConsularRoutingAgent", "VisaAgent"

FULL_DOCS = [
    {"ref": "d1", "type": "Passport", "content": "SYRIAN ARAB REPUBLIC PASSPORT — HADDAD, LAYAL — expiry 2031-03-01"},
    {"ref": "d2", "type": "AdmissionLetter", "content": "TU Berlin — Zulassungsbescheid — Layal Haddad — B.Sc. Computer Science — WiSe 2026/27"},
    {"ref": "d3", "type": "BlockedAccountProof", "content": "Expatrio Sperrkonto Bestätigung — Layal Haddad — Guthaben EUR 11.904,00 — monatlich EUR 992"},
    {"ref": "d4", "type": "HealthInsurance", "content": "Incoming insurance certificate — Layal Haddad — valid 2026-09-01 to 2027-02-28"},
    {"ref": "d5", "type": "BiometricPhotos", "content": "2 biometric photos 35x45mm"},
    {"ref": "d6", "type": "VisaForms", "content": "VIDEX national visa application — Layal Haddad — signed"},
    {"ref": "d7", "type": "CV_Motivation", "content": "CV and motivation letter — Layal Haddad"},
]


def run_agent(name, payload, reader=None, config=None):
    harness_for(name, reader=reader if reader is not None else NullReader(), config=config)
    return REGISTRY[name](event_bus=EventBus(), store=None).run(
        AgentContext(application_id="t-app", user_id="t-user", payload=payload))


def mission_clerk(user):
    e = user["entry"]
    accepts = e.get("accepts") or []
    where = accepts[0] if accepts else e["mission"]
    expl = (f"You live in {user['residence_country']}, so your file goes to {where} ({e['id']}). "
            + ("Damascus cannot take long-stay applications, so you choose one of the accepting missions listed and "
               if accepts else "")
            + "book through its official appointment system first. Confirm the jurisdiction on the mission's page "
              "before you book, because consular rules change.")
    return {"confidence": 0.9, "needs_human": False, "reason": "explained", "extractions": [], "findings": [],
            "explanation": expl, "cited_rules": [e["id"]]}


def dossier_clerk(user):
    """Reads each document, flags a wrong-person doc, quotes the blocked-account fact verbatim."""
    facts = {f["purpose"]: f for f in user["money_facts"]}
    ba = facts["BLOCKED_ACCOUNT_STUDY"]
    exs, findings = [], []
    applicant = (user.get("applicant") or {}).get("full_name", "")
    for d in user["documents"]:
        text = d["text"]
        exs.append({"ref": d["ref"], "detected_type": d["declared_type"],
                    "holder_name": "Layal Haddad" if "haddad" in text.lower() else ("Omar Nasser" if "Nasser" in text else ""),
                    "confidence": 0.9})
        if "Nasser" in text and applicant and "Nasser" not in applicant:
            findings.append({"code": "DOSSIER_NAME_MISMATCH", "severity": "BLOCK", "document_ref": d["for_item"],
                             "message": f"{d['for_item']} names Omar Nasser, applicant is {applicant}", "confidence": 0.95})
        if d["declared_type"] == "BlockedAccountProof" and "9.000" in text:
            findings.append({"code": "DOSSIER_AMOUNT_BELOW_FACT", "severity": "WARN", "document_ref": "BlockedAccountProof",
                             "message": f"confirmation shows EUR 9.000, fact {ba['id']} requires EUR {int(ba['amount'])}", "confidence": 0.9})
    missing = user["checklist"]["missing"]
    expl = (f"Your blocked account must show EUR {int(ba['amount'])} (EUR {int(ba['monthly'])} per month) — see {ba['id']}. "
            + (f"Still missing: {', '.join(missing)}. Upload those first, then book. " if missing else "All checklist items are present. ")
            + "The mission decides completeness at the appointment.")
    cited = [ba["id"]] + (missing[:3] if missing else ["Passport"])
    return {"confidence": 0.9, "needs_human": False, "reason": "read dossier", "extractions": exs, "findings": findings,
            "explanation": expl, "cited_rules": cited}


@pytest.fixture(autouse=True)
def _reset():
    yield
    harness_for(CONSUL, reader=NullReader())
    harness_for(VISA, reader=NullReader())


# =============================================================== mission chair
def test_mission_model_off_is_build_3_plus_provenance():
    r = run_agent(CONSUL, {"residence_country": "Syria", "nationality": "Syrian"}, reader=NullReader())
    assert r.success and "exception" in r.data and "German Embassy Amman" in r.data["accepts"]
    assert r.data["entry_id"] == "consular:Syria" and r.data["consular_version"] == "2026.09"
    assert r.data["explanation"] == "" and r.data["explanation_status"] == "none" and r.data["reading"]["reader"] == "none"
    assert any(f["code"] == "MISSION_EXCEPTION_CASE" for f in r.data["reading"]["findings"])


def test_mission_unknown_residence_falls_back_with_a_floor_warning():
    r = run_agent(CONSUL, {"residence_country": "Atlantis"}, reader=NullReader())
    assert r.success and r.data["entry_id"] == "consular:fallback"
    assert any(f["code"] == "MISSION_NOT_IN_TABLE" for f in r.data["reading"]["findings"])


def test_mission_explained_and_cited():
    r = run_agent(CONSUL, {"residence_country": "Syria", "nationality": "Syrian"}, reader=StubReader(script=mission_clerk))
    assert r.data["mission"].startswith("DAMASCUS CLOSED")                          # table untouched
    assert r.data["explanation_status"] == "ok" and r.data["explanation_cites"] == ["consular:Syria"]
    assert "German Embassy Amman" in r.data["explanation"]                             # an accepting mission is allowed


def test_mission_naming_a_mission_outside_the_entry_is_rejected():
    def wrong(user):
        out = mission_clerk(user)
        out["explanation"] = "Just apply at the German Embassy New Delhi, it is faster. consular:Jordan"
        return out
    r = run_agent(CONSUL, {"residence_country": "Jordan", "nationality": "Syrian"}, reader=StubReader(script=wrong))
    assert r.data["mission"] == "German Embassy Amman"
    assert r.data["explanation"] == "" and r.data["explanation_status"] == "rejected:names_other_mission"


def test_mission_invented_entry_id_is_unverified_and_sees_only_its_entry():
    stub = StubReader(script=lambda u: {**mission_clerk(u), "cited_rules": ["AA-§7", "consular:Lebanon"]})
    r = run_agent(CONSUL, {"residence_country": "Jordan", "approvals": ["APR-1"]}, reader=stub)
    assert r.data["explanation_status"] == "unverified" and set(r.data["reading"]["uncited"]) == {"AA-§7", "consular:Lebanon"}
    sent = json.loads(stub.calls[0]["user"])
    assert sent["mode"] == "mission" and sent["entry"]["id"] == "consular:Jordan" and "APR-1" not in stub.calls[0]["user"]
    assert "Lebanon" not in stub.calls[0]["user"]                                      # only the student's entry


# =============================================================== dossier chair — floor
def test_dossier_model_off_checklist_unchanged():
    r = run_agent(VISA, {"admission": True, "finance_proof": True, "action": "submit", "documents_submitted": ["Passport"]}, reader=NullReader())
    assert not r.success and r.data["visa_status"] == "INCOMPLETE" and "AdmissionLetter" in r.data["missing"]
    assert r.data["dossier"]["reading"]["reader"] == "none" and r.data["dossier"]["explanation"] == ""
    ok = run_agent(VISA, {"admission": True, "finance_proof": True, "action": "submit",
                          "documents_submitted": [d["type"] for d in FULL_DOCS]}, reader=NullReader())
    assert ok.success and ok.data["visa_status"] == "SUBMITTED"


def test_dossier_documents_payload_drives_the_checklist_and_money_facts_are_verbatim():
    r = run_agent(VISA, {"admission": True, "finance_proof": True, "action": "review", "documents": FULL_DOCS[:3],
                         "today": "2026-09-07"}, reader=NullReader())
    assert r.success and set(r.data["checklist_missing"]) == {"HealthInsurance", "BiometricPhotos", "VisaForms", "CV_Motivation"}
    facts = {f["purpose"]: f for f in r.data["dossier"]["money_facts"]}
    assert facts["BLOCKED_ACCOUNT_STUDY"]["amount"] == 11904.0 and facts["BLOCKED_ACCOUNT_STUDY"]["monthly"] == 992.0
    assert facts["BLOCKED_ACCOUNT_STUDY"]["id"] == "money:BLOCKED_ACCOUNT_STUDY@2026.09.1" and facts["VISA_FEE"]["amount"] == 75.0
    assert all(f["code"] == "DOSSIER_ITEM_MISSING" and f["severity"] == "WARN" for f in sum(r.data["dossier"]["per_item"].values(), []))


def test_dossier_aps_when_required():
    r = run_agent(VISA, {"admission": True, "finance_proof": True, "action": "review", "documents": FULL_DOCS, "aps_required": True}, reader=NullReader())
    assert r.data["checklist_missing"] == ["APS"] and "APS" in r.data["dossier"]["items"]


# =============================================================== dossier chair — voice
def test_dossier_ai_reads_flags_and_explains_with_fact_citation():
    docs = FULL_DOCS[:2] + [{"ref": "d3", "type": "BlockedAccountProof", "content": "Sperrkonto — Layal Haddad — Guthaben EUR 9.000,00"}]
    r = run_agent(VISA, {"admission": True, "finance_proof": True, "action": "review", "documents": docs,
                         "applicant": {"full_name": "Layal Haddad"}, "today": "2026-09-07"}, reader=StubReader(script=dossier_clerk))
    d = r.data["dossier"]
    assert d["explanation_status"] == "ok" and "money:BLOCKED_ACCOUNT_STUDY@2026.09.1" in d["explanation_cites"]
    assert "11904" in d["explanation"] and "992" in d["explanation"]
    assert any(f["code"] == "DOSSIER_AMOUNT_BELOW_FACT" for f in d["per_item"]["BlockedAccountProof"])
    assert {p["ref"]: p["holder_name"] for p in d["proposed"]}["d1"] == "Layal Haddad" and d["reading"]["confirmed"] is False
    assert set(r.data["checklist_missing"]) == {"HealthInsurance", "BiometricPhotos", "VisaForms", "CV_Motivation"}  # floor decides missing


def test_dossier_model_sees_checklist_docs_and_facts_but_not_the_case():
    stub = StubReader(script=dossier_clerk)
    run_agent(VISA, {"admission": True, "finance_proof": True, "action": "review", "documents": FULL_DOCS,
                     "approvals": ["APR-7"], "case_id": "CASE-3"}, reader=stub)
    sent = json.loads(stub.calls[0]["user"])
    assert set(sent) == {"mode", "checklist", "applicant", "documents", "money_facts", "today"}
    assert sent["mode"] == "dossier" and len(sent["money_facts"]) == 2 and "APR-7" not in stub.calls[0]["user"]


def test_dossier_explanation_stating_an_amount_not_in_the_facts_is_rejected():
    def inflator(user):
        out = dossier_clerk(user)
        out["explanation"] = "You need EUR 13.092 in the blocked account (EUR 1.091 per month). money:BLOCKED_ACCOUNT_STUDY@2026.09.1"
        return out
    r = run_agent(VISA, {"admission": True, "finance_proof": True, "action": "review", "documents": FULL_DOCS}, reader=StubReader(script=inflator))
    d = r.data["dossier"]
    assert d["explanation"] == "" and d["explanation_status"] == "rejected:states_amount_not_in_facts"
    ok = run_agent(VISA, {"admission": True, "finance_proof": True, "action": "review", "documents": FULL_DOCS}, reader=StubReader(script=dossier_clerk))
    assert ok.data["dossier"]["explanation_status"] == "ok"                          # verbatim 11904 / 992 passes


def test_dossier_invented_ids_are_stripped():
    stub = StubReader(script=lambda u: {**dossier_clerk(u), "cited_rules": ["AufenthG-§16b", "Passport"]})
    r = run_agent(VISA, {"admission": True, "finance_proof": True, "action": "review", "documents": FULL_DOCS}, reader=stub)
    d = r.data["dossier"]
    assert d["reading"]["uncited"] == ["AufenthG-§16b"] and d["reading"]["cited_rules"] == ["Passport"]
    assert d["reading"]["needs_human"] and d["explanation_status"] == "unverified"


# =============================================================== dossier chair — leash
def test_ai_block_stops_a_submit_for_a_human_and_is_never_cleared():
    docs = [dict(d) for d in FULL_DOCS]
    docs[1] = {"ref": "d2", "type": "AdmissionLetter", "content": "TU Berlin — Zulassungsbescheid — Omar Nasser — B.Sc. Physics"}
    r = run_agent(VISA, {"admission": True, "finance_proof": True, "action": "submit", "documents": docs,
                         "applicant": {"full_name": "Layal Haddad"}}, reader=StubReader(script=dossier_clerk))
    assert not r.success and r.data["visa_status"] == "INCOMPLETE" and r.data["missing"] == []      # checklist complete…
    assert r.data["dossier"]["ai_blocking"][0]["code"] == "DOSSIER_NAME_MISMATCH"                   # …but the eyes saw another person
    assert "DOSSIER_NAME_MISMATCH" in r.summary


def test_low_confidence_ai_block_becomes_warn_and_does_not_stop_submit():
    def timid(user):
        out = dossier_clerk(user)
        out["findings"] = [{"code": "DOSSIER_NAME_MISMATCH", "severity": "BLOCK", "document_ref": "Passport",
                            "message": "maybe a different person?", "confidence": 0.3}]
        return out
    r = run_agent(VISA, {"admission": True, "finance_proof": True, "action": "submit", "documents": FULL_DOCS,
                         "applicant": {"full_name": "Layal Haddad"}}, reader=StubReader(script=timid), config=HarnessConfig(threshold=0.75))
    assert r.success and r.data["visa_status"] == "SUBMITTED"
    assert r.data["dossier"]["per_item"]["Passport"][0]["severity"] == "WARN" and r.data["dossier"]["reading"]["needs_human"]


def test_ai_cannot_clear_a_missing_item():
    def optimist(user):
        out = dossier_clerk(user)
        out["findings"] = []
        out["explanation"] = "Everything is present, you can submit now. Passport"
        out["cited_rules"] = ["Passport"]
        return out
    r = run_agent(VISA, {"admission": True, "finance_proof": True, "action": "submit", "documents": FULL_DOCS[:4]}, reader=StubReader(script=optimist))
    assert not r.success and set(r.data["missing"]) == {"BiometricPhotos", "VisaForms", "CV_Motivation"}
    assert all(f["code"] == "DOSSIER_ITEM_MISSING" and f["severity"] == "BLOCK" for f in r.data["dossier"]["per_item"]["VisaForms"])


@pytest.mark.parametrize("bad", ["", "no json", "{\"findings\": {}, \"explanation\": 3}"])
def test_garbage_and_outage_are_the_floor(bad):
    r = run_agent(VISA, {"admission": True, "finance_proof": True, "action": "review", "documents": FULL_DOCS}, reader=StubReader(default=bad))
    assert r.success and r.data["dossier"]["reading"]["reader"] == "none" and r.data["dossier"]["explanation"] == ""
    r2 = run_agent(CONSUL, {"residence_country": "Jordan"}, reader=StubReader(fail=True))
    assert r2.success and r2.data["mission"] == "German Embassy Amman" and r2.data["reading"]["reader"] == "none"


# =============================================================== through the spine
def _case_at_financing(cases):
    """Walk a real case to FINANCING_READY through the services (no white-box seeding):
    eligibility → documents → uni-assist → portal → CONDITIONAL admission → finance."""
    from nansen.services.documents import DocumentService
    from nansen.services.platform import PlatformService
    cid = cases.create(student={"full_name": "Layal Haddad", "nationality": "Syrian", "residence_country": "Syria",
                                "birthdate": "2002-05-01", "email": "layal@example.com", "education_country": "Syria", "gpa_percent": 82.0},
                       programme_id="tu-berlin-bsc-cs").case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    ok = lambda ap: owner
    el, app, post, doc = EligibilityService(cases), ApplicationService(cases), PostAdmissionService(cases), DocumentService(cases)
    PlatformService(cases).grant_consent(cid, {"admissions": True, "visa": True, "finance": True, "housing": True})
    assert el.assess(cid, {"country": "Syria", "year": 2020, "title": "Al-Shahada Al-Thanawiyya", "gpa_percent": 82.0,
                           "subjects": ["Maths", "Physics"]})["ok"]
    assert el.discover(cid, field="Computer Science")["ok"] and el.select(cid, "tu-berlin-bsc-cs")["ok"]
    el.record_language_profile(cid, german_level="B2", english_level="B2", german_test="TestDaF 4x4")
    el.check_language(cid)
    assert el.classify(cid)["ok"] and el.confirm_route(cid, ok)["ok"]
    files = [{"type": t, "language": ("ar" if t in ("DegreeCertificate", "Transcript", "School recognition evidence") else "en"),
              "certified": t == "Passport", "content": f"scan-{t} Layal Haddad"}
             for t in ["Passport", "DegreeCertificate", "Transcript", "LanguageCertificate", "CV", "School recognition evidence"]]
    doc.ingest(cid, files); doc.validate(cid); doc.translate(cid); doc.validate(cid)
    app.cascade(cid, "2026-07-15", "application")
    prep = app.prepare_payment(cid, "UNI_ASSIST_FEE")["prep"]
    assert app.execute_payment(cid, prep["prep_id"], ok)["ok"]
    assert doc.preflight(cid, today="2026-04-01")["ok"]; doc.vpd_request(cid)
    assert app.submit_uniassist(cid, ok)["ok"]
    app.review_started(cid); app.record_ua_decision(cid, "VPD_ISSUED")
    assert doc.preflight(cid, today="2026-05-01", for_university=True)["ok"]
    assert app.submit_portal(cid, ok)["ok"]
    assert app.record_portal_decision(cid, "CONDITIONAL", ["Enrolment in person by 30 Sept"])["ok"]
    app.cascade(cid, "2026-08-01", "post_admission")
    assert post.record_finance(cid, 11904)["ok"]
    assert cases.get(cid).status == "FINANCING_READY", cases.get(cid).status
    return cid, owner, post, app


def test_spine_routing_records_entry_and_explanation_and_booking_stays_gated():
    cases = CaseStore(bus=EventBus())
    cid, owner, post, app = _case_at_financing(cases)
    harness_for(CONSUL, reader=StubReader(script=mission_clerk))
    r = post.route_consular(cid)
    assert r["ok"] and r["explanation_status"] == "ok"
    case = cases.get(cid)
    assert case.status == "VISA_READY" and case.visa.mission_entry == "consular:Syria" and "Amman" in case.visa.mission_explanation
    b = case.events[-1].data["basis"]
    assert b["engine"] == "consular-table" and b["consular_version"] == "2026.09" and b["cited"] == ["consular:Syria"] and b["prompt_version"]
    # a declined approver books nothing, model or no model
    harness_for(VISA, reader=StubReader(script=dossier_clerk))
    d = post.visa_book(cid, "2026-08-20", lambda ap: None, documents=FULL_DOCS)
    assert not d["ok"] and cases.get(cid).visa.appointment_date == ""


def test_spine_review_is_free_book_and_submit_carry_dossier_provenance():
    cases = CaseStore(bus=EventBus())
    cid, owner, post, app = _case_at_financing(cases)
    post.route_consular(cid)
    harness_for(VISA, reader=StubReader(script=dossier_clerk))
    rv = post.visa_review(cid, FULL_DOCS[:3], today="2026-09-07")
    case = cases.get(cid)
    assert rv["ok"] and set(rv["missing"]) == {"HealthInsurance", "BiometricPhotos", "VisaForms", "CV_Motivation"}
    assert case.status == "VISA_READY" and case.visa.appointment_date == "" and case.visa.status == "NOT_STARTED"   # nothing booked
    assert case.visa.dossier_review["explanation_status"] == "ok"
    assert case.events[-1].data["basis"]["money_facts"] == ["money:BLOCKED_ACCOUNT_STUDY@2026.09.1", "money:VISA_FEE@2026.09.1"]
    assert post.visa_book(cid, "2026-08-20", lambda ap: owner, documents=FULL_DOCS)["ok"]
    b = cases.get(cid).events[-1].data["basis"]
    assert b["engine"] == "visa-checklist" and b["missing"] == [] and b["reader"] == "stub" and b["explanation_status"] == "ok"
    prep = app.prepare_payment(cid, "VISA_FEE")["prep"]
    assert app.execute_payment(cid, prep["prep_id"], lambda ap: owner)["ok"]
    s = post.visa_submit(cid, [d["type"] for d in FULL_DOCS], lambda ap: owner, documents=FULL_DOCS)
    assert s["ok"] and cases.get(cid).visa.status == "SUBMITTED" and cases.get(cid).status == "VISA_SUBMITTED"


def test_spine_signed_submit_is_stopped_by_an_ai_block_and_recorded():
    cases = CaseStore(bus=EventBus())
    cid, owner, post, app = _case_at_financing(cases)
    post.route_consular(cid)
    harness_for(VISA, reader=StubReader(script=dossier_clerk))
    assert post.visa_book(cid, "2026-08-20", lambda ap: owner)["ok"]
    docs = [dict(d) for d in FULL_DOCS]
    docs[1] = {"ref": "d2", "type": "AdmissionLetter", "content": "Zulassungsbescheid — Omar Nasser"}
    v_before = cases.get(cid).version
    s = post.visa_submit(cid, [d["type"] for d in docs], lambda ap: owner, documents=docs)
    case = cases.get(cid)
    assert not s["ok"] and "DOSSIER_NAME_MISMATCH" in s["error"]
    assert case.visa.status == "APPOINTMENT_SCHEDULED" and case.status == "VISA_READY"                 # not submitted
    assert case.events[-1].event == "visa.submit_blocked" and case.events[-1].data["basis"]["ai_blocking"] == ["DOSSIER_NAME_MISMATCH"]
    assert case.version > v_before and not any(e.event == "visa.submitted" for e in case.events[v_before:])  # recorded, not submitted
    # the signed approval was consumed by nothing: a human fixes the letter and asks again
    fixed = post.visa_submit(cid, [d["type"] for d in FULL_DOCS], lambda ap: owner, documents=FULL_DOCS)
    assert fixed["ok"] and cases.get(cid).visa.status == "SUBMITTED"
