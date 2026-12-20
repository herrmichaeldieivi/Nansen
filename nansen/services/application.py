"""Application & Tracking service: cascade, payments, submissions, decisions."""
from __future__ import annotations

from datetime import datetime, timezone

from ..agents.application import PaymentAgent
from ..core.case import MutationKind
from ..core.failures import classify_rejection
from ..core.types import Money
from . import ServiceBase


class ApplicationService(ServiceBase):
    name = "application"

    def cascade(self, case_id: str, anchor: str, stage: str = "application") -> dict:
        """5.1: if the case already has a route, the cascade uses it. If not, the agent is handed the programme +
        certificate and ASKS QualificationAgent / AdmissionRouteAgent through the dispatcher instead of the old
        silent 'UNI_ASSIST' default. Nothing is written for those sub-answers; the tree lands in basis.calls."""
        case = self.cases.get(case_id)
        payload = {"final_deadline": anchor, "stage": stage}
        if case.route.route:
            payload.update({"route": case.route.route, "aps_required": case.qualification.aps_required})
        else:
            payload.update({"programme": case.programmes.selected or {}, "certificate": case.qualification.certificate or {},
                            "profile": {"education_country": case.student.education_country},
                            **({"hzb_category": case.qualification.hzb_category, "aps_required": case.qualification.aps_required} if case.qualification.hzb_category else {})})
            if not case.programmes.selected:
                payload["route"] = "UNI_ASSIST"      # nothing to ask about: keep the documented default, visibly
        res = self._run("DeadlineManagerAgent", case_id, payload)
        if not res.success:
            return self._err(case_id, res)
        out = self._apply(case_id, "deadlines.cascaded",
                           {"deadlines": [*case.deadlines, *res.data["deadlines"]]},
                           transient=res.data)
        return {"ok": True, "case": out.case, "deadlines": res.data["deadlines"]}

    def prepare_payment(self, case_id: str, purpose: str, amount: float | None = None) -> dict:
        import uuid as _uuid
        case = self.cases.get(case_id)
        purpose = purpose.upper()
        from datetime import datetime as _dt, timezone as _tz
        major = float(amount if amount is not None else PaymentAgent.fee_default(purpose))
        prep = {"prep_id": _uuid.uuid4().hex[:8],
                "purpose": purpose,
                "amount": Money.from_major(major).model_dump(),
                "status": "PREPARED", "prepared_at": _dt.now(_tz.utc).isoformat()}
        out = self._apply(case_id, "payment.prepared",
                           {"payments.prepared": [*case.payments.prepared, prep]})
        return {"ok": True, "case": out.case, "prep": prep}

    def execute_payment(self, case_id: str, prep_id: str, approver,
                        simulate: str = "success") -> dict:
        case = self.cases.get(case_id)
        prep = next((p for p in case.payments.prepared if p.prep_id == prep_id), None)
        if prep is None:
            return {"ok": False, "error": f"unknown preparation '{prep_id}'"}
        if prep.status == "EXECUTED":
            return {"ok": False, "error": "preparation already executed"}
        bound = {"payments.prepared": [p.model_dump() for p in case.payments.prepared]}

        def _exec(approval_id: str) -> dict:
            res = self._run("PaymentAgent", case_id,
                             {"purpose": prep.purpose, "amount": float(prep.amount.amount),
                              "simulate": simulate})
            if not res.success:
                return {"ok": False, "error": res.summary, "data": res.data,
                        "approval_id": approval_id, "case": self.cases.get(case_id),
                        "note": "gateway failed; approval stands, retry allowed"}
            cur = self.cases.get(case_id)
            prepared = [{**p.model_dump(), "status": "EXECUTED"}
                        if p.prep_id == prep_id else p.model_dump()
                        for p in cur.payments.prepared]
            receipt = {k: v for k, v in res.data.items() if k != "narration"}
            receipt["prepared_id"] = prep_id
            patch = {"payments.prepared": prepared,
                     "payments.executed": [*[e.model_dump() for e in cur.payments.executed],
                                           receipt]}
            if res.data.get("narration"):
                patch["payments.voice"] = {**res.data["narration"], "transaction_id": receipt.get("transaction_id")}
            if prep.purpose == "SEMESTER_FEE":
                patch["enrolment.semester_fee_tx"] = res.data["transaction_id"]
            out = self._apply(case_id, "payment.confirmed", patch, transient=res.data,
                               kind=MutationKind.EXECUTE, op="payment.execute",
                               approval_id=approval_id, basis={"prep_id": prep_id})
            if prep.purpose == "SEMESTER_FEE":
                self._apply(case_id, "payment.semester_fee", {})
            return {"ok": True, "case": self.cases.get(case_id), "receipt": res.data,
                    "approval_id": approval_id}

        return self._gated(case_id, "PAYMENT", "payment.execute",
                            f"Pay {prep.purpose} {prep.amount.format()}",
                            bound, approver, _exec)

    def submit_uniassist(self, case_id: str, approver) -> dict:
        case = self.cases.get(case_id)
        fees = [e for e in case.payments.executed
                if e.purpose in ("UNI_ASSIST_FEE", "VPD_FEE")
                and e.status == "CONFIRMED"]
        if not fees:
            return {"ok": False, "error": "uni-assist fee must be executed first"}
        bound = {"route.route": case.route.route,
                 "programmes.selected.programme_id": case.programmes.selected.get("programme_id"),
                 "documents.qc.status": case.documents.qc.status,
                 "documents.preflight.passed": case.documents.preflight.passed}

        def _exec(approval_id: str) -> dict:
            res = self._run("UniAssistAgent", case_id,
                             {"programme": case.programmes.selected, "fee_paid": True})
            if not res.success:
                return self._err(case_id, res)
            out = self._apply(
                case_id, "uniassist.submitted",
                {"submissions.ua": {"uni_assist_id": res.data["uni_assist_id"],
                                    "status": "SUBMITTED",
                                    "submitted_at": res.data["submitted_at"],
                                    "approval_id": approval_id}}, transient=res.data,
                kind=MutationKind.EXECUTE, op="submission.execute",
                approval_id=approval_id)
            return {"ok": True, "case": out.case, "ua": res.data}

        return self._gated(case_id, "SUBMISSION", "submission.execute",
                            f"Submit via uni-assist to {case.programmes.selected.get('university')}",
                            bound, approver, _exec)

    def submit_portal(self, case_id: str, approver) -> dict:
        case = self.cases.get(case_id)
        need_vpd = bool(case.programmes.selected.get("vpd_required"))
        if need_vpd and case.documents.vpd.status != "ISSUED":
            return {"ok": False, "error": "programme requires an issued VPD first"}
        bound = {"route.route": case.route.route,
                 "programmes.selected.programme_id": case.programmes.selected.get("programme_id"),
                 "documents.qc.status": case.documents.qc.status,
                 "documents.preflight.passed": case.documents.preflight.passed,
                 "documents.vpd.status": case.documents.vpd.status}

        def _exec(approval_id: str) -> dict:
            res = self._run("UniversityPortalAgent", case_id,
                             {"programme": case.programmes.selected,
                              "vpd_id": case.documents.vpd.vpd_id,
                              "programme_needs_vpd": need_vpd,
                              "simulate_portal_decision": "SUBMITTED"})
            if not res.success:
                return self._err(case_id, res)
            out = self._apply(
                case_id, "portal.submitted",
                {"submissions.portal": {"submission_id": res.data["submission_id"],
                                        "status": "SUBMITTED",
                                        "vpd_used": case.documents.vpd.vpd_id
                                        if need_vpd else "",
                                        "approval_id": approval_id}}, transient=res.data,
                kind=MutationKind.EXECUTE, op="submission.execute",
                approval_id=approval_id)
            return {"ok": True, "case": out.case, "portal": res.data}

        return self._gated(case_id, "SUBMISSION", "submission.execute",
                            f"Submit to {case.programmes.selected.get('university')} portal",
                            bound, approver, _exec)

    def record_ua_decision(self, case_id: str, decision: str) -> dict:
        case = self.cases.get(case_id)
        res = self._run("UniAssistAgent", case_id,
                         {"programme": case.programmes.selected, "fee_paid": True,
                          "uni_assist_id": case.submissions.ua.uni_assist_id,
                          "ua_submitted_at": case.submissions.ua.submitted_at or "2026-01-01",
                          "simulate_ua_decision": decision})
        if not res.success:  # formal rejection: record, don't advance
            out = self._apply(
                case_id, "uniassist.rejected",
                {"submissions.ua": {**case.submissions.ua.model_dump(mode="json"),
                                     "status": "REJECTED_FORMAL"},
                 "tickets": [*case.tickets, {"issue": "uni-assist formal rejection",
                                             "severity": "P1"}]}, transient=res.data)
            return {"ok": False, "case": out.case, "error": res.summary}
        patch = {"submissions.ua": {**case.submissions.ua.model_dump(mode="json"),
                                     "status": res.data["ua_status"]}}
        if res.data["ua_status"] == "VPD_ISSUED":
            from datetime import date as _d, timedelta as _td
            patch["documents.vpd"] = {**case.documents.vpd.model_dump(mode="json"),
                                      "status": "ISSUED",
                                      "expiry": (_d.today() + _td(days=365)).isoformat()}
        out = self._apply(case_id, "uniassist.decided", patch, transient=res.data)
        return {"ok": True, "case": out.case, "ua_status": res.data["ua_status"]}

    def record_portal_decision(self, case_id: str, decision: str,
                               conditions: list | None = None, reason: str = "") -> dict:
        case = self.cases.get(case_id)
        res = self._run("UniversityPortalAgent", case_id,
                         {"programme": case.programmes.selected,
                          "submission_id": case.submissions.portal.submission_id,
                          "simulate_portal_decision": decision,
                          "conditions": conditions or [], "reject_reason": reason})
        mapping = {"ADMITTED": "ACCEPT", "CONDITIONAL": "CONDITIONAL", "REJECTED": "REJECT"}
        if not res.success:
            cls = classify_rejection(reason or decision)
            out = self._apply(
                case_id, "admission.rejected",
                {"admission": {"status": "REJECT", "conditions": [], "letter": False,
                               "decided_at": datetime.now(timezone.utc).isoformat(),
                               "rejection_class": cls["class"]},
                 "tickets": [*case.tickets, {"issue": f"admission rejected ({cls['class']})",
                                             "severity": "P1", "recovery": cls["recovery"]}]},
                transient=res.data)
            return {"ok": False, "case": out.case, "error": res.summary,
                    "rejection_class": cls["class"]}
        status = mapping.get(res.data["portal_status"], "PENDING")
        out = self._apply(
            case_id, "admission.decided",
            {"submissions.portal": {**case.submissions.portal.model_dump(mode="json"),
                                     "status": res.data["portal_status"]},
             "admission": {"status": status, "conditions": res.data.get("conditions", []),
                           "letter": True,
                           "decided_at": datetime.now(timezone.utc).isoformat(),
                           "rejection_class": ""}}, transient=res.data)
        return {"ok": True, "case": out.case, "admission": status}

    def review_started(self, case_id: str) -> dict:
        out = self._apply(case_id, "review.started", {})
        return {"ok": True, "case": out.case}

    def tracking(self, case_id: str, question: str = "", today: str | None = None, record: bool = True) -> dict:
        """Where is my application? — answered from the spine, read-only.

        The lifecycle table answers (state, next transition, who acts, what is missing); the
        harnessed TrackingAgent puts it into words and cites the ids it was shown. Nothing moves:
        the only write is a `case.explained` ledger entry carrying the provenance (`record=False`
        skips even that, e.g. for a dashboard poll)."""
        from ..core.case_store import case_facts
        case = self.cases.get(case_id)
        st = case.status
        order = ["PROSPECT", "PROFILE_CREATED", "QUALIFICATION_ASSESSED"]
        flags = {"qualified": st not in ("PROSPECT",),
                 "route_decided": bool(case.route.confirmed),
                 "submitted": bool(case.submissions.ua.status or
                                   case.submissions.portal.status),
                 "under_review": st in ("UNDER_REVIEW", "FORWARDED"),
                 "admitted": case.admission.status in ("ACCEPT", "CONDITIONAL"),
                 "financing_done": case.finance.status == "CONFIRMED",
                 "visa_pending": case.visa.status in ("APPOINTMENT_SCHEDULED", "SUBMITTED"),
                 "visa_granted": case.visa.status == "GRANTED",
                 "arrived": st in ("ARRIVED", "ANMELDUNG", "INSURANCE_ACTIVE",
                                   "RESIDENCE_PERMIT", "ENROLMENT", "COURSE_REGISTRATION",
                                   "ORIENTATION", "FIRST_DAY", "ACTIVE_STUDENT"),
                 "registered": st in ("ANMELDUNG", "INSURANCE_ACTIVE", "RESIDENCE_PERMIT",
                                      "ENROLMENT", "COURSE_REGISTRATION", "ORIENTATION",
                                      "FIRST_DAY", "ACTIVE_STUDENT"),
                 "enrolled": bool(case.enrolment.matriculation_number),
                 "active_student": st == "ACTIVE_STUDENT"}
        last = case.events[-1] if case.events else None
        res = self._run("TrackingAgent", case_id,
                         {**flags, "lifecycle_status": st, "facts": case_facts(case),
                          "deadlines": [d for d in case.deadlines if isinstance(d, dict)],
                          "last_event": ({"event": last.event, "ts": last.ts} if last else {}),
                          "rejected": case.admission.status == "REJECT" or bool(case.visa.refusal_class),
                          "question": question, "today": today,
                          "known_dates": [case.visa.appointment_date, case.admission.decided_at]})
        if not res.success:
            return self._err(case_id, res)
        rd = res.data.get("reading") or {}
        if record:
            self._apply(case_id, "case.explained", {}, transient={},
                        basis={"engine": "lifecycle-table", "state": st,
                               "lifecycle_version": res.data.get("lifecycle_version", ""),
                               "question": bool(question), "reader": rd.get("reader", "none"),
                               "confidence": rd.get("confidence", 0.0), "needs_human": rd.get("needs_human", False),
                               "explanation_status": res.data.get("explanation_status", "none"),
                               "cited": res.data.get("explanation_cites", []),
                               "floor": [f.get("code") for f in rd.get("findings", [])],
                               "prompt_version": (rd.get("provenance") or {}).get("prompt_version", "")})
        return {"ok": True, "view": res.data, "status": st, "case": self.cases.get(case_id),
                "explanation": res.data.get("explanation", ""),
                "explanation_status": res.data.get("explanation_status", "none")}
