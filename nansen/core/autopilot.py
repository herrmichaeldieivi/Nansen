"""Build 6.0 — Autopilot: the case drives itself to the next place a human is needed, then hands over a stop card.

The metaphor: a self-driving car on a road with five level crossings. Between crossings it drives (runs the
services in lifecycle order, agents ask each other through the switchboard); at every crossing it STOPS and shows
the passenger a card — sign this, upload that, tell me this fact, or "the world has to answer first" (uni-assist,
the embassy, the landlord). It never drives through a crossing. It never invents a fact to keep moving.

Three parts, deliberately separated:

  * `plan(case, today)`  — PURE. Reads the case, returns the next `Step` (a service call the robot may do alone)
                            or a `Stop` (why a human / the outside world is needed). No IO, no model.
  * `Autopilot.drive()`  — the runner: repeats plan → do until a Stop, a budget, or a refusal. Every service call
                            goes through the same spine as a hand-driven case (same events, same approvals, same
                            R-* rules). The run itself is written to the ledger as ONE `autopilot.drove` event
                            whose basis carries the journey (steps taken, the stop card, budget, policy versions).
  * `Stop` kinds         — APPROVAL (a gate: sign it), INPUT (facts only you know), UPLOAD (documents), EXTERNAL
                            (waiting on a third party), BLOCKED (a floor said no; a human must look), DONE.

Kernel rules honoured: AI never lives here (this file imports no model); the five gates need the owner's signature
(an `approver` returning None ⇒ stop card, approvals stay PENDING for POST /approve); a floor BLOCK stops the car;
facts come from the case + versioned policy, never from defaults invented to keep driving. Deterministic: same case
+ same inputs ⇒ same plan (`plan()` is what the tests pin).
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timezone
from typing import Any, Callable

from .case import ApplicationCase, ApprovalStatus
from .clock import iso_now, today as clock_today
from .policy import policy_versions

AUTOPILOT_VERSION = "2026.09.0"

# Stop kinds — who has to act for the car to move again.
APPROVAL, INPUT, UPLOAD, EXTERNAL, BLOCKED, DONE = "APPROVAL", "INPUT", "UPLOAD", "EXTERNAL", "BLOCKED", "DONE"

# Facts the robot may never guess. If a step needs one and the case does not carry it → INPUT stop card.
_NEVER_GUESS = ("certificate", "field_of_interest", "language_profile", "files", "amount_provided", "insurance",
                "appointment_date", "visa_documents", "housing_choice", "travel", "move_in_date", "arrival_date")


@dataclass
class Step:
    service: str            # EligibilityService | DocumentService | ApplicationService | PostAdmissionService | EnrolmentService | PlatformService
    method: str
    args: dict = field(default_factory=dict)
    why: str = ""
    gate: str = ""          # ROUTE | PAYMENT | SUBMISSION | VISA | ENROLMENT when the step passes an approval gate
    needs_approver: bool = False

    def label(self) -> str:
        return f"{self.service}.{self.method}"


@dataclass
class Stop:
    kind: str
    title: str
    detail: str = ""
    need: list[str] = field(default_factory=list)      # input keys / document types / approval ids
    approval: dict | None = None                       # {approval_id, scope, op, summary, facts_hash, bound_policy}
    next_step: str = ""                                # the service call that will run once the need is met
    resume_hint: str = ""                              # what to POST to move again

    def to_dict(self) -> dict:
        return asdict(self)


def _fee_done(case: ApplicationCase, purpose: str) -> bool:
    return any(isinstance(p, dict) and p.get("purpose") == purpose and p.get("status") == "CONFIRMED" for p in case.payments.executed)


def _prep_open(case: ApplicationCase, purpose: str) -> dict | None:
    return next((p for p in case.payments.prepared if isinstance(p, dict) and p.get("purpose") == purpose and p.get("status") != "EXECUTED"), None)


def _pending_approval(case: ApplicationCase, op: str) -> Any:
    return next((a for a in case.approvals if a.op == op and a.status == ApprovalStatus.PENDING), None)


def _approval_card(ap: Any) -> dict:
    """What the owner sees before signing. 6.1 adds the exact bound facts, status and requester so a UI can render
    "you are signing THESE facts under THESE rule versions" without a second read."""
    return {"approval_id": ap.approval_id, "scope": ap.scope, "op": ap.op, "summary": ap.summary,
            "facts_hash": ap.facts_hash, "bound_policy": dict(ap.bound_policy or {}), "requested_at": ap.requested_at,
            "bound_paths": dict(ap.bound_paths or {}), "status": getattr(ap.status, "value", str(ap.status)),
            "requested_by": ap.requested_by}


def _lang_ready(case: ApplicationCase) -> bool:
    """Mirror of the preflight rule: READY passes; a conditional-language programme only warns."""
    return (case.language.status or "") == "READY" or bool(case.programmes.selected.get("conditional_language"))


def plan(case: ApplicationCase, inputs: dict | None = None, today: str | None = None) -> Step | Stop:
    """PURE planner. `inputs` = facts the student handed over for this drive (never persisted by the planner itself;
    the service that consumes a fact writes it). Returns the next Step or the Stop card."""
    inputs = inputs or {}
    today = today or clock_today().isoformat()
    s = case.status
    sel = case.programmes.selected or {}
    route = case.route.route

    # ---------------- consent first: nothing is processed before the student says so ----------------
    if not case.consents:
        if inputs.get("consents"):
            return Step("PlatformService", "grant_consent", {"consents": inputs["consents"]}, "consent before any processing")
        return Stop(INPUT, "Consent needed before anything is processed", "Which purposes may Nansen process your data for?",
                    need=["consents"], next_step="PlatformService.grant_consent", resume_hint="POST /case/{id}/autopilot with inputs.consents")

    # ---------------- phase 1: eligibility ----------------
    if not case.qualification.hzb_category:
        if inputs.get("certificate"):
            return Step("EligibilityService", "assess", {"certificate": inputs["certificate"]}, "classify the school-leaving certificate")
        return Stop(INPUT, "Tell me about your school-leaving certificate", "Country, title, year and grade — the robot classifies it against anabin.",
                    need=["certificate"], next_step="EligibilityService.assess", resume_hint="inputs.certificate = {country, title, year, gpa_percent}")
    if case.qualification.hzb_category == "UNKNOWN":
        return Stop(BLOCKED, "Certificate not recognised", "The anabin table has no row for this certificate — a counsellor must look.", need=["counsellor"])
    if not sel.get("programme_id"):
        if not case.programmes.shortlist:
            if inputs.get("field_of_interest") is not None:
                return Step("EligibilityService", "discover", {"field": inputs["field_of_interest"], "degree": inputs.get("degree_level", "")}, "build the shortlist")
            return Stop(INPUT, "What do you want to study?", "A field (e.g. Computer Science) and degree level; the robot filters the catalogue.",
                        need=["field_of_interest"], next_step="EligibilityService.discover")
        if inputs.get("programme_id"):
            return Step("EligibilityService", "select", {"programme_id": inputs["programme_id"]}, "the student's click selects")
        return Stop(INPUT, "Pick a programme from your shortlist", "The robot never selects for you.",
                    need=["programme_id"], next_step="EligibilityService.select",
                    resume_hint="options: " + ", ".join(p.get("programme_id", "") for p in case.programmes.shortlist[:8]))
    if not case.language.status:
        if inputs.get("language_profile"):
            return Step("EligibilityService", "record_language_profile", dict(inputs["language_profile"]), "record levels/tests")
        if any(getattr(case.student, k, None) for k in ("german_level", "english_level", "german_test", "english_test")):
            return Step("EligibilityService", "check_language", {}, "compare levels with the programme requirement")
        return Stop(INPUT, "Your language levels and tests", "German/English level and any test taken (TestDaF, IELTS…).",
                    need=["language_profile"], next_step="EligibilityService.record_language_profile")
    if not route:
        if case.route.proposal is None:
            return Step("EligibilityService", "classify", {}, "route proposal (advisory)")
        return Step("EligibilityService", "confirm_route", {}, "ROUTE gate", gate="ROUTE", needs_approver=True)

    # ---------------- phase 2: documents ----------------
    qc = case.documents.qc.get("qc_status") or case.documents.qc.get("status")
    if s in ("ADMISSION_ROUTE_DETERMINED", "PROGRAMMES_SELECTED", "DOCUMENTS_REQUIRED", "REMEDIATION"):
        missing = list(case.documents.checklist.get("missing") or [])
        held = list(case.documents.checklist.get("held") or [])
        if inputs.get("files"):
            return Step("DocumentService", "ingest", {"files": inputs["files"]}, "vault intake (AI reads, student confirms)")
        if not case.documents.items:
            return Step("DocumentService", "ingest", {"files": []}, "build the checklist") if not case.documents.checklist else \
                Stop(UPLOAD, "Upload your documents", "The checklist is built from route + programme + country.", need=missing, next_step="DocumentService.ingest")
        if held:
            return Stop(UPLOAD, "A document is on HOLD", "The AI reading disagreed with the label; confirm or replace it.", need=held,
                        next_step="DocumentService.confirm_reading / resolve_hold")
        if missing:
            return Stop(UPLOAD, "Documents still missing", "Upload the rest; the robot re-checks the checklist.", need=missing, next_step="DocumentService.ingest")
    if s == "DOCUMENTS_COLLECTED":
        return Step("DocumentService", "validate", {}, "QC pass 1 (floor + AI eyes)")
    if s == "DOCUMENTS_VALIDATED":
        if inputs.get("translations"):
            return Step("DocumentService", "translate", {"translations": inputs["translations"]}, "verify translation pairs")
        return Step("DocumentService", "translate", {}, "dispatch to sworn translators")
    if s == "TRANSLATIONS_READY":
        if qc != "PASS" or not case.documents.translations:
            return Step("DocumentService", "validate", {}, "QC pass 2 (pairs included)")
        if not case.documents.preflight.get("passed"):
            if not _lang_ready(case):
                return Stop(INPUT, "Language requirement not met yet", f"Status {case.language.status}: the programme needs {sel.get('language_cert_required', [])}.",
                            need=["language_profile"], next_step="EligibilityService.record_language_profile")
            if route in ("UNI_ASSIST", "STUDIENKOLLEG") and not _fee_done(case, "UNI_ASSIST_FEE"):
                prep = _prep_open(case, "UNI_ASSIST_FEE")
                if prep is None:
                    return Step("ApplicationService", "prepare_payment", {"purpose": "UNI_ASSIST_FEE"}, "fee from money_facts")
                return Step("ApplicationService", "execute_payment", {"prep_id": prep["prep_id"]}, "PAYMENT gate", gate="PAYMENT", needs_approver=True)
            return Step("DocumentService", "preflight", {"today": today}, "submission preflight")
    if s == "REMEDIATION":
        return Stop(BLOCKED, "QC failed — remediation", str(case.documents.qc.get("failure_code") or "see issues"),
                    need=[str(i) for i in (case.documents.qc.get("issues") or [])][:6], next_step="DocumentService.ingest (replacements)")

    # ---------------- phase 3: application ----------------
    if s == "APPLICATION_READY":
        if not case.deadlines and sel.get("deadline"):
            return Step("ApplicationService", "cascade", {"anchor": sel.get("international_deadline") or sel["deadline"], "stage": "application"}, "deadline cascade")
        if sel.get("vpd_required") and case.documents.vpd.get("status") not in ("SUBMITTED", "ISSUED"):
            return Step("DocumentService", "vpd_request", {}, "VPD request via uni-assist")
        if route == "UNI_ASSIST":
            if not _fee_done(case, "UNI_ASSIST_FEE"):
                prep = _prep_open(case, "UNI_ASSIST_FEE")
                if prep is None:
                    return Step("ApplicationService", "prepare_payment", {"purpose": "UNI_ASSIST_FEE"}, "fee from money_facts")
                return Step("ApplicationService", "execute_payment", {"prep_id": prep["prep_id"]}, "PAYMENT gate", gate="PAYMENT", needs_approver=True)
            if not (case.documents.preflight or {}).get("passed"):  # 6.1.1
                return Step("DocumentService", "preflight", {"today": today}, "submission preflight")
            return Step("ApplicationService", "submit_uniassist", {}, "SUBMISSION gate", gate="SUBMISSION", needs_approver=True)
        if route in ("DIRECT", "HOCHSCHULSTART"):
            if sel.get("vpd_required") and case.documents.vpd.get("status") != "ISSUED":
                return Stop(EXTERNAL, "Waiting for uni-assist to issue the VPD", "The portal submission needs an issued VPD.", need=["vpd.issued"])
            if not (case.documents.preflight or {}).get("passed"):  # 6.1.1
                return Step("DocumentService", "preflight", {"today": today}, "submission preflight")
            return Step("ApplicationService", "submit_portal", {}, "SUBMISSION gate", gate="SUBMISSION", needs_approver=True)
        return Stop(BLOCKED, f"No submission path for route {route}", "STUDIENKOLLEG routes are handled outside the portal flow.", need=["counsellor"])
    if s == "VPD_REQUESTED":
        if route == "UNI_ASSIST" and case.submissions.ua.get("status") not in ("SUBMITTED", "VPD_ISSUED", "FORWARDED"):
            if not _fee_done(case, "UNI_ASSIST_FEE"):
                prep = _prep_open(case, "UNI_ASSIST_FEE")
                if prep is None:
                    return Step("ApplicationService", "prepare_payment", {"purpose": "UNI_ASSIST_FEE"}, "fee from money_facts")
                return Step("ApplicationService", "execute_payment", {"prep_id": prep["prep_id"]}, "PAYMENT gate", gate="PAYMENT", needs_approver=True)
            if not (case.documents.preflight or {}).get("passed"):  # 6.1.1: never mint a submission over an un-run preflight (fee first: preflight checks fee_paid)
                return Step("DocumentService", "preflight", {"today": today}, "submission preflight")
            return Step("ApplicationService", "submit_uniassist", {}, "SUBMISSION gate", gate="SUBMISSION", needs_approver=True)
        return Stop(EXTERNAL, "Waiting for uni-assist", "VPD requested; uni-assist answers in 4–6 weeks.", need=["uniassist.decided"],
                    resume_hint="record the decision with ApplicationService.record_ua_decision")
    # 6.1: a refusal reported by the world is a BLOCK, not a wait — never show "waiting" over a letter that already said no
    if case.admission.status == "REJECT":
        return Stop(BLOCKED, "Admission rejected", case.admission.rejection_class or "", need=["counsellor"])
    if case.submissions.ua.get("status") == "REJECTED_FORMAL":
        return Stop(BLOCKED, "uni-assist rejected the file on formal grounds", "Documents or deadline; a counsellor must look before anything is resubmitted.", need=["counsellor"])
    if s == "APPLICATION_SUBMITTED":
        if route == "UNI_ASSIST":
            return Step("ApplicationService", "review_started", {}, "review clock starts")
        return Stop(EXTERNAL, "Waiting for the university's decision", "Submitted on the portal.", need=["admission.decided"],
                    resume_hint="ApplicationService.record_portal_decision")
    if s in ("PAYMENT_CONFIRMED", "UNDER_REVIEW", "FORWARDED"):
        if route == "UNI_ASSIST" and case.submissions.ua.get("status") == "SUBMITTED":
            return Stop(EXTERNAL, "Waiting for uni-assist", "They check the file and issue the VPD / forward it.", need=["uniassist.decided"],
                        resume_hint="ApplicationService.record_ua_decision")
        return Stop(EXTERNAL, "Waiting for the university's decision", "", need=["admission.decided"], resume_hint="ApplicationService.record_portal_decision")
    if s == "VPD_RECEIVED":
        pf = case.documents.preflight or {}
        if not pf.get("passed") or not pf.get("for_university"):
            return Step("DocumentService", "preflight", {"today": today, "for_university": True}, "university-gate preflight")
        if case.submissions.portal.get("status") in ("SUBMITTED", "CONDITIONAL", "ADMITTED"):
            return Stop(EXTERNAL, "Waiting for the university's decision", "", need=["admission.decided"])
        return Step("ApplicationService", "submit_portal", {}, "SUBMISSION gate", gate="SUBMISSION", needs_approver=True)

    # ---------------- phase 4: post-admission ----------------
    if s == "ADMISSION":
        if case.admission.status == "REJECT":
            return Stop(BLOCKED, "Admission rejected", case.admission.rejection_class or "", need=["counsellor"])
        if not any(d.get("type") == "FINANCE_PROOF" for d in case.deadlines if isinstance(d, dict)):
            anchor = case.admission.decided_at[:10] if case.admission.decided_at else today
            return Step("ApplicationService", "cascade", {"anchor": anchor, "stage": "post_admission"}, "downstream cascade")
        if case.finance.status != "CONFIRMED":
            if inputs.get("amount_provided") is not None:
                return Step("PostAdmissionService", "record_finance", {"amount_provided": float(inputs["amount_provided"]), "ftype": inputs.get("finance_type", "BLOCKED_ACCOUNT")}, "funding proof")
            return Stop(INPUT, "Your funding proof", "Blocked-account amount (or sponsor/scholarship) — the robot compares it with money_facts.",
                        need=["amount_provided"], next_step="PostAdmissionService.record_finance")
    if s == "FINANCING_READY":
        return Step("PostAdmissionService", "route_consular", {}, "which German mission")
    if s == "VISA_READY":
        if not case.visa.appointment_date:
            if inputs.get("appointment_date"):
                return Step("PostAdmissionService", "visa_book", {"appointment_date": inputs["appointment_date"], "today": today}, "VISA gate", gate="VISA", needs_approver=True)
            return Stop(INPUT, "Pick a visa appointment date", f"At {case.visa.mission}.", need=["appointment_date"], next_step="PostAdmissionService.visa_book")
        if not _fee_done(case, "VISA_FEE"):
            prep = _prep_open(case, "VISA_FEE")
            if prep is None:
                return Step("ApplicationService", "prepare_payment", {"purpose": "VISA_FEE"}, "fee from money_facts")
            return Step("ApplicationService", "execute_payment", {"prep_id": prep["prep_id"]}, "PAYMENT gate", gate="PAYMENT", needs_approver=True)
        if not inputs.get("visa_documents"):
            return Stop(UPLOAD, "The visa file itself", "List what you are handing the mission; the dossier is checked against its list.",
                        need=["visa_documents"], next_step="PostAdmissionService.visa_submit")
        return Step("PostAdmissionService", "visa_submit", {"documents_submitted": list(inputs["visa_documents"]), "today": today}, "VISA gate", gate="VISA", needs_approver=True)
    if s == "VISA_SUBMITTED":
        if case.visa.status in ("REJECTED", "REFUSED"):
            return Stop(BLOCKED, "Visa refused", f"{case.visa.refusal_class or 'refusal'} — remonstration or a new file needs a counsellor.", need=["counsellor"])
        return Stop(EXTERNAL, "Waiting for the mission's decision", "", need=["visa.granted"], resume_hint="PostAdmissionService.visa_poll")
    if s == "VISA_GRANTED":
        if not case.housing.options:
            return Step("PostAdmissionService", "housing_search", {"budget": float(inputs.get("budget", 500.0))}, "options by city")
        if inputs.get("housing_choice"):
            hc = inputs["housing_choice"]
            return Step("PostAdmissionService", "housing_secure", {"housing_case_id": hc["id"], "htype": hc.get("type", "DORM"), "provider": hc.get("provider", ""),
                                                                   "contract_start": hc.get("contract_start", "")}, "the student's declared act")
        return Stop(INPUT, "Choose your housing", "Pick one option (and paste the lease for a read).", need=["housing_choice"],
                    next_step="PostAdmissionService.housing_secure", resume_hint="options: " + ", ".join(str(o.get("id")) for o in case.housing.options[:6]))
    if s == "HOUSING_SECURED":
        if inputs.get("travel"):
            t = inputs["travel"]
            return Step("PostAdmissionService", "travel_plan", {"origin": t["origin"], "destination": t["destination"], "arrival_date": t.get("arrival_date")}, "itinerary")
        return Stop(INPUT, "Your travel", "Origin, destination airport and the arrival date you booked.", need=["travel"], next_step="PostAdmissionService.travel_plan")
    if s == "TRAVEL":
        if inputs.get("arrived"):
            return Step("PostAdmissionService", "arrival", {"arrival_date": inputs.get("arrival_date")}, "you landed")
        return Stop(EXTERNAL, "Have a good flight", "Tell me when you have landed.", need=["arrived"], next_step="PostAdmissionService.arrival")

    # ---------------- phase 5: arrival & study ----------------
    if s == "ARRIVED":
        if inputs.get("move_in_date"):
            return Step("EnrolmentService", "anmeldung", {"move_in_date": inputs["move_in_date"]}, "Bürgeramt")
        return Stop(INPUT, "Anmeldung: your move-in date", "The Bürgeramt registration needs the date on the Wohnungsgeberbestätigung.",
                    need=["move_in_date"], next_step="EnrolmentService.anmeldung")
    if s == "ANMELDUNG":
        if not case.insurance.m10_receipt:
            if inputs.get("insurance"):
                ins = inputs["insurance"]
                return Step("PostAdmissionService", "record_insurance", {"provider": ins["provider"], "policy_number": ins["policy_number"]}, "M10")
            return Stop(INPUT, "Your health insurance", "Provider and policy number; travel cover is refused for enrolment.",
                        need=["insurance"], next_step="PostAdmissionService.record_insurance")
    if s == "INSURANCE_ACTIVE" and not case.residence.permit.get("permit_status"):
        return Step("EnrolmentService", "permit_apply", {}, "residence permit before the visa expires (lifecycle: only from ANMELDUNG/INSURANCE_ACTIVE)")
    if s == "INSURANCE_ACTIVE" and case.residence.permit.get("permit_status") == "APPLIED":
        return Stop(EXTERNAL, "Waiting for the Ausländerbehörde", "Permit applied; enrolment follows the permit.", need=["permit.issued"],
                    resume_hint="EnrolmentService.permit_issue")
    if s in ("RESIDENCE_PERMIT", "INSURANCE_ACTIVE", "ANMELDUNG") and case.insurance.m10_receipt:
        if not case.enrolment.matriculation_number:
            if not _fee_done(case, "SEMESTER_FEE"):
                prep = _prep_open(case, "SEMESTER_FEE")
                if prep is None:
                    return Step("ApplicationService", "prepare_payment", {"purpose": "SEMESTER_FEE"}, "fee from money_facts")
                return Step("ApplicationService", "execute_payment", {"prep_id": prep["prep_id"]}, "PAYMENT gate", gate="PAYMENT", needs_approver=True)
            return Step("EnrolmentService", "confirm_enrolment", {}, "ENROLMENT gate", gate="ENROLMENT", needs_approver=True)
    if s == "ENROLMENT":
        return Step("EnrolmentService", "register_courses", {}, "semester 1")
    if s == "COURSE_REGISTRATION":
        return Step("EnrolmentService", "orientation", {}, "orientation plan")
    if s == "ORIENTATION":
        if not case.enrolment.services:
            return Step("EnrolmentService", "link_services", {}, "library, ticket, Mensa")
        return Stop(EXTERNAL, "See you on the first day", "Tell me when it happened.", need=["first_day"], resume_hint="EnrolmentService.first_day")
    if s == "FIRST_DAY":
        return Stop(EXTERNAL, "Waiting for the university to activate you", "", need=["study.activated"], resume_hint="EnrolmentService.activate")
    if s == "ACTIVE_STUDENT":
        return Stop(DONE, "You are an active student", "Nothing left to drive.", need=[])
    return Stop(BLOCKED, f"Autopilot has no rule for state {s}", "A human must look.", need=["counsellor"])


class Autopilot:
    """The runner. `services` = {"EligibilityService": obj, ...}; `approver` = the owner's signature or None."""

    def __init__(self, cases, services: dict[str, Any], approver: Callable | None = None, max_steps: int = 40):
        self.cases, self.services, self.approver, self.max_steps = cases, services, approver, max_steps

    def drive(self, case_id: str, inputs: dict | None = None, today: str | None = None, record: bool = True) -> dict:
        inputs = dict(inputs or {})
        journey: list[dict] = []
        start = self.cases.get(case_id)
        stop: Stop | None = None
        budget = self.max_steps
        while budget > 0:
            case = self.cases.get(case_id)
            nxt = plan(case, inputs, today)
            if isinstance(nxt, Stop):
                stop = nxt
                break
            entry = {"step": nxt.label(), "why": nxt.why, "gate": nxt.gate, "state_before": case.status, "ok": None}
            try:
                # No approver on this drive ⇒ the step runs with a DECLINING approver: a signature the owner already
                # gave for exactly these facts carries it through (two-phase `_gated`); otherwise the approval is
                # minted PENDING and the car stops with the card.
                out = self._do(case_id, nxt, approver=self.approver if self.approver is not None else (lambda ap: None))
            except Exception as e:  # SpineRejected or a service raising: the spine said no; the car stops, nothing is hidden
                entry.update({"ok": False, "error": str(e)[:200]}); journey.append(entry)
                stop = Stop(BLOCKED, f"The spine refused {nxt.label()}", str(e)[:300], need=["counsellor"], next_step=nxt.label())
                break
            entry["ok"] = bool(out.get("ok")); entry["state_after"] = self.cases.get(case_id).status
            if nxt.needs_approver and not out.get("ok") and str(out.get("error", "")).startswith("declined by approver"):
                ap = self._card(case_id, out.get("approval_id"))
                entry.update({"stop": APPROVAL}); journey.append(entry)
                stop = Stop(APPROVAL, f"Sign to continue: {ap['summary'] if ap else nxt.gate}", f"The {nxt.gate} gate needs your signature; nothing moves without it.",
                            need=[ap["approval_id"]] if ap else [], approval=ap, next_step=nxt.label(),
                            resume_hint="POST /case/{id}/approve {approval_id} then POST /case/{id}/autopilot")
                break
            journey.append(entry)
            budget -= 1
            self._consume(inputs, nxt)
            if len(journey) >= 2 and journey[-2].get("step") == entry["step"] and journey[-2].get("state_after") == entry["state_after"] \
                    and journey[-2].get("ok") and entry["ok"] and not nxt.gate:
                stop = Stop(BLOCKED, f"{nxt.label()} ran twice without moving the case", "The planner would loop — a human must look.", need=["counsellor"], next_step=nxt.label())
                break
            if not out.get("ok"):
                stop = self._explain_failure(case_id, nxt, out)
                break
        if stop is None:
            stop = Stop(BLOCKED, "Step budget exhausted", f"{self.max_steps} steps without reaching a stop — a human must look.", need=["counsellor"])
        end = self.cases.get(case_id)
        result = {"ok": stop.kind != BLOCKED, "case_id": case_id, "from": start.status, "to": end.status, "steps": len([j for j in journey if j.get("ok")]),
                  "journey": journey, "stop": stop.to_dict(), "version": end.version, "autopilot_version": AUTOPILOT_VERSION}
        if record and (journey or stop.kind != DONE):
            self._record(case_id, result)
            result["version"] = self.cases.get(case_id).version
        return result

    # -- internals --------------------------------------------------------------------------------------
    def _svc(self, name: str):
        svc = self.services.get(name)
        if svc is None:
            raise RuntimeError(f"autopilot has no {name}")
        return svc

    def _do(self, case_id: str, step: Step, approver: Callable | None = None) -> dict:
        fn = getattr(self._svc(step.service), step.method)
        if step.needs_approver:
            return fn(case_id, **{**step.args, "approver": approver})
        return fn(case_id, **step.args)

    def _card(self, case_id: str, approval_id: str | None) -> dict | None:
        """The PENDING approval the declining approver left behind — what the owner signs via POST /approve."""
        ap = next((a for a in self.cases.get(case_id).approvals if a.approval_id == approval_id), None) if approval_id else None
        return _approval_card(ap) if ap is not None and ap.status == ApprovalStatus.PENDING else None

    @staticmethod
    def _consume(inputs: dict, step: Step) -> None:
        """A handed-over fact is used once: the service wrote it, the planner must not replay it."""
        used = {("EligibilityService", "assess"): ["certificate"], ("EligibilityService", "discover"): ["field_of_interest", "degree_level"],
                ("EligibilityService", "select"): ["programme_id"], ("EligibilityService", "record_language_profile"): ["language_profile"],
                ("DocumentService", "ingest"): ["files"], ("DocumentService", "translate"): ["translations"],
                ("PostAdmissionService", "record_finance"): ["amount_provided", "finance_type"], ("PostAdmissionService", "visa_book"): ["appointment_date"],
                ("PostAdmissionService", "visa_submit"): ["visa_documents"], ("PostAdmissionService", "housing_secure"): ["housing_choice"],
                ("PostAdmissionService", "travel_plan"): ["travel"], ("PostAdmissionService", "arrival"): ["arrived", "arrival_date"],
                ("EnrolmentService", "anmeldung"): ["move_in_date"], ("PostAdmissionService", "record_insurance"): ["insurance"],
                ("PlatformService", "grant_consent"): ["consents"]}
        for k in used.get((step.service, step.method), []):
            inputs.pop(k, None)

    @staticmethod
    def _explain_failure(case_id: str, step: Step, out: dict) -> Stop:
        err = str(out.get("error", ""))
        data = out.get("data") or {}
        if err.startswith("declined by approver") or "approval failed" in err:
            return Stop(APPROVAL, f"{step.gate} gate not signed", err, need=[out.get("approval_id", "")], next_step=step.label(),
                        resume_hint="POST /case/{id}/approve then POST /case/{id}/autopilot")
        if out.get("status") == "NEEDS_INPUT" or data.get("missing"):
            need = [str(m) for m in (data.get("missing") or [])] or [k for k in _NEVER_GUESS if k in err]
            return Stop(INPUT, f"{step.label()} needs facts only you have", err, need=need, next_step=step.label())
        if "preflight" in err:
            return Stop(BLOCKED, "Preflight failed", err, need=[str(f) for f in ((out.get("preflight") or {}).get("failures") or [])][:6], next_step=step.label())
        if "finance" in step.method or "INSUFFICIENT" in err:
            return Stop(INPUT, "Funding proof insufficient", err, need=["amount_provided"], next_step=step.label())
        return Stop(BLOCKED, f"{step.label()} did not pass", err, need=["counsellor"], next_step=step.label())

    def _record(self, case_id: str, result: dict) -> None:
        """ONE ledger row per drive: what the car did, where it stopped, under which policy versions. No model, no text."""
        from .case import CaseMutation, MutationKind
        case = self.cases.get(case_id)
        stop = result["stop"]
        basis = {"autopilot_version": AUTOPILOT_VERSION, "from": result["from"], "to": result["to"], "steps": result["steps"],
                 "journey": [{k: j.get(k) for k in ("step", "gate", "ok", "state_after", "stop", "error")} for j in result["journey"]],
                 "stop": {"kind": stop["kind"], "title": stop["title"], "need": stop["need"][:8], "approval_id": (stop.get("approval") or {}).get("approval_id", "")},
                 "policy_versions": policy_versions(), "driven_at": iso_now()}
        self.cases.apply(CaseMutation(case_id=case_id, actor="svc:autopilot", kind=MutationKind.PATCH, event="autopilot.drove",
                                      patch={}, transient={"autopilot": {"stop": stop["kind"], "steps": result["steps"]}},
                                      expected_version=case.version, basis=basis))
