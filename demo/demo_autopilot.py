"""Build 6.0 — Autopilot: one button. The case drives itself to the next place a human is needed and hands over a stop card.

Run:  PYTHONPATH=. NANSEN_READER=stub python3 demo/demo_autopilot.py
"""
from __future__ import annotations

import json

from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.core.invariants import check_all
from nansen.services.autopilot import AutopilotService

STUDENT = {"full_name": "Layla Haddad", "nationality": "Syrian", "residence_country": "Jordan", "birthdate": "2002-05-01",
           "email": "layla@example.com", "education_country": "Syria", "gpa_percent": 82.0}
FILES = [{"type": t, "language": ("ar" if t in ("DegreeCertificate", "Transcript", "School recognition evidence") else "en"),
          "certified": t == "Passport", "content": f"scan-{t}"}
         for t in ["Passport", "DegreeCertificate", "Transcript", "LanguageCertificate", "CV", "School recognition evidence"]]

cases = CaseStore(bus=EventBus())
cid = cases.create(student=STUDENT, programme_id="tu-berlin-bsc-cs").case_id
owner = f"student:{cases.get(cid).student.student_id}"
ap = AutopilotService(cases)
svc = ap.services
ICON = {"INPUT": "✎", "UPLOAD": "⇧", "APPROVAL": "✍", "EXTERNAL": "⏳", "BLOCKED": "⛔", "DONE": "★"}


def press(label, inputs=None, sign=False, today=None):
    r = ap.drive(cid, inputs or {}, approver=(lambda a: owner) if sign else None, today=today)
    st = r["stop"]
    print(f"\n▶ {label}")
    for j in r["journey"]:
        print(f"    {'✓' if j['ok'] else '✗'} {j['step']:44s}{('[' + j['gate'] + ' gate]') if j['gate'] else '':18s} → {j.get('state_after') or j.get('stop') or ''}")
    print(f"  {ICON[st['kind']]} STOP {st['kind']}: {st['title']}" + (f"  — need {st['need'][:5]}" if st["need"] else ""))
    if st.get("approval"):
        print(f"    card: {st['approval']['approval_id']} · {st['approval']['summary']} · bound to {st['approval']['facts_hash']} @ {st['approval']['bound_policy']}")
    return r


def world(label, fn):
    fn(); print(f"\n  🌐 {label} → case is now {cases.get(cid).status}")


print("=" * 96); print("NANSEN AUTOPILOT — one button, five level crossings, zero guessing"); print("=" * 96)
press("press (empty case)")
press("hand over consent", {"consents": {"admissions": True, "visa": True, "finance": True, "housing": True}})
press("hand over the certificate", {"certificate": {"country": "Syria", "year": 2020, "title": "Al-Shahada Al-Thanawiyya", "gpa_percent": 82.0}})
press("say what to study", {"field_of_interest": "Computer Science"})
press("pick from the shortlist", {"programme_id": "tu-berlin-bsc-cs"})
r = press("language profile — the car reaches the ROUTE crossing and STOPS", {"language_profile": {"german_level": "B2", "english_level": "B2", "german_test": "TestDaF 4x4"}})
apid = r["stop"]["approval"]["approval_id"]
print(f"\n  ✍ the owner signs {apid} through the spine (POST /approve)"); cases.approve(cid, apid, by=owner)
press("press again — the signature carries it through, then it asks for documents")
press("upload the vault (sign=true: owner signs the gates it meets on this drive)", {"files": FILES}, sign=True, today="2026-04-01")
world("uni-assist issues the VPD", lambda: svc["ApplicationService"].record_ua_decision(cid, "VPD_ISSUED"))
press("press", sign=True, today="2026-05-01")
world("TU Berlin admits (CONDITIONAL)", lambda: svc["ApplicationService"].record_portal_decision(cid, "CONDITIONAL", ["Enrolment in person by 30 Sept"]))
press("press", sign=True)
press("€5,000 in the blocked account", {"amount_provided": 5000}, sign=True)
press("€11,904 in the blocked account", {"amount_provided": 11904}, sign=True)
press("visa appointment date", {"appointment_date": "2026-08-20"}, sign=True, today="2026-08-01")
press("the visa file", {"visa_documents": ["Passport", "AdmissionLetter", "BlockedAccountProof", "HealthInsurance", "BiometricPhotos", "VisaForms", "CV_Motivation"]}, sign=True, today="2026-08-01")
world("the mission grants the visa", lambda: svc["PostAdmissionService"].visa_poll(cid, "GRANTED"))
press("press", sign=True)
opt = cases.get(cid).housing.options[0]
press("choose housing", {"housing_choice": {"id": opt["id"], "type": "DORM", "provider": opt["provider"], "contract_start": "2026-09-15"}}, sign=True)
press("travel", {"travel": {"origin": "AMM", "destination": "BER", "arrival_date": "2026-09-18"}}, sign=True)
press("landed", {"arrived": True}, sign=True)
press("move-in date", {"move_in_date": "2026-09-20"}, sign=True)
press("insurance", {"insurance": {"provider": "TK", "policy_number": "TK-123456"}}, sign=True)
world("the Ausländerbehörde issues the permit", lambda: svc["EnrolmentService"].permit_issue(cid))
press("press — semester fee, ENROLMENT crossing, courses, orientation, services", sign=True)
world("first day + activation", lambda: (svc["EnrolmentService"].first_day(cid), svc["EnrolmentService"].activate(cid)))
press("press")

case = cases.get(cid)
print("\n" + "=" * 96)
print(f"FINAL {case.status} v{case.version} · approvals {[a.scope for a in case.approvals]} all EXECUTED={all(a.status.value == 'EXECUTED' for a in case.approvals)}")
print(f"payments {[(p['purpose'], p['amount']) for p in case.payments.executed]} · invariants {check_all(case)} · scan clean={cases.consistency_scan()['clean']}")
rows = [e for e in case.events if e.event == "autopilot.drove"]
print(f"{len(rows)} autopilot.drove rows on the ledger; the last one's basis:")
print("  " + json.dumps({k: v for k, v in rows[-1].data["basis"].items() if k != "policy_versions"}, ensure_ascii=False)[:400])
