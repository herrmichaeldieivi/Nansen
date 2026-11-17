"""Harness tests — ProgrammeDiscoveryAgent (Build 4.6) + the catalogue loader.

Two things ship together:
  A. The catalogue is a FILE, not a constant — JSON, CSV or XLSX, one loader,
     validated row by row, versioned by content hash. Rejected rows are
     reported, never silently dropped or "fixed". (floor)
  B. The AI (`programme.match`) may re-order the floor's shortlist for THIS
     student, attach per-programme fit/gap notes, and explain its #1 — citing
     programme ids. It can never add a programme the filter excluded, change a
     score, or select. (voice)
"""
import io
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.agents import REGISTRY
from nansen.core import catalogue as C
from nansen.core.base import AgentContext
from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.harness import HarnessConfig, NullReader, StubReader, harness_for
from nansen.services.eligibility import EligibilityService

AGENT = "ProgrammeDiscoveryAgent"
PROFILE = {"profile": {"field_of_interest": "Computer Science", "degree_level": "BACHELOR", "gpa_percent": 82,
                       "german_level": "B1", "english_level": "C1"},
           "hzb_category": "SUBJECT_RESTRICTED"}

STAFF_CSV = """Programme ID;Uni;Degree;Programme;Teaching language;HZB;Min grade;Language certificates;Apply via;VPD;Deadline;Tuition (EUR);Semester fee;City;Notes
tub-bsc-cs;TU Berlin;BSc;Computer Science;German;;;TestDaF 4x4|DSH-2;uni-assist;yes;15.07.2026;0;358,00;Berlin;
tub-bsc-ds;TU Berlin;BSc;Data Science;English;;70%;IELTS 6.5|TOEFL 90;uni-assist;yes;15.07.2026;0;358,00;Berlin;
koeln-bsc-cs;Universität zu Köln;Bachelor;Computer Science;English;direct general;;IELTS 6.0;Direct;no;2026-07-15;0;300;Köln;
rwth-bsc-me;RWTH Aachen;Bachelor;Mechanical Engineering;German;;;TestDaF 4x4;uni-assist;yes;15.07.2026;0;310;Aachen;
"""


def run_agent(payload, reader=None, config=None):
    harness_for(AGENT, reader=reader if reader is not None else NullReader(), config=config)
    return REGISTRY[AGENT](event_bus=EventBus(), store=None).run(
        AgentContext(application_id="t-app", user_id="t-user", payload=payload))


def counsellor(user):
    """Prefers English-taught CS for a B1-German / C1-English student; cites ids."""
    ids = [p["programme_id"] for p in user["shortlist"]]
    by = {p["programme_id"]: p for p in user["shortlist"]}
    eng_cs = [i for i in ids if by[i]["language"] == "ENGLISH" and "Computer" in by[i]["field_of_study"]]
    order = eng_cs + [i for i in ids if i not in eng_cs]
    findings = []
    for i in ids:
        p = by[i]
        findings.append({"code": "PROGRAMME_FIT", "severity": "INFO", "document_ref": i,
                         "message": f"{p['university']} {p['field_of_study']} taught in {p['language'].lower()}", "confidence": 0.85})
        if p["language"] == "GERMAN" and user["profile"].get("german_level") in ("A1", "A2", "B1"):
            findings.append({"code": "PROGRAMME_LANGUAGE_GAP", "severity": "WARN", "document_ref": i,
                             "message": f"needs {p['language_cert_required']}; student is at {user['profile']['german_level']}", "confidence": 0.9})
    top = order[0]
    return {"confidence": 0.88, "needs_human": False, "reason": "ranked by language readiness then field",
            "extractions": [], "findings": findings, "ranked": order,
            "explanation": (f"{by[top]['university']} {by[top]['field_of_study']} ({top}) comes first because it is taught in "
                            f"English and your English is C1, while the German-taught options need TestDaF 4x4. Check the "
                            f"international deadline and whether the programme needs a VPD before you decide."),
            "cited_rules": [top]}


