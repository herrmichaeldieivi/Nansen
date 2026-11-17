"""Build 6.1 — WorldService: "the world answered" — the student records what a third party decided.

The EXTERNAL stop cards (uni-assist, university, mission, Ausländerbehörde, first day, activation) wait on facts
Nansen cannot observe itself in the beta (portals stay human-driven). The student reports them here. Each report
runs the SAME service method a portal webhook would, and then adds one ledger-only `world.reported` row naming the
reporter — so a reported decision is never mistaken for an observed one.
"""
from __future__ import annotations

from typing import Any

from ..core.case_store import CaseStore
from . import ServiceBase
from .application import ApplicationService
from .documents import DocumentService
from .enrolment import EnrolmentService
from .postadmission import PostAdmissionService

EVENTS = {
    "uniassist.decided": ("uni-assist decided", ["decision"]),            # FORWARDED | VPD_ISSUED | REJECTED_FORMAL
    "admission.decided": ("the university decided", ["decision"]),        # ADMITTED | CONDITIONAL | REJECTED (+ conditions, reason)
    "vpd.issued": ("uni-assist issued the VPD", []),
    "visa.decided": ("the mission decided", ["decision"]),                # GRANTED | REFUSED (+ refusal_reason, expiry)
    "permit.issued": ("the Ausländerbehörde issued the permit", []),
    "firstday.reached": ("first day of lectures", []),
    "study.activated": ("the university activated the student account", []),
}


class WorldService(ServiceBase):
    name = "world"

    def __init__(self, cases: CaseStore, bus: Any = None):
        super().__init__(cases, bus)
        self.app, self.doc = ApplicationService(cases, bus), DocumentService(cases, bus)
        self.post, self.enr = PostAdmissionService(cases, bus), EnrolmentService(cases, bus)

    def record(self, case_id: str, event: str, payload: dict | None = None, reported_by: str = "") -> dict:
        payload = dict(payload or {})
        if event not in EVENTS:
            return {"ok": False, "error": f"unknown world event '{event}'", "known": sorted(EVENTS)}
        label, required = EVENTS[event]
        missing = [k for k in required if not payload.get(k)]
        if missing:
            return {"ok": False, "error": f"{event} needs {missing}", "needs": missing}
        d = str(payload.get("decision", "")).upper()
        if event == "uniassist.decided":
            out = self.app.record_ua_decision(case_id, d)
        elif event == "admission.decided":
            out = self.app.record_portal_decision(case_id, d, conditions=list(payload.get("conditions") or []), reason=str(payload.get("reason", "")))
        elif event == "vpd.issued":
            out = self.doc.vpd_issued(case_id)
        elif event == "visa.decided":
            out = self.post.visa_poll(case_id, d, refusal_reason=str(payload.get("refusal_reason", "")), expiry=payload.get("expiry"))
        elif event == "permit.issued":
            out = self.enr.permit_issue(case_id)
        elif event == "firstday.reached":
            out = self.enr.first_day(case_id)
        else:
            out = self.enr.activate(case_id)
        out = dict(out)
        # provenance: who told us. A reported decision is a claim by the reporter, not an observation by Nansen.
        try:
            self._apply(case_id, "world.reported", {}, transient={"world": event},
                        basis={"event": event, "label": label, "decision": d, "reported_by": reported_by, "ok": bool(out.get("ok"))})
        except Exception:  # never let the provenance row mask the real outcome
            pass
        case = out.pop("case", None)
        return {**out, "event": event, "status": (case.status if case is not None else self.cases.get(case_id).status)}


__all__ = ["WorldService", "EVENTS"]
