"""Build 4.7 demo — VisaAgent + ConsularRoutingAgent on one leash (`visa.dossier`).

Beats: mission explained (Syria exception) · wrong-mission voice rejected · dossier review
with a short blocked account (fact quoted verbatim) · inflated amount rejected · a SIGNED
submit stopped by an AI name-mismatch block, recorded, then fixed and submitted.

Run:  python3 -m demo.demo_harness_visa
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.harness import NullReader, StubReader, harness_for
from tests.test_harness_visa import CONSUL, FULL_DOCS, VISA, _case_at_financing, dossier_clerk, mission_clerk, run_agent


def beat(n, title):
    print(f"\n{'─' * 72}\n  {n}. {title}\n{'─' * 72}")


beat(1, "Mission — the table decides, the clerk explains the Syria exception and cites the entry")
r = run_agent(CONSUL, {"residence_country": "Syria", "nationality": "Syrian"}, reader=StubReader(script=mission_clerk))
print(f"  mission       : {r.data['mission']}")
print(f"  accepts       : {r.data['accepts'][:3]}…  entry={r.data['entry_id']} v{r.data['consular_version']}")
print(f"  explanation   : [{r.data['explanation_status']}] cites={r.data['explanation_cites']}")
print("                  " + r.data["explanation"][:300])


def wrong(user):
    out = mission_clerk(user)
    out["explanation"] = "Just apply at the German Embassy New Delhi, it is faster. consular:Syria"
    return out


beat(2, "Mission — a voice that points to a mission outside the entry is emptied")
r = run_agent(CONSUL, {"residence_country": "Syria", "nationality": "Syrian"}, reader=StubReader(script=wrong))
print(f"  mission       : {r.data['mission'][:40]}…   explanation=[{r.data['explanation_status']}] text={r.data['explanation']!r}")

beat(3, "Dossier review — short blocked account: the clerk quotes the fact VERBATIM, the checklist lists what is missing")
docs = FULL_DOCS[:2] + [{"ref": "d3", "type": "BlockedAccountProof", "content": "Sperrkonto — Layal Haddad — Guthaben EUR 9.000,00"}]
r = run_agent(VISA, {"admission": True, "finance_proof": True, "action": "review", "documents": docs,
                     "applicant": {"full_name": "Layal Haddad"}, "today": "2026-09-07"}, reader=StubReader(script=dossier_clerk))
d = r.data["dossier"]
print(f"  missing (floor): {d['missing']}")
print(f"  money facts    : {[(f['id'], f['amount'], f.get('monthly')) for f in d['money_facts']]}")
for item, fs in d["per_item"].items():
    for f in fs:
        if f["code"] != "DOSSIER_ITEM_MISSING":
            print(f"  finding        : {f['severity']:5} {f['code']} on {item} — {f['message']}")
print(f"  proposed       : {[(p['ref'], p['holder_name']) for p in d['proposed']]}  (confirmed=False)")
print(f"  explanation    : [{d['explanation_status']}] cites={d['explanation_cites']}")
print("                   " + d["explanation"][:300])


def inflator(user):
    out = dossier_clerk(user)
    out["explanation"] = "You need EUR 13.092 in the blocked account (EUR 1.091 per month). money:BLOCKED_ACCOUNT_STUDY@2026.09.1"
    return out


beat(4, "Dossier — an explanation stating an amount that is not in money_facts.json is emptied")
r = run_agent(VISA, {"admission": True, "finance_proof": True, "action": "review", "documents": FULL_DOCS}, reader=StubReader(script=inflator))
print(f"  explanation    : [{r.data['dossier']['explanation_status']}] text={r.data['dossier']['explanation']!r}")

beat(5, "Through the spine — a SIGNED submit is stopped by an AI block, recorded, then fixed")
cases = CaseStore(bus=EventBus())
cid, owner, post, app = _case_at_financing(cases)
harness_for(CONSUL, reader=StubReader(script=mission_clerk))
harness_for(VISA, reader=StubReader(script=dossier_clerk))
post.route_consular(cid)
print(f"  routed         : {cases.get(cid).status}  entry={cases.get(cid).visa.mission_entry}  expl=[{cases.get(cid).visa.mission_explanation_status}]")
rv = post.visa_review(cid, FULL_DOCS[:3], today="2026-09-07")
print(f"  free review    : missing={rv['missing']}  booked? {bool(cases.get(cid).visa.appointment_date)}")
post.visa_book(cid, "2026-08-20", lambda ap: owner, documents=FULL_DOCS)
prep = app.prepare_payment(cid, "VISA_FEE")["prep"]; app.execute_payment(cid, prep["prep_id"], lambda ap: owner)
print(f"  booked         : {cases.get(cid).visa.status} {cases.get(cid).visa.appointment_date}  basis(book)={json.dumps(next(e.data["basis"] for e in reversed(cases.get(cid).events) if e.event == "visa.appointment_booked"))[:150]}…")
bad = [dict(x) for x in FULL_DOCS]; bad[1] = {"ref": "d2", "type": "AdmissionLetter", "content": "Zulassungsbescheid — Omar Nasser"}
s = post.visa_submit(cid, [x["type"] for x in bad], lambda ap: owner, documents=bad)
c = cases.get(cid)
print(f"  submit (signed): ok={s['ok']}  → {s['error'][:90]}…")
print(f"  case           : visa.status={c.visa.status}  last event={c.events[-1].event}  basis.ai_blocking={c.events[-1].data['basis']['ai_blocking']}")
s = post.visa_submit(cid, [x["type"] for x in FULL_DOCS], lambda ap: owner, documents=FULL_DOCS)
print(f"  fixed + resign : ok={s['ok']}  visa.status={cases.get(cid).visa.status}  case={cases.get(cid).status}")
harness_for(CONSUL, reader=NullReader()); harness_for(VISA, reader=NullReader())
print("\nDone — the table routes, the checklist gates, the human signs; the model reads, warns and quotes the facts.")