@pytest.fixture(autouse=True)
def _reset():
    yield
    harness_for(AGENT, reader=NullReader())
    C.set_active(None)


# =============================================================== A. the catalogue (floor)
def test_json_csv_xlsx_load_to_the_same_rows():
    base = C.load_catalogue()
    assert base.fmt == "json" and base.ok and base.version.startswith("programmes.json@")
    csv_cat = C.load_catalogue_bytes(C.write_csv(base.programmes), "p.csv")
    xlsx_cat = C.load_catalogue_bytes(C.write_xlsx(base.programmes), "p.xlsx")
    assert csv_cat.fmt == "csv" and xlsx_cat.fmt == "xlsx"
    canon = json.dumps(base.programmes, sort_keys=True)
    assert json.dumps(csv_cat.programmes, sort_keys=True) == canon
    assert json.dumps(xlsx_cat.programmes, sort_keys=True) == canon
    assert csv_cat.version != base.version and xlsx_cat.version != base.version   # hash = content


def test_staff_spreadsheet_aliases_and_formats_are_understood():
    cat = C.load_catalogue_bytes(STAFF_CSV.encode(), "staff.csv")
    assert cat.ok and len(cat.programmes) == 4 and cat.unknown_columns == []
    ds = next(p for p in cat.programmes if p["programme_id"] == "tub-bsc-ds")
    assert ds["degree"] == "BACHELOR" and ds["language"] == "ENGLISH"
    assert ds["grade_requirement"] == 70.0 and ds["semester_fee"] == 358.0
    assert ds["language_cert_required"] == ["IELTS 6.5", "TOEFL 90"]
    assert ds["application_route"] == "UNI_ASSIST" and ds["vpd_required"] is True
    assert ds["deadline"] == "2026-07-15" and ds["international_deadline"] == "2026-07-15"   # 15.07.2026 → ISO
    koeln = next(p for p in cat.programmes if p["programme_id"] == "koeln-bsc-cs")
    assert koeln["hzb_requirement"] == "DIRECT_GENERAL" and koeln["application_route"] == "DIRECT" and koeln["vpd_required"] is False


def test_bad_rows_are_reported_not_fixed_and_duplicates_refused():
    bad = STAFF_CSV + "x1;;Master;Physics;Klingon;;;;;;;;;;\n" + "tub-bsc-cs;Other Uni;Bachelor;Y;English;;;;direct;no;;;;;\n" \
        + "x2;Uni;Bachelor;Z;English;;abc;;direct;maybe;31/02/2026;;;;\n"
    cat = C.load_catalogue_bytes(bad.encode(), "staff.csv")
    assert len(cat.programmes) == 4 and len(cat.rejected) == 3 and not cat.ok
    probs = {r["programme_id"]: r["problems"] for r in cat.rejected}
    assert "university: missing" in probs["x1"]
    assert any("duplicate" in p for p in probs["tub-bsc-cs"])
    assert any("number" in p for p in probs["x2"]) and any("yes/no" in p for p in probs["x2"])


def test_xlsx_with_blank_rows_and_a_named_sheet():
    import openpyxl
    wb = openpyxl.Workbook()
    wb.active.title = "readme"
    wb.active.append(["This sheet is not the data"])
    ws = wb.create_sheet("programmes")
    ws.append(["Programme ID", "University", "Degree", "Field of Study", "Language", "Deadline", "Semester fee"])
    ws.append([None, None, None, None, None, None, None])
    ws.append(["hd-bsc-bio", "Heidelberg", "Bachelor", "Biology", "German", "2026-07-15", 171.75])
    ws.append([])
    ws.append(["", "LMU", "Master", "Physics", "English", "15.01.2027", 150])          # id generated from uni/degree/field
    buf = io.BytesIO(); wb.save(buf)
    with pytest.raises(Exception):
        C.load_catalogue_bytes(buf.getvalue(), "list.xlsx", sheet="nope")
    cat = C.load_catalogue_bytes(buf.getvalue(), "list.xlsx", sheet="programmes")
    assert cat.ok and [p["programme_id"] for p in cat.programmes] == ["hd-bsc-bio", "lmu-mas-physics"]
    assert cat.programmes[1]["deadline"] == "2027-01-15" and cat.programmes[0]["semester_fee"] == 171.75
    first = C.load_catalogue_bytes(buf.getvalue(), "list.xlsx")                         # default = first sheet → no data
    assert not first.programmes and first.rejected == [] and any("no valid programmes" in w for w in first.warnings)


