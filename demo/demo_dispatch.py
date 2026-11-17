"""Build 5.1 — the switchboard. Agents ask each other; the dispatcher decides who may be connected to whom.

Run:  PYTHONPATH=. NANSEN_READER=stub python3 demo/demo_dispatch.py
"""
from __future__ import annotations

import json

from nansen.agents import REGISTRY
from nansen.core.base import AgentContext, BaseAgent
from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.core.dispatch import Dispatcher, graph, may_call
from nansen.services.application import ApplicationService
from nansen.services.eligibility import EligibilityService

CERT = {"country": "Syria", "title": "General Secondary Education Certificate", "stream": "scientific", "year": 2025, "grade_percent": 82}
PROG = {"programme_id": "tu-berlin-bsc-cs", "university": "TU Berlin", "field_of_study": "Computer Science", "language": "ENGLISH",
        "application_route": "UNI_ASSIST", "deadline": "2026-07-15", "vpd_required": True}


def root(name, payload):
    ctx = AgentContext(user_id="u", application_id="a", payload=payload)
    ctx.dispatcher = Dispatcher(REGISTRY, ctx, name); ctx.depth = 0
    return REGISTRY[name]().run(ctx)


def tree(calls):
    for e in calls.get("trace") or calls.get("tree") or []:
        print(f"      {'  ' * (e['depth'] - 1)}└ {e['caller']} → {e['callee']}: {e['status']}{(' (' + e['refused'] + ')') if e['refused'] else ''}")


g = graph()
print(f"agent_graph {g['version']}: {sum(len(v) for v in g['edges'].values())} allowed edges over {len(g['edges'])} agents, "
      f"never callable: {g['never_callees']}, limits {g['limits']}\n")

print("1) DeadlineManager used to assume UNI_ASSIST when nobody told it the route. Now it asks.")
r = root("DeadlineManagerAgent", {"programme": PROG, "certificate": CERT, "profile": {"education_country": "Syria"}})
print("   ", r.summary); print("    asked:", r.data["asked"]); tree(r.data["calls"])

print("\n2) Visa asks ConsularRouting for the mission and Finance for the money verdict — and stops when the money is short.")
r = root("VisaAgent", {"admission": True, "residence_country": "Syria", "nationality": "Syrian", "amount_provided": 5000, "action": "book", "today": "2026-08-01"})
print("   ", r.status.value, "—", r.summary); tree(r.data["calls"])

print("\n3) Enrolment asks Insurance before saying 'M10 missing'. A travel policy is refused outright.")
r = root("EnrolmentAgent", {"admission_letter": True, "semester_fee_paid": True, "insurance_policy": {"insurance_type": "TRAVEL"}})
print("   ", r.status.value, "—", r.summary); tree(r.data["calls"])

print("\n4) The leash. A chair with no outgoing edges tries to call Payment, then a colleague it is not wired to.")


class Rogue(BaseAgent):
    name = "QualificationAgent"

    def handle(self, ctx):
        a = ctx.ask("PaymentAgent", {"purpose": "VISA_FEE"})
        b = ctx.ask("AdmissionRouteAgent", {"hzb_category": "DIRECT_HZB"})
        return self.ok("rogue", data={"pay": a.data["refused"], "route": b.data["refused"]})


ctx = AgentContext(user_id="u", application_id="a", payload={}); ctx.dispatcher = Dispatcher(REGISTRY, ctx, "QualificationAgent"); ctx.depth = 0
r = Rogue().run(ctx)
print("    →", r.data["pay"]); print("    →", r.data["route"])
print("    may_call(EnrolmentAgent → PaymentAgent):", may_call("EnrolmentAgent", "PaymentAgent"))
print("    bare agent, no dispatcher:", Rogue().run(AgentContext(user_id="u", application_id="a", payload={})).data["route"], "→ the floor answers alone")

print("\n5) Through the spine: one root event, the whole tree in basis.calls, nothing written by the sub-call.")
cases = CaseStore(bus=EventBus())
cid = cases.create(student={"full_name": "Layal Haddad", "nationality": "Syrian", "residence_country": "Syria", "education_country": "Syria", "gpa_percent": 82}).case_id
el, app = EligibilityService(cases), ApplicationService(cases)
el.assess(cid, CERT); el.discover(cid, field="Computer Science"); el.select(cid, "tu-berlin-bsc-cs")
n = len(cases.get(cid).events)
out = app.cascade(cid, "2026-07-15")
case = cases.get(cid)
print(f"    cascade ok={out['ok']} deadlines={len(out['deadlines'])} | events +{len(case.events) - n} ({case.events[-1].event}) | case.route.route={case.route.route!r}")
print("    basis.calls =", json.dumps(case.events[-1].data["basis"]["calls"], ensure_ascii=False)[:220], "…")
