"""Build 4.8 demo — TrackingAgent + CaseManagerAgent on one leash (`case.explain`).

Beats: "where is my application?" narrated from the table · a voice that promises a date or
claims a granted visa is emptied · a what-if dry run (held / would move) · overdue deadlines
from the floor · through the spine: the only write is one ledger line.

Run:  python3 -m demo.demo_harness_case
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.harness import NullReader, StubReader, harness_for
from nansen.services.platform import PlatformService
from tests.test_harness_case import CM, STATUS_PAYLOAD, TRACK, run_agent, status_clerk, transition_clerk
from tests.test_harness_visa import _case_at_financing


def beat(n, title):
    print(f"\n{'─' * 72}\n  {n}. {title}\n{'─' * 72}")


beat(1, "Status — the lifecycle table answers, the clerk narrates and cites the state + transition ids")
r = run_agent(TRACK, {**STATUS_PAYLOAD, "question": "when do I get my visa?"}, reader=StubReader(script=status_clerk))
d = r.data
print(f"  state (floor)  : {d['lifecycle']['state']}  next={d['lifecycle']['main_next']['id']}  who={d['lifecycle']['main_next']['actor']}")
print(f"  floor findings : {[(f['code'], f['document_ref']) for f in d['reading']['findings']]}")
print(f"  explanation    : [{d['explanation_status']}] cites={d['explanation_cites']}")
print("                   " + d["explanation"])

beat(2, "Status — promises, claims and guesses are emptied; the table answer stands")
for text in ["Your visa has been granted, congratulations.",
             "The embassy will decide by 2026-10-30.",
             "Routing normally takes 2-3 weeks.",
             "You are basically at VISA_GRANTED already."]:
    r = run_agent(TRACK, STATUS_PAYLOAD, reader=StubReader(script=lambda u, t=text: {**status_clerk(u), "explanation": t}))
    print(f"  {text[:46]:46} → [{r.data['explanation_status']}] state still {r.data['lifecycle']['state']}")

beat(3, "Transition — the state machine decides (moved / held / paused); the clerk explains, never moves")
r = run_agent(CM, {"event": "route.decided", "case": {"state": "QUALIFICATION_ASSESSED"}, "route": "UNI_ASSIST", "explain": True}, reader=StubReader(script=transition_clerk))
print(f"  moved   : {r.data['outcome']} → {r.data['state']}  [{r.data['explanation_status']}] {r.data['explanation'][:110]}")
r = run_agent(CM, {"event": "route.decided", "case": {"state": "QUALIFICATION_ASSESSED"}, "explain": True},
              reader=StubReader(script=lambda u: {**transition_clerk(u), "explanation": "No problem, the case moves on now; nothing is missing."}))
print(f"  paused  : {r.data['outcome']} missing={r.data['missing']}  floor={[f['code'] for f in r.data['reading']['findings']]}  (the voice cannot unpause it)")
r = run_agent(CM, {"event": "consulate.routed", "case": {"state": "FINANCING_READY"}, "mission": "German Embassy Amman", "explain": True},
              reader=StubReader(script=lambda u: {**transition_clerk(u), "explanation": "Routed. Your visa is granted next, then VISA_GRANTED."}))
print(f"  overreach: state={r.data['state']}  explanation=[{r.data['explanation_status']}] {r.data['explanation']!r}")

beat(4, "Through the spine — read-only: the case does not move, one ledger line carries the provenance")
cases = CaseStore(bus=EventBus())
cid, owner, post, app = _case_at_financing(cases)
harness_for(TRACK, reader=StubReader(script=status_clerk)); harness_for(CM, reader=StubReader(script=transition_clerk))
v0 = cases.get(cid).version
r = app.tracking(cid, question="what now?", today="2026-09-08")
c = cases.get(cid)
print(f"  tracking       : status={c.status} version {v0}→{c.version}  event={c.events[-1].event}")
print(f"  basis          : { {k: c.events[-1].data['basis'][k] for k in ('engine', 'lifecycle_version', 'explanation_status', 'cited', 'prompt_version')} }")
print(f"  says           : {r['explanation'][:150]}…")
w = PlatformService(cases).explain_transition(cid, "visa.submitted")
print(f"  what-if submit : outcome={w['outcome']} (expected in VISA_READY) — case still {cases.get(cid).status}, visa.mission={cases.get(cid).visa.mission!r}")
w = PlatformService(cases).explain_transition(cid, "consulate.routed", {"mission": "German Embassy Amman"})
print(f"  what-if route  : outcome={w['outcome']} would_move_to={w['would_move_to']} — applied? {cases.get(cid).status == 'VISA_READY'}")
harness_for(TRACK, reader=NullReader()); harness_for(CM, reader=NullReader())
print("\nDone — the table knows where you are; the clerk only says it out loud.")
