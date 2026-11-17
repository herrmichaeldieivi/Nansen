"""F-17 / F-18 — the three facts that used to live only in caller payloads now live on the case:

  visa.expiry            set with the grant (`visa_poll(expiry=)`), read by `permit_review`
  programmes.selected.semester_start   a catalogue column (JSON/CSV/XLSX), read by travel / insurance / Anmeldung facts
  travel.arrival_date    set by `travel_plan(arrival_date=)` / `arrival(arrival_date=)`, read by insurance + Anmeldung facts
"""
from __future__ import annotations

import pytest

from nansen.core import catalogue as C
from nansen.core import policy
from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.harness import NullReader, harness_for
from nansen.services.enrolment import EnrolmentService
from tests.test_harness_forms import FULL_DOCS, _visa_granted


@pytest.fixture(autouse=True)
def _reset():
    yield
    policy.clear_overrides()
    for n in ("HousingAgent", "AnmeldungAgent", "ResidencePermitAgent", "InsuranceAgent", "TravelAgent"):
        harness_for(n, reader=NullReader())


def test_semester_start_is_a_catalogue_column_in_all_three_formats():
    base = C.load_catalogue()
    assert all(p.get("semester_start") for p in base.programmes), "every shipped programme carries semester_start"
    assert "semester_start" in C.TEMPLATE_COLUMNS and "semester_start" in C.OPTIONAL_STR
    for blob, name in ((C.write_csv(base.programmes), "p.csv"), (C.write_xlsx(base.programmes), "p.xlsx")):
        cat = C.load_catalogue_bytes(blob, name)
        assert cat.ok and [p["semester_start"] for p in cat.programmes] == [p["semester_start"] for p in base.programmes]
    # the shipped templates staff download carry the column too
    assert C.load_catalogue("nansen/data/programmes_template.csv").programmes[0].get("semester_start")
    assert C.load_catalogue("nansen/data/programmes_template.xlsx").programmes[0].get("semester_start")


def test_visa_expiry_lands_with_the_grant_and_permit_review_uses_it():
    cases = CaseStore(bus=EventBus())
    from tests.test_harness_visa import _case_at_financing
    cid, owner, post, app = _case_at_financing(cases)
    post.route_consular(cid)
    post.visa_book(cid, "2026-08-20", lambda ap: owner)
    prep = app.prepare_payment(cid, "VISA_FEE")["prep"]
    app.execute_payment(cid, prep["prep_id"], lambda ap: owner)
    post.visa_submit(cid, [d["type"] for d in FULL_DOCS], lambda ap: owner)
    post.visa_poll(cid, "GRANTED", expiry="2026-12-31")
    c = cases.get(cid)
    assert c.visa.status == "GRANTED" and c.visa.expiry == "2026-12-31"
    assert [e for e in c.events if e.event == "visa.granted"][-1].event == "visa.granted"   # one grant line, expiry on the record
    # permit_review no longer needs the caller to repeat the expiry: an appointment after it trips the floor
    post.housing_secure(cid, "DORM-1", "DORM", "Studierendenwerk Berlin", "2026-09-15")
    post.travel_plan(cid, "AMM", "BER")
    post.arrival(cid)
    enr = EnrolmentService(cases)
    r = enr.permit_review(cid, [], permit={"appointment_date": "2027-01-15"}, today="2026-10-01")
    assert "PERMIT_APPOINTMENT_AFTER_VISA_EXPIRY" in [f["code"] for f in r["review"]["floor_findings"]] or \
        any("visa expiry 2026-12-31" in f["message"] for f in r["review"]["floor_findings"])
    # a caller-supplied value still wins (correction path), never silently ignored
    r = enr.permit_review(cid, [], permit={"appointment_date": "2027-01-15"}, today="2026-10-01", visa_expiry="2027-03-01")
    assert not any("visa expiry" in f["message"] for f in r["review"]["floor_findings"])


def test_travel_plan_defaults_semester_start_from_catalogue_and_records_arrival_date():
    cases = CaseStore(bus=EventBus())
    cid, owner, post, app = _visa_granted(cases)
    c = cases.get(cid)
    sem = c.programmes.selected["semester_start"]
    assert sem
    post.housing_secure(cid, "DORM-1", "DORM", "Studierendenwerk Berlin", "2026-09-15")
    r = post.travel_plan(cid, "AMM", "BER", arrival_date="2026-09-20")          # no semester_start argument any more
    assert r["ok"] and sem in r["itinerary"]["flights"][0] and r["itinerary"]["arrival_date"] == "2026-09-20"
    c = cases.get(cid)
    assert c.travel.arrival_date == "2026-09-20" and c.travel.itinerary["arrival_date"] == "2026-09-20"
    # arrival() can confirm/correct the date
    post.arrival(cid, arrival_date="2026-09-21")
    assert cases.get(cid).travel.arrival_date == "2026-09-21"
    # arriving after semester start is flagged on the receipt (floor, no model)
    from nansen.agents import REGISTRY
    from nansen.core.base import AgentContext
    r2 = REGISTRY["TravelAgent"]().run(AgentContext(user_id="u", application_id="a", payload={"visa_granted": True, "semester_start": sem, "arrival_date": "2026-10-15"}))
    assert "WARNING: arrival 2026-10-15 is after semester start" in r2.data["itinerary"]["notes"]
    # a programme without semester_start and no argument is an honest error, not a silent default
    cases2 = CaseStore(bus=EventBus())
    cid2, owner2, post2, _ = _visa_granted(cases2)
    post2.housing_secure(cid2, "DORM-1", "DORM", "Studierendenwerk Berlin", "2026-09-15")
    from nansen.core.case import CaseMutation, MutationKind
    c2 = cases2.get(cid2)
    cases2.apply(CaseMutation(case_id=cid2, actor=owner2, kind=MutationKind.PATCH, event="case.noted",
                              patch={"programmes.selected": {**c2.programmes.selected, "semester_start": ""}}, expected_version=c2.version))
    r3 = post2.travel_plan(cid2, "AMM", "BER")
    assert not r3["ok"] and "semester_start unknown" in r3["error"]
    assert post2.travel_plan(cid2, "AMM", "BER", semester_start="2026-10-01")["ok"]


def test_insurance_and_anmeldung_facts_come_from_the_case_now():
    cases = CaseStore(bus=EventBus())
    cid, owner, post, app = _visa_granted(cases)
    post.housing_secure(cid, "DORM-1", "DORM", "Studierendenwerk Berlin", "2026-09-15")
    post.travel_plan(cid, "AMM", "BER", arrival_date="2026-09-20")
    facts = post._insurance_facts(cases.get(cid), today="2026-09-01")
    assert facts["semester_start"] == cases.get(cid).programmes.selected["semester_start"] and facts["arrival_date"] == "2026-09-20"
    # cover must start by arrival: a policy starting after the arrival date is a gap the floor sees without caller help
    r = post.insurance_review(cid, [], policy={"insurance_type": "STATUTORY", "start_date": "2026-11-01"}, today="2026-09-01")
    assert "INSURANCE_COVER_GAP" in [f["code"] for f in r["review"]["floor_findings"]]
    enr = EnrolmentService(cases)
    pf = enr._person_facts(cases.get(cid))
    assert pf["arrival_date"] == "2026-09-20" and pf["semester_start"] == facts["semester_start"] and pf["move_in_date"] == "2026-09-15"
