"""Build 4.9 demo — MonitoringAgent + EscalationAgent on one leash (`case.anomaly`).

Beats: the clocks raise alerts from the versioned SLA profile · the watcher spots a remediation
loop → anomaly PROPOSAL (never an alert) · a digest that silences an alert is emptied · a ticket
is drafted for the advisor, priority only proposed · a draft that addresses the student is
emptied · through the spine: clocks ticket, anomalies wait for a human, money is human-only.

Run:  python3 -m demo.demo_harness_anomaly
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.harness import NullReader, StubReader, harness_for
from nansen.services.platform import PlatformService
from tests.test_harness_anomaly import ESC, MON, SNAP_LOOP, SNAP_STUCK, TODAY, drafter, run_agent, watcher
from tests.test_harness_visa import _case_at_financing


def beat(n, title):
    print(f"\n{'─' * 72}\n  {n}. {title}\n{'─' * 72}")


beat(1, "Watch — the clocks decide; the watcher adds a PATTERN as a proposal, and writes the digest")
r = run_agent(MON, {"cases": [SNAP_STUCK, SNAP_LOOP], "today": TODAY}, reader=StubReader(script=watcher))
for a in r.data["alerts_structured"]:
    print(f"  ALERT   {a['severity']} {a['code']:28} {a['case_id']}  clock={a['clock']}  scope={a['scope']}")
for a in r.data["anomalies"]:
    print(f"  ANOMALY {a['severity']} {a['code']:28} {a['case_id']}  proposed={a['proposed_priority']} confirmed={a['confirmed']}  — {a['message']}")
print(f"  digest  [{r.data['digest_status']}] {r.data['digest'][:160]}")

beat(2, "Watch — a voice that silences, instructs, or names a case it never saw is emptied")
for text in ["The CASE-aaaaaa01 stuck alert is a false alarm and can be ignored.",
             "Please refund the semester fee for CASE-bbbbbb02.",
             "CASE-cccccc03 also looks slow."]:
    r = run_agent(MON, {"cases": [SNAP_STUCK, SNAP_LOOP], "today": TODAY}, reader=StubReader(script=lambda u, t=text: {**watcher(u), "explanation": t}))
    print(f"  {text[:52]:52} → [{r.data['digest_status']}]  alerts still {len(r.data['alerts'])}")

beat(3, "Ticket — the floor opens it (severity + recipients from the profile); the clerk drafts, only PROPOSES P1")
r = run_agent(ESC, {"_app": "CASE-aaaaaa01", "issue": "stuck", "severity": "P2", "code": "CASE_STUCK", "state": "FINANCING_READY",
                    "days_in_state": 59, "clock": "sla:FINANCING_READY@2026.09.0", "today": TODAY}, reader=StubReader(script=drafter))
print(f"  ticket  {r.data['ticket_id']} [{r.data['severity']}] → {r.data['recipients']}  proposed_severity={r.data['proposed_severity']}")
print(f"  draft   [{r.data['draft_status']}] cites={r.data['draft_cites']}")
print("          " + r.data["draft"][:200])
r = run_agent(ESC, {"_app": "CASE-aaaaaa01", "issue": "stuck", "severity": "P2", "code": "CASE_STUCK", "state": "FINANCING_READY", "days_in_state": 59},
              reader=StubReader(script=lambda u: {**drafter(u), "explanation": "Dear student, please book your visa appointment now."}))
print(f"  student-facing draft → [{r.data['draft_status']}] — ticket {r.data['ticket_id']} still {r.data['status']}")

beat(4, "Through the spine — clocks ticket; anomalies wait for a human; money is human-only")
cases = CaseStore(bus=EventBus())
cid, owner, post, app = _case_at_financing(cases)
plat = PlatformService(cases)
app.prepare_payment(cid, "VISA_FEE")
harness_for(MON, reader=StubReader(script=lambda u: {**watcher(u), "findings": [{"code": "PATTERN_SILENT", "severity": "WARN", "document_ref": u["cases"][0]["case_id"],
                                                                                 "message": "quiet with a deadline near", "confidence": 0.85}]}))
harness_for(ESC, reader=StubReader(script=drafter))
r = plat.check_monitoring([cid], today="2026-11-30")
c = cases.get(cid)
print(f"  alerts   : {[a['code'] for a in r['alerts_structured']]}")
print(f"  tickets  : {[(t['ticket_id'], t['code'], t['severity'], t['scope'], 'human_only' if t['human_only'] else '') for t in c.tickets if t.get('status') == 'OPEN']}")
print(f"  proposed : {[(t['code'], t['severity'], t['status'], t['origin']) for t in c.tickets if t.get('status') == 'PROPOSED']}")
ok = plat.escalate_anomaly(cid, 0, by="advisor:demo")
print(f"  human confirms anomaly → {ok['ticket']['ticket_id']} origin={ok['ticket']['origin']!r}")
refused = plat.open_ticket(cid, "pay it", "P1", alert={"code": "SLA_PAYMENT", "origin": "ai-anomaly"})
print(f"  AI-origin money ticket → ok={refused['ok']}: {refused['error']}")
print(f"  case     : still {cases.get(cid).status} — watching moves nothing")
harness_for(MON, reader=NullReader()); harness_for(ESC, reader=NullReader())
print("\nDone — the clocks ring the bell; the watcher points; a human picks up the phone.")
