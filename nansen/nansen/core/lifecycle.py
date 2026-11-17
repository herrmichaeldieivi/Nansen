"""Application lifecycle — granular state machine (master-map §state machine).

~34 states from PROSPECT to ACTIVE_STUDENT. Every transition carries:
required conditions, documents, deadline ref, responsible actor, evidence,
failure states, recovery action, escalation path.

Conventions: from_states={"*"} matches any state; to="*" means
"record, no state change" (parallel milestones like early fee payment).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

STATES = [
    "PROSPECT", "PROFILE_CREATED", "QUALIFICATION_ASSESSED",
    "ADMISSION_ROUTE_DETERMINED", "PROGRAMMES_SELECTED", "DOCUMENTS_REQUIRED",
    "DOCUMENTS_COLLECTED", "DOCUMENTS_VALIDATED", "TRANSLATIONS_READY",
    "APPLICATION_READY", "VPD_REQUESTED", "VPD_RECEIVED", "APPLICATION_SUBMITTED",
    "PAYMENT_CONFIRMED", "UNDER_REVIEW", "REMEDIATION", "FORWARDED", "ADMISSION",
    "FINANCING_READY", "VISA_READY", "VISA_SUBMITTED", "VISA_GRANTED",
    "HOUSING_SECURED", "TRAVEL", "ARRIVED", "ANMELDUNG", "INSURANCE_ACTIVE",
    "RESIDENCE_PERMIT", "ENROLMENT", "SEMESTER_PAYMENT", "COURSE_REGISTRATION",
    "ORIENTATION", "FIRST_DAY", "ACTIVE_STUDENT",
]


@dataclass
class Transition:
    event: str
    from_states: set[str]
    to: str
    required: tuple[str, ...] = ()
    require_values: dict[str, Any] = field(default_factory=dict)
    documents: tuple[str, ...] = ()
    deadline: str = ""
    actor: str = ""
    evidence: str = ""
    failures: tuple[str, ...] = ()
    recovery: str = ""
    escalation: str = ""


_REMED = {"DOCUMENTS_COLLECTED", "DOCUMENTS_VALIDATED", "TRANSLATIONS_READY",
          "APPLICATION_READY", "APPLICATION_SUBMITTED", "PAYMENT_CONFIRMED", "UNDER_REVIEW"}

TRANSITIONS: list[Transition] = [
    Transition("profile.created", {"PROSPECT"}, "PROFILE_CREATED",
               ("full_name", "nationality", "residence_country"), {}, ("passport",),
               "", "student", "profile record", ("incomplete-profile",),
               "Complete identity + education profile.", ""),
    Transition("qualification.done", {"PROSPECT", "PROFILE_CREATED"}, "QUALIFICATION_ASSESSED",
               ("hzb_category",), {}, ("school certificate", "transcript"),
               "QUALIFICATION_VERIFIED", "QualificationAgent", "HZB record + source + date",
               ("unknown-certificate",), "Counsellor review (Failure A).", "P2 advisor"),
    Transition("route.decided", {"QUALIFICATION_ASSESSED", "PROGRAMMES_SELECTED"},
               "ADMISSION_ROUTE_DETERMINED", ("route",), {}, (),
               "", "AdmissionRouteEngine", "verdict + source + confidence",
               ("conflicting-rules",), "Re-check DAAD/anabin; escalate.", "P2 advisor"),
    Transition("programmes.discovered", {"QUALIFICATION_ASSESSED", "ADMISSION_ROUTE_DETERMINED"},
               "PROGRAMMES_SELECTED", ("programmes",), {}, (),
               "", "ProgrammeDiscoveryAgent", "ranked programme shortlist",
               ("no-eligible-programme",), "Widen criteria or take Studienkolleg path.", "P3"),
    Transition("documents.required", {"PROGRAMMES_SELECTED", "ADMISSION_ROUTE_DETERMINED"},
               "DOCUMENTS_REQUIRED", ("required_docs",), {}, (),
               "", "DocumentVaultAgent", "required-docs list (route + country specific)",
               (), "", ""),
    Transition("documents.partial", {"PROGRAMMES_SELECTED", "DOCUMENTS_REQUIRED",
                                     "ADMISSION_ROUTE_DETERMINED"},  # 4.1: same origins as .collected
               "DOCUMENTS_REQUIRED", (), {}, (), "", "student", "vault checklist",
               ("stalled-collection",), "Nudge + source each missing doc.", ""),
    Transition("documents.collected", {"DOCUMENTS_REQUIRED", "PROGRAMMES_SELECTED",
                                       "ADMISSION_ROUTE_DETERMINED"}, "DOCUMENTS_COLLECTED",
               (), {}, ("passport", "certificate", "transcript"), "DOCUMENT_SUBMISSION",
               "student", "complete vault", ("missing-document",), "Missing-doc protocol (Failure B).", "P2"),
    Transition("documents.validated", {"DOCUMENTS_COLLECTED"}, "DOCUMENTS_VALIDATED",
               ("qc_status",), {}, (), "", "DocumentQCAgent", "QC pass report",
               ("name-mismatch", "grade-mismatch", "missing-page"), "Re-upload corrected docs (Failure B/C).", "P2"),
    Transition("translation.done", {"DOCUMENTS_VALIDATED", "DOCUMENTS_COLLECTED"},
               "TRANSLATIONS_READY", (), {}, ("certified translations",), "TRANSLATION_COMPLETE",
               "TranslatorAgent", "original + translation pairs",
               ("non-certified-output",), "Compliant re-translation (Failure C).", "P2"),
    Transition("documents.validated", {"TRANSLATIONS_READY"}, "APPLICATION_READY",
               ("qc_status",), {}, (), "DOCUMENT_BUFFER", "DocumentQCAgent",
               "final QC pass on originals + translations",
               ("translation-mismatch",), "Fix flagged pairs, re-validate.", "P2"),
    Transition("application.ready", {"TRANSLATIONS_READY", "DOCUMENTS_VALIDATED", "APPLICATION_READY"},
               "APPLICATION_READY", ("preflight_passed",), {}, (), "DOCUMENT_BUFFER",
               "CaseManagerAgent", "preflight report (Phase 12)",
               ("preflight-fail",), "Fix every flagged item before submit.", "P2"),
    Transition("vpd.submitted", {"APPLICATION_READY"}, "VPD_REQUESTED", ("vpd_id",),
               {}, ("VPD request",), "VPD_REQUEST", "VPDPreparationAgent", "VPD request receipt",
               ("uni-assist-backlog",), "Monitor; preserve timely-request evidence (Failure E).", "P2"),
    Transition("vpd.received", {"VPD_REQUESTED"}, "VPD_RECEIVED", ("vpd_id",), {}, ("VPD",),
               "", "uni-assist", "VPD document (valid 1 year)",
               ("vpd-delay",), "Contact uni-assist, then university if deadline at risk (Failure E).", "P1"),
    Transition("vpd.issued", {"VPD_REQUESTED"}, "VPD_RECEIVED", ("vpd_id",), {}, ("VPD",),
               "", "uni-assist", "VPD document", ("vpd-delay",), "As vpd.received.", "P1"),
    Transition("uniassist.decided", {"UNDER_REVIEW", "PAYMENT_CONFIRMED", "APPLICATION_SUBMITTED",
                                     "VPD_REQUESTED"}, "VPD_RECEIVED", ("ua_status",),
               {"ua_status": "VPD_ISSUED"}, ("VPD",), "", "uni-assist", "VPD document",
               ("vpd-delay",), "Apply to university before its deadline.", "P1"),
    Transition("uniassist.submitted", {"APPLICATION_READY", "VPD_REQUESTED", "VPD_RECEIVED"},
               "APPLICATION_SUBMITTED",
               ("uni_assist_id",), {}, (), "UNI_ASSIST_SUBMISSION", "UniAssistAgent",
               "paid MyAssist application", ("portal-downtime",), "Retry; keep receipt.", "P2"),
    Transition("portal.submitted", {"APPLICATION_READY", "VPD_RECEIVED"}, "APPLICATION_SUBMITTED",
               ("submission_id",), {}, (), "APPLICATION", "UniversityPortalAgent",
               "portal receipt", ("wrong-route",), "Correct route immediately if deadline open (Failure D).", "P1"),
    Transition("payment.confirmed", {"APPLICATION_SUBMITTED"}, "PAYMENT_CONFIRMED",
               ("transaction_id",), {}, (), "", "PaymentAgent", "receipt",
               ("payment-pending", "wrong-amount"), "Confirm with gateway; never trust vibes (Failure: Phase 13).", "P2"),
    Transition("payment.confirmed", {"*"}, "*",
               ("transaction_id",), {}, (), "", "PaymentAgent",
               "receipt recorded (fees occur throughout the journey)",
               (), "", ""),
    Transition("review.started", {"APPLICATION_SUBMITTED", "PAYMENT_CONFIRMED"}, "UNDER_REVIEW",
               (), {}, (), "", "TrackingAgent", "status = under review",
               (), "", ""),
    Transition("uniassist.decided", {"UNDER_REVIEW", "PAYMENT_CONFIRMED", "APPLICATION_SUBMITTED"},
               "FORWARDED", ("ua_status",), {}, (), "", "uni-assist", "forward/decision notice",
               ("formal-rejection",), "Classify rejection (Phase 16) → recovery per class.", "P2"),
    Transition("admission.decided", {"FORWARDED", "UNDER_REVIEW", "PAYMENT_CONFIRMED",
                                     "APPLICATION_SUBMITTED"}, "ADMISSION",
               (), {}, ("admission letter",), "", "university", "admission/conditional/rejection",
               ("rejection",), "Recovery depends on rejection class (Phase 16).", "P2"),
    Transition("documents.qc_failed", _REMED, "REMEDIATION", (), {}, (),
               "", "DocumentQCAgent", "issue list", ("missing-document", "translation-rejected"),
               "Missing-doc emergency protocol (Failure B).", "P2"),
    Transition("case.blocked", _REMED, "REMEDIATION", (), {}, (),
               "", "CaseManagerAgent", "block reason", ("blocked-case",),
               "Resolve blocker; re-validate; resume.", "P2"),
    Transition("documents.validated", {"REMEDIATION"}, "UNDER_REVIEW", ("qc_status",),
               {}, (), "", "DocumentQCAgent", "re-validation pass",
               (), "Re-submit to portal; verify upload.", ""),
    Transition("finance.confirmed", {"ADMISSION"}, "FINANCING_READY", (),
               {"status": "CONFIRMED"}, ("funding proof",), "FINANCE_PROOF",
               "FinanceAgent", "blocked-account / scholarship proof",
               ("insufficient-deposit",), "Top up / scholarship / commitment (Failure G).", "P1"),
    Transition("consulate.routed", {"FINANCING_READY"}, "VISA_READY", ("mission",),
               {}, (), "", "ConsularRoutingAgent", "mission + booking channel + source date",
               ("wrong-mission",), "Re-route before booking (Failure H).", "P2"),
    Transition("visa.appointment_booked", {"VISA_READY"}, "*", ("appointment_date",),
               {}, (), "VISA_APPOINTMENT_BOOK", "VisaAgent", "appointment reference",
               ("no-appointments",), "Monitor availability; never use agencies (Failure H).", "P2"),
    Transition("visa.submitted", {"VISA_READY"}, "VISA_SUBMITTED", ("visa_case_id",),
               {}, ("visa file",), "VISA_SUBMISSION", "VisaAgent", "submission receipt",
               ("incomplete-file",), "Complete checklist before submission.", "P1"),
    Transition("visa.granted", {"VISA_SUBMITTED"}, "VISA_GRANTED", (), {}, ("visa",),
               "", "German mission", "visa sticker", ("visa-delayed", "visa-refused"),
               "Monitor / classify refusal (Failures I, J).", "P1"),
    Transition("housing.options", {"VISA_GRANTED"}, "*", (), {}, (), "",
               "HousingAgent", "options list", ("no-vacancies",), "Expand radius/budget (Failure K).", "P3"),
    Transition("housing.secured", {"VISA_GRANTED"}, "HOUSING_SECURED", ("housing_case_id",),
               {}, ("lease",), "HOUSING_SECURED", "HousingAgent", "signed Anmeldung-ready contract",
               ("contract-issues", "scam",), "Verify landlord; keep temp backup (Failure K).", "P2"),
    Transition("travel.planned", {"HOUSING_SECURED"}, "TRAVEL", ("itinerary",), {}, (),
               "TRAVEL_READY", "TravelAgent", "flights + 14-night temp stay",
               ("booking-cancellation",), "Rebook inside arrival buffer.", "P3"),
    Transition("arrival.confirmed", {"TRAVEL"}, "ARRIVED", (), {}, (),
               "", "student", "arrival stamp", (), "", ""),
    Transition("anmeldung.registered", {"TRAVEL", "ARRIVED"}, "ANMELDUNG", ("certificate",),
               {}, ("Meldebescheinigung",), "ANMELDUNG", "AnmeldungAgent", "registration certificate",
               ("no-slots",), "Retry daily 07:00; escalate.", "P2"),
    Transition("insurance.confirmed", {"ANMELDUNG"}, "INSURANCE_ACTIVE", ("m10_receipt",),
               {}, ("M10",), "INSURANCE_ACTIVE", "InsuranceAgent", "M10 sent to university",
               ("m10-delay",), "Chase insurer; no M10 → no enrolment.", "P1"),
    Transition("insurance.confirmed", {"*"}, "*", ("m10_receipt",), {}, ("M10",),
               "", "InsuranceAgent", "M10 receipt recorded", (), "", ""),
    Transition("permit.applied", {"ANMELDUNG", "INSURANCE_ACTIVE"}, "*", ("permit_id",),
               {}, (), "", "ResidencePermitAgent", "appointment + file",
               ("missing-enrolment-cert",), "File with admission cert; add enrolment later.", "P2"),
    Transition("permit.issued", {"ANMELDUNG", "INSURANCE_ACTIVE"}, "RESIDENCE_PERMIT",
               ("permit_id",), {}, ("permit card",), "RESIDENCE_PERMIT",
               "ResidencePermitAgent", "permit (renew before expiry)",
               ("permit-delay",), "Start renewal early; keep visa valid.", "P1"),
    Transition("payment.semester_fee", {"*"}, "*", (), {}, (), "",
               "PaymentAgent", "semester-fee receipt", ("fee-not-posted",),
               "Pay before enrolment deadline; keep proof.", "P1"),
    Transition("enrolment.completed", {"ANMELDUNG", "INSURANCE_ACTIVE", "RESIDENCE_PERMIT"},
               "ENROLMENT", ("admission_letter", "semester_fee_paid", "m10_receipt"), {},
               ("matriculation",), "ENROLMENT", "EnrolmentAgent", "matriculation number",
               ("cant-enrol",), "Checklist: acceptance, fee, M10, docs, deadline, residence (Failure L).", "P0"),
    Transition("courses.registered", {"ENROLMENT"}, "COURSE_REGISTRATION",
               ("registered_courses",), {}, (), "", "CourseRegistrationAgent",
               "module + exam registrations", ("overbooked", "missed-prereq"),
               "See Prüfungsordnung; pick alternatives.", "P3"),
    Transition("orientation.planned", {"COURSE_REGISTRATION"}, "ORIENTATION",
               ("orientation_schedule",), {}, (), "", "OrientationAgent", "orientation plan",
               (), "", ""),
    Transition("services.linked", {"ORIENTATION"}, "*", (), {}, (), "",
               "StudentServicesAgent", "service links", (), "", ""),
    Transition("firstday.reached", {"ORIENTATION"}, "FIRST_DAY", (), {}, (),
               "", "student", "address + residence + insurance + accounts + timetable",
               (), "", ""),
    Transition("study.activated", {"FIRST_DAY"}, "ACTIVE_STUDENT", (), {}, (),
               "", "university", "active enrolment", (), "", ""),
    Transition("tracking.updated", {"*"}, "*", (), {}, (), "", "TrackingAgent",
               "unified status view", (), "", ""),
]


def step(event: str, state: str, payload: dict | None = None,
         facts: dict | None = None) -> dict:
    """Attempt one lifecycle transition. Pure function (no IO)."""
    payload, facts = payload or {}, facts or {}
    avail = {**facts, **payload}
    known = [t for t in TRANSITIONS if t.event == event]
    if not known:
        return {"moved": False, "observed": True, "held": False, "state": state,
                "missing": [], "spec": None,
                "message": f"Event '{event}' observed; case stays {state}."}
    cands = [t for t in known if "*" in t.from_states or state in t.from_states]
    eligible = [t for t in cands
                if all(avail.get(k) == v for k, v in t.require_values.items())]
    # prefer the most specific (most require_values); stable by definition order
    eligible.sort(key=lambda t: len(t.require_values), reverse=True)
    if not eligible:
        expected = sorted({s for t in known for s in t.from_states})
        return {"moved": False, "observed": False, "held": True, "state": state,
                "missing": [], "spec": None, "expected": expected,
                "message": f"Event '{event}' arrived in {state} (expected {expected}) — held."}
    t = eligible[0]
    missing = [k for k in t.required if k not in avail or avail[k] in (None, "")]
    if missing:
        return {"moved": False, "observed": False, "held": False, "state": state,
                "missing": missing, "spec": t,
                "message": f"Case paused at {state}: '{event}' missing {missing}."}
    new_state = state if t.to == "*" else t.to
    return {"moved": True, "observed": False, "held": False, "state": new_state,
            "missing": [], "spec": t,
            "message": f"{state} → {new_state} on '{event}'."}


def merge_facts(facts: dict, payload: dict) -> dict:
    out = dict(facts)
    for k, v in payload.items():
        if k not in ("event", "case"):
            out[k] = v
    return out


NEXT_AGENTS: dict[str, list[str]] = {
    "PROFILE_CREATED": ["QualificationAgent"],
    "QUALIFICATION_ASSESSED": ["AdmissionRouteAgent"],
    "ADMISSION_ROUTE_DETERMINED": ["ProgrammeDiscoveryAgent"],
    "PROGRAMMES_SELECTED": ["DocumentVaultAgent"],
    "DOCUMENTS_REQUIRED": ["DocumentVaultAgent"],
    "DOCUMENTS_COLLECTED": ["DocumentQCAgent"],
    "DOCUMENTS_VALIDATED": ["TranslatorAgent"],
    "TRANSLATIONS_READY": ["DocumentQCAgent"],
    "APPLICATION_READY": ["VPDPreparationAgent", "UniAssistAgent", "UniversityPortalAgent"],
    "VPD_REQUESTED": ["TrackingAgent"],
    "VPD_RECEIVED": ["UniversityPortalAgent", "UniAssistAgent"],
    "APPLICATION_SUBMITTED": ["PaymentAgent"],
    "PAYMENT_CONFIRMED": ["TrackingAgent"],
    "UNDER_REVIEW": ["TrackingAgent"],
    "REMEDIATION": ["DocumentVaultAgent", "EscalationAgent"],
    "FORWARDED": ["TrackingAgent"],
    "ADMISSION": ["FinanceAgent", "DeadlineManagerAgent"],
    "FINANCING_READY": ["ConsularRoutingAgent"],
    "VISA_READY": ["VisaAgent"],
    "VISA_SUBMITTED": ["TrackingAgent"],
    "VISA_GRANTED": ["HousingAgent"],
    "HOUSING_SECURED": ["TravelAgent"],
    "TRAVEL": ["AnmeldungAgent"],
    "ARRIVED": ["AnmeldungAgent"],
    "ANMELDUNG": ["ResidencePermitAgent", "InsuranceAgent"],
    "INSURANCE_ACTIVE": ["EnrolmentAgent"],
    "RESIDENCE_PERMIT": ["EnrolmentAgent"],
    "ENROLMENT": ["CourseRegistrationAgent"],
    "SEMESTER_PAYMENT": ["EnrolmentAgent"],
    "COURSE_REGISTRATION": ["OrientationAgent"],
    "ORIENTATION": ["StudentServicesAgent"],
    "FIRST_DAY": ["TrackingAgent"],
    "ACTIVE_STUDENT": [],
}


def next_agents(state: str) -> list[str]:
    return NEXT_AGENTS.get(state, [])


def describe() -> dict:
    return {"states": STATES,
            "transitions": [{"event": t.event, "from": sorted(t.from_states), "to": t.to,
                             "required": list(t.required), "actor": t.actor,
                             "evidence": t.evidence, "failures": list(t.failures),
                             "recovery": t.recovery, "escalation": t.escalation}
                            for t in TRANSITIONS]}


# ---------------------------------------------------------------------------
# Read-only views for the explaining chairs (Build 4.8, `case.explain`).
# Pure functions over the table above. No IO, no state change, no AI.
# ---------------------------------------------------------------------------
import hashlib as _hashlib
import json as _json


def lifecycle_version() -> str:
    """Content hash of the table: the version an explanation is bound to."""
    blob = _json.dumps(describe(), sort_keys=True, default=str).encode()
    return f"lifecycle:{_hashlib.sha256(blob).hexdigest()[:12]}"


def transition_id(t: Transition) -> str:
    return f"transition:{t.event}->{t.to}"


def outgoing(state: str) -> list[Transition]:
    """Transitions a case in `state` can take next (state-specific first, wildcard last)."""
    specific = [t for t in TRANSITIONS if state in t.from_states]
    wild = [t for t in TRANSITIONS if "*" in t.from_states and t.event != "tracking.updated"]
    return specific + wild


def explain_slice(state: str, facts: dict | None = None) -> dict:
    """The deterministic answer to 'where am I and what happens next'.

    Returns only what the table and the given facts say: the current state and its index,
    the outgoing transitions with their spec (actor, evidence, deadline, documents, recovery,
    escalation) and, when facts are given, which required facts are still missing per
    transition. Ids in here are the ONLY ids an explanation may cite.
    """
    state = str(state or "PROSPECT").upper()
    idx = STATES.index(state) if state in STATES else -1
    facts = facts or {}
    outs = []
    for t in outgoing(state):
        missing = [k for k in t.required if k not in facts or facts.get(k) in (None, "", [], {}, False)]
        outs.append({"id": transition_id(t), "event": t.event, "to": (state if t.to == "*" else t.to),
                     "stays": t.to == "*", "actor": t.actor, "evidence": t.evidence, "deadline": t.deadline,
                     "documents": list(t.documents), "required": list(t.required),
                     "missing": missing if facts else list(t.required), "facts_known": bool(facts),
                     "failures": list(t.failures), "recovery": t.recovery, "escalation": t.escalation})
    # the "main road": the first state-specific transition that moves the case forward
    forward = [o for o in outs if not o["stays"] and o["to"] != state]
    return {"state": state, "state_id": f"state:{state}", "state_index": idx, "states_total": len(STATES),
            "progress_pct": (round(100 * idx / (len(STATES) - 1)) if idx >= 0 else 0),
            "next_agents": next_agents(state), "outgoing": outs,
            "main_next": forward[0] if forward else None,
            "lifecycle_version": lifecycle_version()}
