"""Build 6.0 — Autopilot: the case drives itself to the next place a human is needed, then hands over a stop card.

What is pinned: the planner is pure and deterministic; the car never drives through a gate without the owner's
signature; it never invents a fact (missing fact ⇒ INPUT/UPLOAD card); a floor BLOCK / spine refusal stops it;
waiting on the world is an EXTERNAL card; every drive is one `autopilot.drove` ledger row with the journey;
a signed-but-unexecuted approval is honoured on the next drive (two-phase); the API path works with keys.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from nansen.api.app import app
from nansen.core.autopilot import APPROVAL, BLOCKED, DONE, EXTERNAL, INPUT, UPLOAD, Step, Stop, plan
from nansen.core.bus import EventBus
from nansen.core.case import ApprovalStatus
from nansen.core.case_store import CaseStore
from nansen.core.invariants import check_all
from nansen.services.autopilot import AutopilotService

client = TestClient(app)

STUDENT = {"full_name": "Layla Haddad", "nationality": "Syrian", "residence_country": "Jordan", "birthdate": "2002-05-01",
           "email": "layla@example.com", "education_country": "Syria", "gpa_percent": 82.0}
CERT = {"country": "Syria", "year": 2020, "title": "Al-Shahada Al-Thanawiyya", "gpa_percent": 82.0}
CONSENTS = {"admissions": True, "visa": True, "finance": True, "housing": True}
LANG = {"german_level": "B2", "english_level": "B2", "german_test": "TestDaF 4x4"}
FILES = [{"type": t, "language": ("ar" if t in ("DegreeCertificate", "Transcript", "School recognition evidence") else "en"),
          "certified": t == "Passport", "content": f"scan-{t}"}
         for t in ["Passport", "DegreeCertificate", "Transcript", "LanguageCertificate", "CV", "School recognition evidence"]]
VISA_DOCS = ["Passport", "AdmissionLetter", "BlockedAccountProof", "HealthInsurance", "BiometricPhotos", "VisaForms", "CV_Motivation"]


def fresh():
    cases = CaseStore(bus=EventBus())
    cid = cases.create(student=STUDENT, programme_id="tu-berlin-bsc-cs").case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    return cases, cid, owner, AutopilotService(cases)


def stop_of(r):
    return r["stop"]["kind"], r["stop"]


def drove_rows(cases, cid):
    return [e for e in cases.get(cid).events if e.event == "autopilot.drove"]


# ---------------------------------------------------------------------------------------------------------------
def test_planner_is_pure_and_asks_before_it_guesses():
    cases, cid, owner, ap = fresh()
    case = cases.get(cid)
    v = case.version
    first = plan(case)
    assert isinstance(first, Stop) and first.kind == INPUT and first.need == ["consents"]
    assert plan(case) == first and cases.get(cid).version == v          # deterministic, wrote nothing
    nxt = plan(case, {"consents": CONSENTS})
    assert isinstance(nxt, Step) and nxt.label() == "PlatformService.grant_consent"
    # preview through the service is the same pure call
    pv = ap.preview(cid)
    assert pv["next"] is None and pv["stop"]["kind"] == INPUT and cases.get(cid).version == v and not drove_rows(cases, cid)


def test_drive_stops_at_every_fact_only_the_student_knows():
    cases, cid, owner, ap = fresh()
    r = ap.drive(cid, {"consents": CONSENTS})
    assert stop_of(r)[0] == INPUT and r["stop"]["need"] == ["certificate"] and r["steps"] == 1
    r = ap.drive(cid, {"certificate": CERT})
    assert r["to"] == "QUALIFICATION_ASSESSED" and r["stop"]["need"] == ["field_of_interest"]
    r = ap.drive(cid, {"field_of_interest": "Computer Science"})
    assert r["stop"]["need"] == ["programme_id"] and "tu-berlin-bsc-cs" in r["stop"]["resume_hint"]
    assert not cases.get(cid).programmes.selected                        # the robot never selects for you
    r = ap.drive(cid, {"programme_id": "tu-berlin-bsc-cs"})
    assert r["stop"]["need"] == ["language_profile"]
    # a drive with nothing new repeats the same card and moves nothing — but is still on the ledger
    v = cases.get(cid).version
    r2 = ap.drive(cid)
    assert r2["steps"] == 0 and r2["stop"]["need"] == ["language_profile"] and cases.get(cid).version == v + 1
    assert drove_rows(cases, cid)[-1].data["basis"]["steps"] == 0


def test_gate_becomes_a_stop_card_and_a_signature_carries_the_next_drive_through():
    cases, cid, owner, ap = fresh()
    for inp in ({"consents": CONSENTS}, {"certificate": CERT}, {"field_of_interest": "Computer Science"}, {"programme_id": "tu-berlin-bsc-cs"}):
        ap.drive(cid, inp)
    r = ap.drive(cid, {"language_profile": LANG})                      # no approver: the ROUTE gate must stop the car
    kind, stop = stop_of(r)
    assert kind == APPROVAL and stop["approval"]["scope"] == "ROUTE" and stop["approval"]["op"] == "route.confirm"
    assert [j["step"] for j in r["journey"]][-2:] == ["EligibilityService.classify", "EligibilityService.confirm_route"]
    case = cases.get(cid)
    assert case.route.route == "" and case.status == "PROGRAMMES_SELECTED"                 # did NOT drive through
    apid = stop["approval"]["approval_id"]
    pend = next(a for a in case.approvals if a.approval_id == apid)
    assert pend.status == ApprovalStatus.PENDING and pend.bound_policy["anabin_rules"]
    # driving again without a signature re-offers the SAME card (no duplicate approvals)
    r = ap.drive(cid)
    assert r["stop"]["approval"]["approval_id"] == apid and sum(1 for a in cases.get(cid).approvals if a.op == "route.confirm") == 1
    # the owner signs through the spine (what POST /approve does); the next drive executes on that signature
    cases.approve(cid, apid, by=owner)
    r = ap.drive(cid)
    assert r["journey"][0] == {**r["journey"][0], "step": "EligibilityService.confirm_route", "ok": True, "state_after": "ADMISSION_ROUTE_DETERMINED"}
    case = cases.get(cid)
    assert case.route.route == "UNI_ASSIST" and next(a for a in case.approvals if a.approval_id == apid).status == ApprovalStatus.EXECUTED
    assert stop_of(r)[0] == UPLOAD and "Passport" in r["stop"]["need"]                    # and drove on to the next card


def test_full_journey_by_stop_cards_reaches_active_student_with_clean_invariants():
    cases, cid, owner, ap = fresh()
    sign = lambda a: owner
    svc = ap.services
    steps = [({"consents": CONSENTS}, INPUT), ({"certificate": CERT}, INPUT), ({"field_of_interest": "Computer Science"}, INPUT),
             ({"programme_id": "tu-berlin-bsc-cs"}, INPUT), ({"language_profile": LANG}, UPLOAD)]
    for inp, kind in steps:
        r = ap.drive(cid, inp, approver=sign)
        assert stop_of(r)[0] == kind, (inp, r["stop"])
    r = ap.drive(cid, {"files": FILES}, approver=sign, today="2026-04-01")
    assert stop_of(r)[0] == EXTERNAL and r["stop"]["need"] == ["uniassist.decided"] and r["to"] == "UNDER_REVIEW"
    gates = [j["gate"] for j in r["journey"] if j["gate"]]
    assert gates == ["PAYMENT", "SUBMISSION"] and all(j["ok"] for j in r["journey"])
    assert r["steps"] == 10
    svc["ApplicationService"].record_ua_decision(cid, "VPD_ISSUED")                        # the world answers
    r = ap.drive(cid, approver=sign, today="2026-05-01")
    assert r["to"] == "UNDER_REVIEW" and stop_of(r)[0] == EXTERNAL and r["stop"]["need"] == ["admission.decided"]
    assert cases.get(cid).documents.preflight["for_university"] is True
    svc["ApplicationService"].record_portal_decision(cid, "CONDITIONAL", ["Enrolment in person by 30 Sept"])
    r = ap.drive(cid, approver=sign)
    assert stop_of(r)[0] == INPUT and r["stop"]["need"] == ["amount_provided"]
    r = ap.drive(cid, {"amount_provided": 5000}, approver=sign)                            # INSUFFICIENT is a card, not a crash
    assert stop_of(r)[0] == INPUT and r["stop"]["title"] == "Funding proof insufficient" and cases.get(cid).status == "ADMISSION"
    r = ap.drive(cid, {"amount_provided": 11904}, approver=sign)
    assert r["to"] == "VISA_READY" and r["stop"]["need"] == ["appointment_date"]
    r = ap.drive(cid, {"appointment_date": "2026-08-20"}, approver=sign, today="2026-08-01")
    assert stop_of(r)[0] == UPLOAD and r["stop"]["need"] == ["visa_documents"] and [j["gate"] for j in r["journey"] if j["gate"]] == ["VISA", "PAYMENT"]
    r = ap.drive(cid, {"visa_documents": VISA_DOCS}, approver=sign, today="2026-08-01")
    assert r["to"] == "VISA_SUBMITTED" and stop_of(r)[0] == EXTERNAL
    svc["PostAdmissionService"].visa_poll(cid, "GRANTED")
    r = ap.drive(cid, approver=sign)
    assert r["stop"]["need"] == ["housing_choice"] and cases.get(cid).housing.options
    opt = cases.get(cid).housing.options[0]
    r = ap.drive(cid, {"housing_choice": {"id": opt["id"], "type": "DORM", "provider": opt["provider"], "contract_start": "2026-09-15"}}, approver=sign)
    assert r["to"] == "HOUSING_SECURED" and r["stop"]["need"] == ["travel"]
    r = ap.drive(cid, {"travel": {"origin": "AMM", "destination": "BER", "arrival_date": "2026-09-18"}}, approver=sign)
    assert r["to"] == "TRAVEL" and stop_of(r)[0] == EXTERNAL
    r = ap.drive(cid, {"arrived": True}, approver=sign)
    assert r["stop"]["need"] == ["move_in_date"]
    r = ap.drive(cid, {"move_in_date": "2026-09-20"}, approver=sign)
    assert r["stop"]["need"] == ["insurance"]
    r = ap.drive(cid, {"insurance": {"provider": "TK", "policy_number": "TK-123456"}}, approver=sign)
    assert r["to"] == "INSURANCE_ACTIVE" and r["stop"]["need"] == ["permit.issued"] and cases.get(cid).residence.permit["permit_status"] == "APPLIED"
    assert cases.get(cid).enrolment.matriculation_number == ""                              # no enrolment before the permit chain
    svc["EnrolmentService"].permit_issue(cid)
    r = ap.drive(cid, approver=sign)
    assert r["to"] == "ORIENTATION" and [j["gate"] for j in r["journey"] if j["gate"]] == ["PAYMENT", "ENROLMENT"]
    assert cases.get(cid).enrolment.matriculation_number
    svc["EnrolmentService"].first_day(cid); svc["EnrolmentService"].activate(cid)
    r = ap.drive(cid, approver=sign)
    assert stop_of(r)[0] == DONE and r["steps"] == 0
    case = cases.get(cid)
    assert case.status == "ACTIVE_STUDENT" and check_all(case) == [] and cases.consistency_scan()["clean"]
    assert [a.scope for a in case.approvals] == ["ROUTE", "PAYMENT", "SUBMISSION", "SUBMISSION", "VISA", "PAYMENT", "VISA", "PAYMENT", "ENROLMENT"]
    assert all(a.status == ApprovalStatus.EXECUTED for a in case.approvals)
    assert [p.purpose for p in case.payments.executed] == ["UNI_ASSIST_FEE", "VISA_FEE", "SEMESTER_FEE"]
    assert case.payments.executed[2].amount.amount_minor == 35800                                  # from money_facts, never typed by the car


def test_every_drive_is_one_ledger_row_with_the_journey_and_policy_versions():
    cases, cid, owner, ap = fresh()
    ap.drive(cid, {"consents": CONSENTS}); ap.drive(cid, {"certificate": CERT})
    rows = drove_rows(cases, cid)
    assert len(rows) == 2 and rows[-1].actor == "svc:autopilot" and rows[-1].kind == "PATCH"
    b = rows[-1].data["basis"]
    assert b["autopilot_version"] and b["from"] == "PROSPECT" and b["to"] == "QUALIFICATION_ASSESSED" and b["steps"] == 1
    assert b["journey"] == [{"step": "EligibilityService.assess", "gate": "", "ok": True, "state_after": "QUALIFICATION_ASSESSED", "stop": None, "error": None}]
    assert b["stop"]["kind"] == INPUT and b["stop"]["need"] == ["field_of_interest"]
    assert set(b["policy_versions"]) >= {"anabin_rules", "money_facts", "agent_graph"} and b["driven_at"]
    assert "certificate" not in str(b)                                                     # facts stay in their own events, never copied here
    assert rows[-1].data.get("patch", {}) in ({}, None) or "patch" not in rows[-1].data      # a drive row writes no fact
    r = ap.drive(cid, record=False)
    assert len(drove_rows(cases, cid)) == 2 and r["stop"]["kind"] == INPUT                  # preview-style drive: no row


def test_spine_refusal_and_floor_block_stop_the_car_and_are_shown_not_hidden():
    cases, cid, owner, ap = fresh()
    ap.drive(cid, {"consents": CONSENTS})
    r = ap.drive(cid, {"certificate": {"country": "Atlantis", "title": "Sea Diploma", "year": 2020, "gpa_percent": 50}})
    assert stop_of(r)[0] == BLOCKED and "counsellor" in r["stop"]["need"] and not r["ok"]
    assert drove_rows(cases, cid)[-1].data["basis"]["stop"]["kind"] == BLOCKED
    assert cases.get(cid).status == "PROSPECT" and cases.get(cid).qualification.hzb_category == ""   # floor BLOCK: nothing written, case untouched
    assert "Unknown certificate" in r["stop"]["detail"]                                              # the floor's words, shown
    # a state the planner has no rule for never raises: BLOCKED card (pure, on a copy)
    cases2, cid2, owner2, ap2 = fresh()
    for inp in ({"consents": CONSENTS}, {"certificate": CERT}, {"field_of_interest": "Computer Science"}, {"programme_id": "tu-berlin-bsc-cs"}, {"language_profile": LANG}):
        ap2.drive(cid2, inp, approver=lambda a: owner2)
    weird = cases2.get(cid2).model_copy(update={"status": "SEMESTER_PAYMENT"})
    out = plan(weird)
    assert isinstance(out, Stop) and out.kind == BLOCKED and "SEMESTER_PAYMENT" in out.title


def test_budget_and_no_progress_guard():
    cases, cid, owner, ap = fresh()
    small = AutopilotService(cases, max_steps=2)
    r = small.drive(cid, {"consents": CONSENTS, "certificate": CERT, "field_of_interest": "Computer Science"})
    assert r["steps"] == 2 and stop_of(r)[0] == BLOCKED and "budget" in r["stop"]["title"].lower()
    assert cases.get(cid).status == "QUALIFICATION_ASSESSED"                                   # the two steps it did are real


def test_api_one_button_with_keys_and_stop_cards(monkeypatch):
    import nansen.api.app as api
    monkeypatch.setattr(api, "_server_today", lambda: "2026-04-01")
    r = client.post("/cases", json={"student": STUDENT, "programme_id": "tu-berlin-bsc-cs"})
    cid, key = r.json()["case_id"], r.json()["owner_key"]
    h = {"Authorization": f"Bearer {key}"}
    assert client.post(f"/case/{cid}/autopilot", json={}).status_code == 401
    pv = client.post(f"/case/{cid}/autopilot/preview", json={}, headers=h).json()
    assert pv["stop"]["kind"] == INPUT and pv["next"] is None
    r = client.post(f"/case/{cid}/autopilot", json={"inputs": {"consents": CONSENTS, "certificate": CERT, "field_of_interest": "Computer Science",
                                                               "programme_id": "tu-berlin-bsc-cs", "language_profile": LANG}}, headers=h).json()
    assert r["stop"]["kind"] == APPROVAL and r["stop"]["approval"]["scope"] == "ROUTE" and r["steps"] == 7
    apid = r["stop"]["approval"]["approval_id"]
    # a delegate may drive but never sign
    d = client.post(f"/case/{cid}/delegates", headers=h, json={"delegate_id": "mom"}).json()["delegate_key"]
    dh = {"Authorization": f"Bearer {d}"}
    assert client.post(f"/case/{cid}/autopilot", json={"sign": True}, headers=dh).status_code == 403
    r = client.post(f"/case/{cid}/autopilot", json={}, headers=dh).json()
    assert r["stop"]["kind"] == APPROVAL and r["stop"]["approval"]["approval_id"] == apid
    # the owner signs the card, drives on; the next gate (PAYMENT) is signed in-process with sign=true
    assert client.post(f"/case/{cid}/approve", json={"approval_id": apid}, headers=h).json()["status"] == "APPROVED"
    r = client.post(f"/case/{cid}/autopilot", json={"inputs": {"files": FILES}}, headers=h).json()
    assert r["stop"]["kind"] == APPROVAL and r["stop"]["approval"]["scope"] == "PAYMENT" and r["to"] == "TRANSLATIONS_READY"
    r = client.post(f"/case/{cid}/autopilot", json={"sign": True}, headers=h).json()
    assert r["stop"]["kind"] == EXTERNAL and r["to"] == "UNDER_REVIEW" and [j["gate"] for j in r["journey"] if j["gate"]] == ["PAYMENT", "SUBMISSION"]
    spine = client.get(f"/spine/{cid}", headers=h).json()
    assert spine["status"] == "UNDER_REVIEW" and all(a["approved_by"].startswith("student:") for a in spine["approvals"])
    assert sum(1 for e in spine["events"] if e["event"] == "autopilot.drove") == 4          # 4 drives; the preview wrote nothing
