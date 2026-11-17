"""Build 4.4 demo — the harnessed QualificationAgent (first READS-AND-EXPLAINS chair).

Five beats:
  1. Model off  → the rules engine alone (Build 3 output + provenance).
  2. Good clerk → same category, plus a plain-English explanation that CITES the rule row.
  3. Liar       → invents rule ids → stripped, explanation marked unverified, human flagged.
  4. Overreach  → the sentence says "direct general access" → REJECTED, student never sees it.
  5. Spine      → the case stores explanation + status; ledger basis carries rule id + version.

Run:  python3 -m demo.demo_harness_qualification
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.harness import NullReader, StubReader, harness_for
from nansen.services.eligibility import EligibilityService
from tests.test_harness_qualification import LAYAL_CERT, good_clerk, run_agent

AGENT = "QualificationAgent"


def beat(n, title):
    print(f"\n{'─' * 72}\n  {n}. {title}\n{'─' * 72}")


def show(r):
    d = r.data
    print(f"  category      : {d['hzb_category']}   (rule {d.get('rule_id')} @ {d.get('rules_version')})")
    print(f"  pathway       : {d['pathway']}")
    print(f"  reader        : {d['reading']['reader']}  conf={d['reading']['confidence']:.2f}  needs_human={d['reading']['needs_human']}")
    print(f"  proposed      : {d['reading']['proposed'] or '—'}")
    if d['reading']['findings']:
        for f in d['reading']['findings']:
            print(f"  finding       : {f['severity']:5} {f['code']} — {f['message']}")
    print(f"  explanation   : [{d['explanation_status']}] cites={d['explanation_cites']} uncited={d['reading']['uncited']}")
    if d['explanation']:
        print("                  " + d['explanation'][:300].replace("\n", " "))


beat(1, "Model OFF — the engine alone decides")
show(run_agent({"certificate": LAYAL_CERT}, reader=NullReader()))

beat(2, "Good clerk — same category, explained and cited")
show(run_agent({"certificate": LAYAL_CERT}, reader=StubReader(script=good_clerk)))


def liar(user):
    out = good_clerk(user)
    out["cited_rules"] = ["SY-THAN-2019", "ANABIN-§4"]
    return out


beat(3, "Liar — cites rule ids that are not in the table")
show(run_agent({"certificate": LAYAL_CERT}, reader=StubReader(script=liar)))


def overreach(user):
    out = good_clerk(user)
    out["explanation"] = ("Good news: with 82% your Thanawiyya counts as direct general access, "
                          "so you can apply to any programme. Cited SY-THAN.")
    return out


beat(4, "Overreach — fluent, confident, and wrong about the category")
show(run_agent({"certificate": LAYAL_CERT}, reader=StubReader(script=overreach)))

beat(5, "Through the spine — Layal's case")
cases = CaseStore(bus=EventBus())
cid = cases.create(student={"full_name": "Layal Haddad", "education_country": "Syria", "gpa_percent": 82.0},
                   programme_id="tu-berlin-bsc-cs").case_id
harness_for(AGENT, reader=StubReader(script=good_clerk))
r = EligibilityService(cases).assess(cid, LAYAL_CERT)
case = cases.get(cid)
print(f"  status        : {case.status}  v{case.version}")
print(f"  qualification : {case.qualification.hzb_category} / {case.qualification.pathway}")
print(f"  explanation   : [{case.qualification.explanation_status}] {case.qualification.explanation[:140]}…")
print(f"  raw text kept?: {'content' in case.qualification.certificate}")
print(f"  ledger basis  : {json.dumps(case.events[-1].data['basis'], ensure_ascii=False)}")
harness_for(AGENT, reader=NullReader())
print("\nDone — the engine classified every time; the model only ever explained (or was silenced).")
