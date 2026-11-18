"""End-to-end proof that every one of the 30 agents is wired, not just present.

`tests/test_agents.py` calls agents in isolation. This module runs ONE real
application case through the domain services — exactly the path a browser/API
client takes — and records every `ServiceBase._run` call. The assertions are:

1. all 30 registry agents are actually invoked by a service on a live case;
2. each of them leaves the evidence it is responsible for (a spine event or a
   field on the case), so "invoked" cannot mean "called and ignored";
3. the journey still reaches ACTIVE_STUDENT and the consistency scan is clean.

If an agent is ever unplugged from its service, demoted to a stub, or made to
run without a case, this suite fails with the agent's name.
"""
from __future__ import annotations

import pytest

from nansen.agents import REGISTRY
from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.services import ServiceBase, auto_approver
from nansen.services.application import ApplicationService
from nansen.services.documents import DocumentService
from nansen.services.eligibility import EligibilityService
from nansen.services.enrolment import EnrolmentService
from nansen.services.outreach import OutreachService
from nansen.services.platform import PlatformService
from nansen.services.postadmission import PostAdmissionService

STUDENT = {"full_name": "Layla Haddad", "nationality": "Syrian",
           "residence_country": "Jordan", "birthdate": "2002-05-01",
           "email": "layla@example.com", "education_country": "Syria",
           "gpa_percent": 82.0}
CERT = {"country": "Syria", "year": 2020, "title": "Al-Shahada Al-Thanawiyya",
        "gpa_percent": 82.0, "subjects": ["Maths", "Physics"]}
CONSENTS = {"admissions": True, "visa": True, "finance": True, "housing": True}
FILES = [{"type": t,
          "language": ("ar" if t in ("DegreeCertificate", "Transcript", "School recognition evidence") else "en"),
          "certified": t == "Passport", "content": f"scan-{t}"}
         for t in ["Passport", "DegreeCertificate", "Transcript",
                   "LanguageCertificate", "CV", "School recognition evidence"]]
VISA_DOCS = ["Passport", "AdmissionLetter", "BlockedAccountProof", "HealthInsurance",
             "BiometricPhotos", "VisaForms", "CV_Motivation"]

# Every agent must produce at least one of these spine events (or case field).
EVIDENCE = {
    "QualificationAgent": ("event", "qualification.done"),
    "ProgrammeDiscoveryAgent": ("event", "programmes.discovered"),
    "LanguageAgent": ("event", "language.assessed"),
    "AdmissionRouteAgent": ("event", "route.proposed"),
    "DocumentVaultAgent": ("event", "documents.collected"),
    "TranslatorAgent": ("event", "translation.done"),
    "DocumentQCAgent": ("event", "documents.validated"),
    "VPDPreparationAgent": ("event", "vpd.submitted"),
    "UniAssistAgent": ("event", "uniassist.submitted"),
    "UniversityPortalAgent": ("event", "portal.submitted"),
    "DeadlineManagerAgent": ("event", "deadlines.cascaded"),
    "PaymentAgent": ("event", "payment.confirmed"),
    "TrackingAgent": ("event", "case.explained"),
    "VisaAgent": ("event", "visa.granted"),
    "ConsularRoutingAgent": ("event", "consulate.routed"),
    "FinanceAgent": ("event", "finance.confirmed"),
    "InsuranceAgent": ("event", "insurance.confirmed"),
    "HousingAgent": ("event", "housing.secured"),
    "TravelAgent": ("event", "travel.planned"),
    "AnmeldungAgent": ("event", "anmeldung.registered"),
    "ResidencePermitAgent": ("event", "permit.issued"),
    "EnrolmentAgent": ("event", "enrolment.completed"),
    "CourseRegistrationAgent": ("event", "courses.registered"),
    "OrientationAgent": ("event", "orientation.planned"),
    "StudentServicesAgent": ("event", "services.linked"),
    # Monitoring is a fleet-wide watcher: its evidence is its dashboard answer,
    # not a per-case field (a quiet case correctly writes nothing).
    "MonitoringAgent": ("call", "dashboard"),
    "EscalationAgent": ("event", "escalation.opened"),
    "PrivacyGDPRAgent": ("event", "privacy.consent_updated"),
    "CaseManagerAgent": ("event", "case.explained"),
    "OutreachAgent": ("event", "outreach.sent"),
}


@pytest.fixture
def calls(monkeypatch):
    """Record every top-level agent invocation made by a service."""
    seen: list[tuple[str, str, str, bool, dict]] = []
    original = ServiceBase._run

    def recording_run(self, agent_name, case_id, payload):
        res = original(self, agent_name, case_id, payload)
        seen.append((agent_name, case_id, res.status.value, res.success, res.data or {}))
        return res

    monkeypatch.setattr(ServiceBase, "_run", recording_run)
    return seen


