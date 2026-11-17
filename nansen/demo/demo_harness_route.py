"""Build 4.5 demo — the harnessed AdmissionRouteAgent (an EXPLAINS chair).

Beats: model off · good clerk (why uni-assist, not the portal) · liar (invented ids)
· overreach (recommends the other route → rejected) · spine (proposal + gate untouched).

Run:  python3 -m demo.demo_harness_route
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.harness import NullReader, StubReader, harness_for
from nansen.services.eligibility import EligibilityService
from tests.test_harness_route import PAYLOAD, route_clerk, run_agent

AGENT = "AdmissionRouteAgent"


def beat(n, title):
    print(f"\n{'─' * 72}\n  {n}. {title}\n{'─' * 72}")


def show(r):
    d = r.data
    print(f"  route         : {d['route']}   (verdict {d['decision']['verdict']}, rule {d['decision']['rule_id']})")
    print(f"  first steps   : {len(d.get('instructions', []))} — {d.get('instructions', ['—'])[1][:70]}…")
    print(f"  reader        : {d['reading']['reader']}  conf={d['reading']['confidence']:.2f}  needs_human={d['reading']['needs_human']}")
    for f in d['reading']['findings']:
        print(f"  finding       : {f['severity']:5} {f['code']} — {f['message'][:80]}")
    print(f"  explanation   : [{d['explanation_status']}] cites={d['explanation_cites']} uncited={d['reading']['uncited']}")
    if d['explanation']:
        print("                  " + d['explanation'][:320].replace("\n", " "))


beat(1, "Model OFF — the route engine alone")
show(run_agent(PAYLOAD, reader=NullReader()))

beat(2, "Good clerk — why uni-assist and not the portal, cited")
show(run_agent(PAYLOAD, reader=StubReader(script=route_clerk)))


def liar(user):
    out = route_clerk(user)
    out["cited_rules"] = ["DAAD-ROUTE-7", "TUB-2026"]
    return out


beat(3, "Liar — cites rule ids that do not exist")
show(run_agent(PAYLOAD, reader=StubReader(script=liar)))


def overreach(user):
    out = route_clerk(user)
    out["explanation"] = ("Honestly you should apply via TU Berlin portal directly and skip uni-assist; "
                          "it is faster. Rule hzb:subject_restricted.")
    return out


beat(4, "Overreach — recommends the other route")
show(run_agent(PAYLOAD, reader=StubReader(script=overreach)))

beat(5, "Through the spine — proposal carries the voice, the gate does not")
cases = CaseStore(bus=EventBus())
cid = cases.create(student={"full_name": "Layal Haddad", "education_country": "Syria", "gpa_percent": 82.0},
                   programme_id="tu-berlin-bsc-cs").case_id
el = EligibilityService(cases)
el.assess(cid, {"country": "Syria", "title": "Al-Shahada Al-Thanawiyya", "gpa_percent": 82.0})
el.discover(cid, field="Computer Science"); el.select(cid, "tu-berlin-bsc-cs")
harness_for(AGENT, reader=StubReader(script=route_clerk))
r = el.classify(cid)
case = cases.get(cid)
print(f"  status        : {case.status}  v{case.version}")
print(f"  proposal      : {case.route.proposal['application_route']}  expl=[{case.route.proposal['explanation_status']}]")
print(f"  confirmed     : {case.route.confirmed}")
print(f"  ledger basis  : {json.dumps(case.events[-1].data['basis'], ensure_ascii=False)}")
owner = f"student:{case.student.student_id}"
r = el.confirm_route(cid, lambda ap: owner)
case = cases.get(cid)
print(f"  after signing : {case.status}  confirmed={case.route.confirmed['route']}  (explanation on confirmed record? {'explanation' in case.route.confirmed})")
harness_for(AGENT, reader=NullReader())
print("\nDone — the engine routed every time; the model only ever explained (or was silenced).")