def test_unknown_columns_are_ignored_with_a_warning_not_an_error():
    csv_text = "programme_id,university,degree,field_of_study,language,internal_owner,colour\np1,Uni,Bachelor,Law,German,alice,blue\n"
    cat = C.load_catalogue_bytes(csv_text.encode(), "x.csv")
    assert cat.ok and cat.unknown_columns == ["colour", "internal_owner"] and "ignored unknown columns" in cat.warnings[0]
    assert "colour" not in cat.programmes[0]


# =============================================================== B. the agent (floor + voice)
def test_model_off_is_build_3_plus_catalogue_provenance():
    r = run_agent(PROFILE, reader=NullReader())
    assert r.success and r.data["programmes"][0]["field_of_study"] == "Computer Science"
    assert r.data["catalogue_version"].startswith("programmes.json@") and r.data["ranked_by"] == "floor"
    assert r.data["reading"]["reader"] == "none" and r.data["explanation"] == "" and r.data["explanation_status"] == "none"
    assert [p["rank"] for p in r.data["programmes"]] == [1, 2, 3, 4, 5]


def test_agent_reads_csv_and_xlsx_catalogues_from_the_payload():
    r_csv = run_agent({**PROFILE, "catalogue": {"name": "staff.csv", "bytes": STAFF_CSV.encode()}}, reader=NullReader())
    assert r_csv.success and r_csv.data["catalogue"]["format"] == "csv" and r_csv.data["total_catalog"] == 4
    assert {p["programme_id"] for p in r_csv.data["programmes"]} == {"tub-bsc-cs", "tub-bsc-ds", "koeln-bsc-cs", "rwth-bsc-me"}
    assert r_csv.data["programmes"][0]["programme_id"] in ("tub-bsc-cs", "koeln-bsc-cs")   # both CS bachelor's score 85
    xb = C.write_xlsx(C.load_catalogue_bytes(STAFF_CSV.encode(), "staff.csv").programmes)
    r_x = run_agent({**PROFILE, "catalogue": {"name": "staff.xlsx", "bytes": xb}}, reader=NullReader())
    assert r_x.success and r_x.data["catalogue"]["format"] == "xlsx" and r_x.data["total_catalog"] == 4
    assert [p["programme_id"] for p in r_x.data["programmes"]] == [p["programme_id"] for p in r_csv.data["programmes"]]


def test_rejected_rows_surface_as_a_floor_warning_and_unreadable_files_block():
    bad = STAFF_CSV + "x1;;Master;Physics;Klingon;;;;;;;;;;\n"
    r = run_agent({**PROFILE, "catalogue": {"name": "staff.csv", "bytes": bad.encode()}}, reader=NullReader())
    assert r.success and any(f["code"] == "CATALOGUE_ROWS_REJECTED" for f in r.data["reading"]["findings"])
    r2 = run_agent({**PROFILE, "catalogue": {"name": "x.xlsx", "bytes": b"not a workbook"}}, reader=NullReader())
    assert not r2.success and "unreadable" in r2.summary.lower()
    r3 = run_agent({**PROFILE, "catalogue": {"name": "e.csv", "bytes": b"programme_id,university\n"}}, reader=NullReader())
    assert not r3.success and "no valid programmes" in r3.summary