def run_full_journey(cases):
    """Drive one case from PROSPECT to ACTIVE_STUDENT through the services."""
    bus = EventBus()
    cases = cases or CaseStore(bus=bus)
    el = EligibilityService(cases, bus)
    doc = DocumentService(cases, bus)
    app = ApplicationService(cases, bus)
    post = PostAdmissionService(cases, bus)
    enr = EnrolmentService(cases, bus)
    plat = PlatformService(cases, bus)
    out = OutreachService(cases, bus)

    case = cases.create(student=STUDENT, programme_id="tu-berlin-bsc-cs")
    cid = case.case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    approve = auto_approver(owner, tag="e2e")

    def ok(r):
        assert r.get("ok"), r.get("error", r)
        return r

    # ---- platform consent -------------------------------------------------
    ok(plat.grant_consent(cid, CONSENTS))

    # ---- eligibility & route ---------------------------------------------
    ok(el.assess(cid, CERT))
    ok(el.discover(cid, field="Computer Science"))
    ok(el.select(cid, "tu-berlin-bsc-cs"))
    ok(el.record_language_profile(cid, german_level="B2", english_level="B2",
                                  german_test="TestDaF 4x4"))
    ok(el.check_language(cid))
    ok(el.classify(cid))
    ok(el.confirm_route(cid, approve))

    # ---- documents --------------------------------------------------------
    ok(doc.ingest(cid, FILES))
    ok(doc.validate(cid))
    ok(doc.translate(cid))
    ok(doc.validate(cid))

    # ---- application ------------------------------------------------------
    ok(app.cascade(cid, "2026-07-15", "application"))
    prep = app.prepare_payment(cid, "UNI_ASSIST_FEE")["prep"]
    ok(app.execute_payment(cid, prep["prep_id"], approve))
    ok(doc.preflight(cid, today="2026-04-01"))
    ok(doc.vpd_request(cid))
    ok(app.submit_uniassist(cid, approve))
    ok(app.review_started(cid))
    ok(app.record_ua_decision(cid, "VPD_ISSUED"))
    ok(doc.preflight(cid, today="2026-05-01", for_university=True))
    ok(app.submit_portal(cid, approve))
    ok(app.record_portal_decision(cid, "CONDITIONAL",
                                  ["Enrolment in person by 30 Sept"]))

    # ---- post-admission ---------------------------------------------------
    ok(app.cascade(cid, "2026-08-01", "post_admission"))
    ok(post.record_finance(cid, 11904))
    ok(post.record_insurance(cid, "TK", "TK-123456"))
    ok(post.route_consular(cid))
    ok(post.visa_book(cid, "2026-08-20", approve))
    vprep = app.prepare_payment(cid, "VISA_FEE")["prep"]
    ok(app.execute_payment(cid, vprep["prep_id"], approve))
    ok(post.visa_submit(cid, VISA_DOCS, approve))
    ok(post.visa_poll(cid, "GRANTED"))
    ok(post.housing_search(cid, 500))
    opts = cases.get(cid).housing.options
    ok(post.housing_secure(cid, (opts[0].get("id", "DORM-1") if opts else "DORM-1"),
                           "DORM", "Studierendenwerk Berlin", "2026-09-15"))
    ok(post.travel_plan(cid, "AMM", "BER", "2026-10-01"))
    ok(post.arrival(cid))

    # ---- enrolment --------------------------------------------------------
    ok(enr.anmeldung(cid, "2026-09-20"))
    ok(enr.permit_apply(cid))
    ok(enr.permit_issue(cid))
    spre = app.prepare_payment(cid, "SEMESTER_FEE")["prep"]
    ok(app.execute_payment(cid, spre["prep_id"], approve))
    ok(enr.confirm_enrolment(cid, approve))
    ok(enr.register_courses(cid))
    ok(enr.orientation(cid))
    ok(enr.link_services(cid))
    ok(enr.first_day(cid))
    ok(enr.activate(cid))

    # ---- platform: explain, watch, escalate -------------------------------
    ok(plat.explain_transition(cid, "case.noted"))
    ok(app.tracking(cid, "Where is my application?", today="2026-11-18"))
    ok(plat.check_monitoring([cid], today="2026-11-18"))
    ok(plat.open_ticket(cid, "QA: manual ticket", "P2"))

    # ---- outreach (ledger-only, owner-driven) -----------------------------
    c = ok(out.add_contact(cid, owner, {"name": "Dr. Anna Weber",
                                        "email": "anna.weber@tu-berlin.de",
                                        "kind": "COURSE_COORDINATOR"}))
    draft = ok(out.draft(cid, c["contact"]["contact_id"],
                         "Do I need an APS certificate?", today="2026-11-18"))
    ok(out.mark_sent(cid, owner, c["contact"]["contact_id"],
                     "Do I need an APS certificate?", draft["draft"]["subject"],
                     draft["draft"]["body"], sent_at="2026-11-18"))
    ok(out.board(cid, today="2026-11-18", record=True))

    return cases, cid


