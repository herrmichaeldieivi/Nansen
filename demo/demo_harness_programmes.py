"""Build 4.6 demo — ProgrammeDiscoveryAgent reads a staff SPREADSHEET and the AI ranks the shortlist.

Beats: staff CSV (German-style: semicolons, 15.07.2026, 358,00) → same rows as XLSX
· bad rows reported, not fixed · model off → floor order · counsellor reorders + explains
· smuggler tries to add Harvard → stripped · spine: ledger records catalogue version;
selection is the student's click.

Run:  python3 -m demo.demo_harness_programmes
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.core import catalogue as C
from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.harness import NullReader, StubReader, harness_for
from nansen.services.eligibility import EligibilityService
from tests.test_harness_programmes import PROFILE, STAFF_CSV, counsellor, run_agent

AGENT = "ProgrammeDiscoveryAgent"


def beat(n, title):
    print(f"\n{'─' * 72}\n  {n}. {title}\n{'─' * 72}")


def show(r):
    d = r.data
    print(f"  catalogue     : {d['catalogue_version']} ({d['catalogue']['format']}, {d['total_catalog']} rows, {d['catalogue']['rejected']} rejected)")
    print(f"  reader        : {d['reading']['reader']}  conf={d['reading']['confidence']:.2f}  ranked_by={d['ranked_by']}  needs_human={d['reading']['needs_human']}")
    for p in d["programmes"]:
        notes = ", ".join(n["code"].replace("PROGRAMME_", "") for n in p["ai_notes"]) or "—"
        print(f"   #{p['rank']} (floor #{p['floor_rank']}) {p['programme_id']:14} {p['university']:20} {p['language']:8} score={p['match_score']:3}  ai: {notes}")
    if d["reading"]["uncited"]:
        print(f"  stripped      : {d['reading']['uncited']}")
    print(f"  explanation   : [{d['explanation_status']}] cites={d['explanation_cites']}")
    if d["explanation"]:
        print("                  " + d["explanation"][:300])


beat(1, "One loader, three formats — a staff CSV and its XLSX twin load to identical rows")
csv_cat = C.load_catalogue_bytes(STAFF_CSV.encode(), "staff.csv")
xlsx_bytes = C.write_xlsx(csv_cat.programmes)
xlsx_cat = C.load_catalogue_bytes(xlsx_bytes, "staff.xlsx")
print(f"  csv : {csv_cat.summary()}")
print(f"  xlsx: {xlsx_cat.summary()}")
print(f"  identical rows: {json.dumps(csv_cat.programmes, sort_keys=True) == json.dumps(xlsx_cat.programmes, sort_keys=True)}")
p = csv_cat.programmes[1]
print(f"  e.g. '{p['programme_id']}': '15.07.2026'→{p['deadline']}  '358,00'→{p['semester_fee']}  'BSc'→{p['degree']}  'IELTS 6.5|TOEFL 90'→{p['language_cert_required']}")

beat(2, "Bad rows are reported, never fixed")
bad = STAFF_CSV + "x1;;Master;Physics;Klingon;;;;;;;;;;\n" + "tub-bsc-cs;Other Uni;Bachelor;Y;English;;;;direct;no;;;;;\n"
b = C.load_catalogue_bytes(bad.encode(), "staff_v2.csv")
for r in b.rejected:
    print(f"  row {r['row']:2} {r['programme_id'] or '(no id)':12} → {r['problems']}")

beat(3, "Model OFF — the filter's own order")
payload = {**PROFILE, "catalogue": {"name": "staff.xlsx", "bytes": xlsx_bytes}}
show(run_agent(payload, reader=NullReader()))

beat(4, "Counsellor — B1 German / C1 English student: English-taught CS goes first, gaps flagged")
show(run_agent(payload, reader=StubReader(script=counsellor)))


def smuggler(user):
    out = counsellor(user)
    out["ranked"] = ["harvard-bsc-cs"] + out["ranked"]
    out["cited_rules"] = ["harvard-bsc-cs"]
    return out


beat(5, "Smuggler — tries to put a programme on the list that the filter never produced")
show(run_agent(payload, reader=StubReader(script=smuggler)))

beat(6, "Through the spine — the ledger knows which spreadsheet; the student clicks")
cases = CaseStore(bus=EventBus())
cid = cases.create(student={"full_name": "Layal Haddad", "education_country": "Syria", "gpa_percent": 82.0}).case_id
el = EligibilityService(cases)
el.assess(cid, {"country": "Syria", "title": "Al-Shahada Al-Thanawiyya", "gpa_percent": 82.0})
el.record_language_profile(cid, german_level="B1", english_level="C1")
harness_for(AGENT, reader=StubReader(script=counsellor))
r = el.discover(cid, field="Computer Science", catalogue={"name": "staff.xlsx", "bytes": xlsx_bytes})
case = cases.get(cid)
print(f"  status        : {case.status}  v{case.version}")
print(f"  shortlist     : {[p['programme_id'] for p in case.programmes.shortlist]}  (catalogue {case.programmes.catalogue_version})")
print(f"  ledger basis  : {json.dumps(case.events[-1].data['basis'])}")
print(f"  selected      : {case.programmes.selected or '— nothing; the AI ranked, it did not choose'}")
s = el.select(cid, "tub-bsc-cs")
print(f"  student picks : tub-bsc-cs (the AI's #2) → {cases.get(cid).programmes.selected['programme_id']}  ok={s['ok']}")
print(f"  off-list pick : harvard-bsc-cs → {el.select(cid, 'harvard-bsc-cs')}")
harness_for(AGENT, reader=NullReader())
print("\nDone — the spreadsheet is the catalogue, the filter is the floor, the AI ranks, the student decides.")