def test_ai_reorders_within_the_shortlist_and_explains_with_citation():
    payload = {**PROFILE, "catalogue": {"name": "staff.csv", "bytes": STAFF_CSV.encode()}}
    floor = run_agent(payload, reader=NullReader()).data
    r = run_agent(payload, reader=StubReader(script=counsellor))
    d = r.data
    assert d["ranked_by"] == "ai" and d["programmes"][0]["programme_id"] == "koeln-bsc-cs"       # English CS first
    assert {p["programme_id"] for p in d["programmes"]} == {p["programme_id"] for p in floor["programmes"]}  # same set
    assert d["floor_order"] == [p["programme_id"] for p in floor["programmes"]]
    for p in d["programmes"]:                                                                  # scores untouched
        assert p["match_score"] == next(q["match_score"] for q in floor["programmes"] if q["programme_id"] == p["programme_id"])
    tub = next(p for p in d["programmes"] if p["programme_id"] == "tub-bsc-cs")
    assert any(n["code"] == "PROGRAMME_LANGUAGE_GAP" for n in tub["ai_notes"])
    assert d["explanation_status"] == "ok" and d["explanation_cites"] == ["koeln-bsc-cs"] and "koeln-bsc-cs" in d["explanation"]


def test_model_only_sees_the_shortlist_never_the_whole_catalogue_or_case():
    stub = StubReader(script=counsellor)
    run_agent({**PROFILE, "approvals": ["APR-1"], "case_id": "CASE-9"}, reader=stub)
    sent = json.loads(stub.calls[0]["user"])
    assert set(sent) == {"profile", "hzb_category", "shortlist", "catalogue_version", "today"}
    assert len(sent["shortlist"]) <= 5 and "APR-1" not in stub.calls[0]["user"] and "CASE-9" not in stub.calls[0]["user"]
    assert "source_note" not in sent["shortlist"][0] and "certification" not in sent["shortlist"][0]


# --------------------------------------------------------------- rule 7 / leash
def test_ai_cannot_smuggle_in_a_programme_the_filter_excluded():
    def smuggler(user):
        out = counsellor(user)
        out["ranked"] = ["harvard-bsc-cs"] + out["ranked"]           # not in the shortlist
        out["cited_rules"] = ["harvard-bsc-cs"]
        out["findings"].append({"code": "PROGRAMME_FIT", "severity": "INFO", "document_ref": "harvard-bsc-cs",
                                "message": "great school", "confidence": 0.9})
        return out
    payload = {**PROFILE, "catalogue": {"name": "staff.csv", "bytes": STAFF_CSV.encode()}}
    r = run_agent(payload, reader=StubReader(script=smuggler))
    d = r.data
    assert all(p["programme_id"] != "harvard-bsc-cs" for p in d["programmes"])
    assert "harvard-bsc-cs" in d["reading"]["uncited"] and "harvard-bsc-cs" not in d["reading"]["ranked"]
    assert d["reading"]["needs_human"] and d["ranked_by"] == "floor"                 # doubt ⇒ floor order
    assert d["explanation_status"] == "unverified"
    assert all(n["document_ref"] != "harvard-bsc-cs" for p in d["programmes"] for n in p["ai_notes"])


def test_partial_ranking_keeps_the_rest_in_floor_order():
    def lazy(user):
        out = counsellor(user)
        out["ranked"] = ["rwth-bsc-me"]                                # ranks only one
        out["cited_rules"] = ["rwth-bsc-me"]
        return out
    payload = {**PROFILE, "catalogue": {"name": "staff.csv", "bytes": STAFF_CSV.encode()}}
    floor_ids = [p["programme_id"] for p in run_agent(payload, reader=NullReader()).data["programmes"]]
    r = run_agent(payload, reader=StubReader(script=lazy))
    ids = [p["programme_id"] for p in r.data["programmes"]]
    assert ids[0] == "rwth-bsc-me" and ids[1:] == [i for i in floor_ids if i != "rwth-bsc-me"]


