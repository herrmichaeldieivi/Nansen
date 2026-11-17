"""Build 6.0 — AutopilotService: the one-button front for the whole spine.

`drive(case_id, inputs, approver)` → the case moves until a human or the outside world is needed, then returns the
stop card. `preview(case_id, inputs)` → the same plan without moving anything (what WOULD run next).
The service owns nothing: it wires the six existing services into `nansen.core.autopilot.Autopilot`.
"""
from __future__ import annotations

from typing import Any, Callable

from ..core.autopilot import AUTOPILOT_VERSION, Autopilot, Step, Stop, plan
from ..core.case_store import CaseStore
from . import ServiceBase
from .application import ApplicationService
from .documents import DocumentService
from .eligibility import EligibilityService
from .enrolment import EnrolmentService
from .platform import PlatformService
from .postadmission import PostAdmissionService


class AutopilotService(ServiceBase):
    name = "autopilot"

    def __init__(self, cases: CaseStore, bus: Any = None, max_steps: int = 40):
        super().__init__(cases, bus)
        self.services = {"EligibilityService": EligibilityService(cases, bus), "DocumentService": DocumentService(cases, bus),
                         "ApplicationService": ApplicationService(cases, bus), "PostAdmissionService": PostAdmissionService(cases, bus),
                         "EnrolmentService": EnrolmentService(cases, bus), "PlatformService": PlatformService(cases, bus)}
        self.max_steps = max_steps

    def drive(self, case_id: str, inputs: dict | None = None, approver: Callable | None = None, today: str | None = None,
              record: bool = True) -> dict:
        """Drive to the next stop. `approver=None` ⇒ every gate becomes a stop card (the API path: the owner signs
        with POST /approve, then drives again); a signing approver (owner, in-process) drives through the gates."""
        return Autopilot(self.cases, self.services, approver=approver, max_steps=self.max_steps).drive(case_id, inputs, today, record=record)

    def preview(self, case_id: str, inputs: dict | None = None, today: str | None = None) -> dict:
        """What would the car do next? Pure: nothing is written, no approval is minted."""
        case = self.cases.get(case_id)
        nxt = plan(case, inputs, today)
        if isinstance(nxt, Stop):
            return {"case_id": case_id, "next": None, "stop": nxt.to_dict(), "autopilot_version": AUTOPILOT_VERSION}
        if nxt.needs_approver:
            # 6.1: a gate whose card is already on the table (PENDING approval for this gate) previews as that card,
            # so a UI can show "sign this" without driving. Still a pure read.
            from nansen.core.autopilot import APPROVAL, _approval_card
            from nansen.core.case import ApprovalStatus
            pend = next((a for a in reversed(case.approvals) if a.status == ApprovalStatus.PENDING and a.scope == nxt.gate), None)
            if pend is not None:
                card = _approval_card(pend)
                stop = Stop(APPROVAL, f"Sign to continue: {pend.summary}", f"The {nxt.gate} gate needs your signature; nothing moves without it.",
                            need=[pend.approval_id], approval=card, next_step=nxt.label(), resume_hint="POST /case/{id}/approve then drive again")
                return {"case_id": case_id, "next": None, "stop": stop.to_dict(), "autopilot_version": AUTOPILOT_VERSION}
        return {"case_id": case_id, "next": {"step": nxt.label(), "why": nxt.why, "gate": nxt.gate, "needs_approver": nxt.needs_approver,
                                             "args": {k: v for k, v in nxt.args.items() if k not in ("files", "certificate", "translations")}},
                "stop": None, "autopilot_version": AUTOPILOT_VERSION}


__all__ = ["AutopilotService", "Autopilot", "Step", "Stop", "plan", "AUTOPILOT_VERSION"]