def test_all_thirty_agents_run_through_services_on_one_live_case(calls):
    cases, cid = run_full_journey(CaseStore(bus=EventBus()))

    invoked = {name for name, _, _, _, _ in calls}
    assert invoked == set(REGISTRY), (
        f"agents never invoked by any service: {sorted(set(REGISTRY) - invoked)}; "
        f"invoked but not in registry: {sorted(invoked - set(REGISTRY))}")
    assert len(REGISTRY) == 30

    # Every call names the live case, and every call resolved (no crash / no silent refusal).
    assert all(c == cid for _, c, _, _, _ in calls)
    failed = [(n, s) for n, _, s, ok, _ in calls if not ok and s not in
              ("NEEDS_INPUT", "BLOCKED")]
    assert not failed, f"agents failed end-to-end: {failed}"

    case = cases.get(cid)
    assert case.status == "ACTIVE_STUDENT"
    assert cases.consistency_scan()["clean"], cases.consistency_scan()["violations"]


def test_each_agent_leaves_its_own_evidence(calls):
    cases, cid = run_full_journey(CaseStore(bus=EventBus()))
    case = cases.get(cid)
    events = {e.event for e in case.events}

    by_agent: dict[str, list[dict]] = {}
    for name, _, _, ok, data in calls:
        if ok:
            by_agent.setdefault(name, []).append(data)

    missing = []
    for agent, (kind, value) in EVIDENCE.items():
        if kind == "event":
            if value not in events:
                missing.append(f"{agent} -> event {value!r}")
        elif kind == "field":
            if not getattr(case, value, None):
                missing.append(f"{agent} -> field {value!r}")
        elif kind == "call":
            if not any(value in d for d in by_agent.get(agent, [])):
                missing.append(f"{agent} -> result key {value!r}")
    assert not missing, "agents invoked without leaving evidence: " + "; ".join(missing)


LEASE = {"ref": "lease-1", "rent_cold": 350, "deposit": 700,
         "notice_period_months": 3, "tenant": "Layla Haddad",
         "start_date": "2026-09-15"}
INSURANCE = {"ref": "ins-1", "insurance_type": "STATUTORY",
             "insured_name": "Layla Haddad", "start_date": "2026-10-01"}


def test_harnessed_review_flows_reach_the_spine_as_proposals(calls):
    """The second face of the form agents: review-only paths used before a booking.

    Each service records its `*.reviewed` / `*.prefilled` event, and the AI's
    extraction stays a proposal — the record itself is untouched until the
    student confirms (R-AI-ADVISORY).
    """
    cases, cid = run_full_journey(CaseStore(bus=EventBus()))
    post = PostAdmissionService(cases)
    enr = EnrolmentService(cases)

    # reviews are free re-reads: they may run at any point, before or after the act
    assert post.visa_review(cid, [], today="2026-09-01")["ok"]
    assert post.insurance_review(cid, [], policy=INSURANCE, today="2026-09-01")["ok"]
    assert post.housing_review(cid, [], lease=LEASE, today="2026-09-01")["ok"]
    # prefill is deterministic and refuses to invent a missing fact: the secured
    # housing record in this journey carries no street address, so it asks by name.
    pf = enr.anmeldung_prefill(cid, move_in_date="2026-09-15", today="2026-09-20")
    assert not pf["ok"] and "address" in pf["missing"]
    assert enr.anmeldung_review(cid, [], today="2026-09-20")["ok"]
    assert enr.permit_review(
        cid, [], permit={"permit_id": "P-1", "valid_from": "2026-11-20",
                         "valid_until": "2027-08-31",
                         "appointment_date": "2026-11-20"},
        today="2026-10-01", visa_expiry="2026-11-15")["ok"]

    events = {e.event for e in cases.get(cid).events}
    assert {"visa.reviewed", "insurance.reviewed", "housing.reviewed",
            "anmeldung.prefilled", "anmeldung.reviewed", "permit.reviewed"} <= events

    case = cases.get(cid)
    # proposals are recorded next to the declared facts, never in their place
    assert case.insurance.reading and not case.insurance.reading.get("confirmed")
    assert case.housing.lease_reading and not case.housing.lease_reading.get("confirmed")
    assert case.residence.anmeldung_reading
    assert case.residence.permit_reading
    assert not case.residence.permit_reading.get("confirmed")


def test_tracking_and_case_manager_are_distinguishable_on_the_ledger(calls):
    cases, cid = run_full_journey(CaseStore(bus=EventBus()))
    rows = [e for e in cases.get(cid).events if e.event == "case.explained"]
    engines = {r.data.get("basis", {}).get("engine") for r in rows}
    # TrackingAgent explains from the lifecycle table with a `question` flag;
    # CaseManagerAgent explains a hypothetical transition with an `event`.
    assert "lifecycle-table" in engines
    assert any("event" in (r.data.get("basis") or {}) for r in rows)
    assert any("question" in (r.data.get("basis") or {}) for r in rows)