def test_low_confidence_keeps_floor_order_and_marks_unverified():
    stub = StubReader(default={"confidence": 0.3, "needs_human": False, "reason": "meh", "extractions": [], "findings": [],
                               "ranked": ["rwth-bsc-me", "tub-bsc-cs"], "explanation": "RWTH first. rwth-bsc-me", "cited_rules": ["rwth-bsc-me"]})
    payload = {**PROFILE, "catalogue": {"name": "staff.csv", "bytes": STAFF_CSV.encode()}}
    r = run_agent(payload, reader=stub, config=HarnessConfig(threshold=0.75))
    assert r.data["ranked_by"] == "floor" and r.data["programmes"][0]["programme_id"] != "rwth-bsc-me"
    assert r.data["explanation_status"] == "unverified"


@pytest.mark.parametrize("bad", ["", "nonsense", "{\"ranked\": \"tub-bsc-cs\", \"explanation\": 7}"])
def test_garbage_and_outage_are_the_floor(bad):
    payload = {**PROFILE, "catalogue": {"name": "staff.csv", "bytes": STAFF_CSV.encode()}}
    r = run_agent(payload, reader=StubReader(default=bad))
    assert r.success and r.data["ranked_by"] == "floor" and r.data["explanation"] == ""
    r2 = run_agent(payload, reader=StubReader(fail=True))
    assert r2.success and r2.data["reading"]["reader"] == "none" and r2.data["ranked_by"] == "floor"


# --------------------------------------------------------------- spine
def test_spine_discover_from_xlsx_records_catalogue_version_and_selection_stays_the_students():
    cases = CaseStore(bus=EventBus())
    cid = cases.create(student={"full_name": "Layal Haddad", "education_country": "Syria", "gpa_percent": 82.0}).case_id
    el = EligibilityService(cases)
    assert el.assess(cid, {"country": "Syria", "title": "Al-Shahada Al-Thanawiyya", "gpa_percent": 82.0})["ok"]
    el.record_language_profile(cid, german_level="B1", english_level="C1")
    xb = C.write_xlsx(C.load_catalogue_bytes(STAFF_CSV.encode(), "staff.csv").programmes)
    harness_for(AGENT, reader=StubReader(script=counsellor))
    r = el.discover(cid, field="Computer Science", catalogue={"name": "staff.xlsx", "bytes": xb})
    assert r["ok"] and r["catalogue"]["format"] == "xlsx" and r["explanation_status"] == "ok"
    case = cases.get(cid)
    assert case.status == "PROGRAMMES_SELECTED"
    assert case.programmes.shortlist[0]["programme_id"] == "koeln-bsc-cs"
    assert case.programmes.catalogue_version.startswith("staff.xlsx@")
    assert case.programmes.selected == {}                                              # nobody selected anything
    basis = case.events[-1].data["basis"]
    assert basis["engine"] == "programme-filter" and basis["catalogue_version"].startswith("staff.xlsx@")
    assert basis["ranked_by"] == "ai" and basis["reader"] == "stub" and basis["cited"] == ["koeln-bsc-cs"] and basis["prompt_version"]
    # the student's click, not the model's rank, selects — and can pick #3 if they like
    s = el.select(cid, "tub-bsc-cs")
    assert s["ok"] and cases.get(cid).programmes.selected["programme_id"] == "tub-bsc-cs"
    assert not el.select(cid, "harvard-bsc-cs")["ok"]                                 # not on the shortlist → refused


def test_active_catalogue_override_flows_into_discovery_and_resets():
    cat = C.load_catalogue_bytes(STAFF_CSV.encode(), "staff.csv")
    C.set_active(cat)
    r = run_agent(PROFILE, reader=NullReader())
    assert r.data["catalogue_version"] == cat.version and r.data["total_catalog"] == 4
    C.set_active(None)
    r = run_agent(PROFILE, reader=NullReader())
    assert r.data["catalogue_version"].startswith("programmes.json@") and r.data["total_catalog"] == 6
