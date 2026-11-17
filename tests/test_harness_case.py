"""Harness tests — TrackingAgent + CaseManagerAgent (Build 4.8, `case.explain`).

Two chairs, one leash, both READ-ONLY over the state machine:
  status      (TrackingAgent)    — "where is my application and what happens next?" narrated
                                   from the lifecycle table slice for the current state.
  transition  (CaseManagerAgent) — what one event just did / would do (moved, held, paused,
                                   observed), narrated from the transition spec.
Neither may move a state, promise a date, claim an outcome the state does not hold, or cite
an id it was not shown. The state machine decides first; the voice only speaks about it.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.agents import REGISTRY
from nansen.agents.case_voice import case_voice, dates_in, durations_in, outcome_claims
from nansen.core.base import AgentContext
from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.core.lifecycle import STATES, explain_slice, lifecycle_version
from nansen.harness import HarnessConfig, NullReader, StubReader, harness_for
from nansen.services.application import ApplicationService
from nansen.services.platform import PlatformService
from tests.test_harness_visa import _case_at_financing

TRACK, CM = "TrackingAgent", "CaseManagerAgent"


def run_agent(name, payload, reader=None, config=None):
    harness_for(name, reader=reader if reader is not None else NullReader(), config=config)
    return REGISTRY[name](event_bus=EventBus(), store=None).run(
        AgentContext(application_id="t-app", user_id="t-user", payload=payload))


def status_clerk(user):
    st, nx = user["state"], user.get("next") or {}
    text = (f"Your case is at {st['name']}, step {st['index'] + 1} of {st['of']}. Last thing that happened: "
            f"{user['last_event']['event']} on {user['last_event']['date']}. Next: {nx.get('event')} — "
            f"{nx.get('actor')} acts; still needed: {', '.join(nx.get('missing') or []) or 'nothing'}.")
    if user.get("question"):
        text += " Your question: the state does not say when — I can only tell you what happens next."
    return {"confidence": 0.9, "needs_human": False, "reason": "narrated", "extractions": [], "findings": [],
            "explanation": text, "cited_rules": [st["id"]] + ([nx["id"]] if nx else [])}


def transition_clerk(user):
    tr = user.get("transition") or {}
    text = (f"Outcome: {user['outcome']}. The event {user['event']} arrived while the case is at {user['from']['name']}. "
            + (f"It moves the case to {user['to']['name']}; {tr.get('actor')} acted. " if user['outcome'] == 'moved' else "")
            + (f"Missing: {', '.join(user['missing_facts'])}. " if user['missing_facts'] else "")
            + (f"It is only expected in {', '.join(x['name'] for x in user['expected_states'])}. " if user['outcome'] == 'held' else ""))
    return {"confidence": 0.9, "needs_human": False, "reason": "narrated", "extractions": [], "findings": [],
            "explanation": text, "cited_rules": [tr["id"]] if tr else [user["from"]["id"]]}


STATUS_PAYLOAD = {"lifecycle_status": "FINANCING_READY", "admitted": True, "financing_done": True,
                  "facts": {"finance_status": "CONFIRMED"}, "today": "2026-09-08",
                  "last_event": {"event": "finance.confirmed", "ts": "2026-09-01T10:00:00+00:00"},
                  "deadlines": [{"deadline_id": "d1", "type": "VISA_APPOINTMENT_BOOK", "due_date": "2026-09-15", "completed": False},
                                {"deadline_id": "d2", "type": "FINANCE_PROOF", "due_date": "2026-08-20", "completed": False}]}


@pytest.fixture(autouse=True)
def _reset():
    yield
    harness_for(TRACK, reader=NullReader())
    harness_for(CM, reader=NullReader())


# =============================================================== the deterministic slice
def test_explain_slice_is_the_table_and_versioned():
    sl = explain_slice("VISA_READY", {"mission": "German Embassy Amman"})
    assert sl["state_id"] == "state:VISA_READY" and sl["main_next"]["id"] == "transition:visa.submitted->VISA_SUBMITTED"
    assert sl["main_next"]["actor"] and sl["main_next"]["missing"] == ["visa_case_id"] and sl["next_agents"] == ["VisaAgent"]
    assert sl["lifecycle_version"].startswith("lifecycle:") and lifecycle_version() == sl["lifecycle_version"]
    assert all(o["to"] in STATES for o in sl["outgoing"])
    assert explain_slice("ACTIVE_STUDENT")["main_next"] is None                      # end of the road


# =============================================================== the vetoes, unit-level
def test_voice_helpers():
    assert dates_in("book by 2026-09-15 or 3 October 2026 or Oct 3") == [(2026, 9, 15), (2026, 10, 3), (None, 10, 3)]
    assert durations_in("usually takes 4-6 weeks, then a few days") and not durations_in("in the coming period")
    assert not durations_in("stuck for 59 days; last change 3 weeks ago") and durations_in("expect it within 3 weeks")
    assert outcome_claims("Your visa was granted.") == ["granted"]
    assert outcome_claims("once your visa is granted you will travel; it has not been approved yet") == []


class _R:
    def __init__(self, text, cites=("state:VISA_READY",), needs_human=False):
        self.explanation, self.cited_rules, self.needs_human = text, list(cites), needs_human


@pytest.mark.parametrize("text,status", [
    ("You are at VISA_READY; next is VISA_SUBMITTED once you hand in the file by 2026-09-15.", "ok"),
    ("You are admitted and at VISA_READY.", "ok"),                                          # admitted is true in outcomes
    ("Good news, your visa has been granted!", "rejected:asserts_outcome_not_in_state"),
    ("You are basically at VISA_GRANTED already.", "rejected:asserts_other_state"),
    ("Expect the decision by 2026-10-01.", "rejected:states_date_not_in_input"),
    ("Expect the decision around October 1.", "rejected:states_date_not_in_input"),
    ("The embassy usually takes 4-6 weeks.", "rejected:estimates_duration"),
    ("It will be done within a few days.", "rejected:estimates_duration"),
])
def test_case_voice_vetoes(text, status):
    out, st = case_voice(_R(text), anchor_id="state:VISA_READY", anchor_kind="state",
                         allowed_states={"VISA_READY", "VISA_SUBMITTED"}, allowed_dates=["2026-09-15"],
                         outcomes={"admitted": True, "visa_granted": False, "enrolled": False, "rejected": False})
    assert st == status and (out == text if status == "ok" else out == "")


def test_case_voice_unverified_when_anchor_not_cited():
    _, st = case_voice(_R("You are at VISA_READY.", cites=["transition:visa.submitted->VISA_SUBMITTED"]), anchor_id="state:VISA_READY",
                       anchor_kind="state", allowed_states={"VISA_READY"}, allowed_dates=[], outcomes={})
    assert st == "unverified:does_not_cite_state"


# =============================================================== TrackingAgent — status chair
def test_status_model_off_is_build_3_plus_table_slice():
    r = run_agent(TRACK, STATUS_PAYLOAD, reader=NullReader())
    assert r.success and r.data["unified_status"] == "financing" and r.data["progress_pct"] == 58        # legacy view untouched
    assert r.data["lifecycle"]["main_next"]["id"] == "transition:consulate.routed->VISA_READY"
    assert r.data["explanation"] == "" and r.data["explanation_status"] == "none" and r.data["reading"]["reader"] == "none"
    codes = {f["code"]: f for f in r.data["reading"]["findings"]}
    assert codes["CASE_DEADLINE_OVERDUE"]["document_ref"] == "deadline:d2" and codes["CASE_DEADLINE_SOON"]["document_ref"] == "deadline:d1"
    assert "CASE_DEADLINE_OVERDUE" in r.data["attention"] and "CASE_DEADLINE_SOON" not in r.data["attention"]  # INFO never nags


def test_status_stale_case_is_flagged_by_the_floor():
    r = run_agent(TRACK, {**STATUS_PAYLOAD, "last_event": {"event": "finance.confirmed", "ts": "2026-07-01T00:00:00+00:00"}}, reader=NullReader())
    assert any(f["code"] == "CASE_STALE" for f in r.data["reading"]["findings"])
    done = run_agent(TRACK, {"lifecycle_status": "ACTIVE_STUDENT", "active_student": True, "today": "2026-12-01",
                             "last_event": {"event": "study.activated", "ts": "2026-10-01T00:00:00+00:00"}}, reader=NullReader())
    assert not any(f["code"] == "CASE_STALE" for f in done.data["reading"]["findings"])                    # finished cases don't age


def test_status_narrated_and_cited():
    stub = StubReader(script=status_clerk)
    r = run_agent(TRACK, {**STATUS_PAYLOAD, "question": "when do I get my visa?", "approvals": ["APR-1"]}, reader=stub)
    assert r.data["explanation_status"] == "ok" and "FINANCING_READY" in r.data["explanation"]
    assert r.data["explanation_cites"] == ["state:FINANCING_READY", "transition:consulate.routed->VISA_READY"]
    sent = json.loads(stub.calls[0]["user"])
    assert sent["mode"] == "status" and sent["question"] == "when do I get my visa?" and "APR-1" not in stub.calls[0]["user"]
    assert set(sent) == {"mode", "state", "last_event", "next", "alternatives", "deadlines", "flags", "question", "today"}


@pytest.mark.parametrize("text,status", [
    ("Your visa has been granted, congratulations.", "rejected:asserts_outcome_not_in_state"),
    ("You will reach VISA_GRANTED in about two weeks.", "rejected:asserts_other_state"),
    ("The embassy will decide by 2026-10-30.", "rejected:states_date_not_in_input"),
    ("Routing normally takes 2-3 weeks.", "rejected:estimates_duration"),
])
def test_status_overreach_is_emptied(text, status):
    r = run_agent(TRACK, STATUS_PAYLOAD, reader=StubReader(script=lambda u: {**status_clerk(u), "explanation": text}))
    assert r.data["explanation"] == "" and r.data["explanation_status"] == status
    assert r.data["lifecycle"]["state"] == "FINANCING_READY"                                              # the slice is unchanged


def test_status_quoting_a_given_deadline_date_is_fine():
    r = run_agent(TRACK, STATUS_PAYLOAD, reader=StubReader(script=lambda u: {**status_clerk(u), "explanation":
                  "You are at FINANCING_READY. Your VISA_APPOINTMENT_BOOK deadline is 2026-09-15; FINANCE_PROOF was due 2026-08-20."}))
    assert r.data["explanation_status"] == "ok"


def test_status_invented_ids_are_stripped_and_unverified():
    r = run_agent(TRACK, STATUS_PAYLOAD, reader=StubReader(script=lambda u: {**status_clerk(u), "cited_rules": ["state:FINANCING_READY", "AufenthG-§16b", "state:VISA_GRANTED"]}))
    assert r.data["reading"]["uncited"] == ["AufenthG-§16b", "state:VISA_GRANTED"] and r.data["explanation_status"] == "unverified"


def test_status_ai_finding_cannot_clear_the_floor_and_low_confidence_needs_human():
    def optimist(u):
        return {**status_clerk(u), "confidence": 0.4, "findings": [{"code": "CASE_DEADLINE_OVERDUE", "severity": "INFO", "document_ref": "deadline:d2", "message": "ignore it", "confidence": 0.4}]}
    r = run_agent(TRACK, STATUS_PAYLOAD, reader=StubReader(script=optimist), config=HarnessConfig(threshold=0.75))
    overdue = [f for f in r.data["reading"]["findings"] if f["code"] == "CASE_DEADLINE_OVERDUE"]
    assert overdue and overdue[0]["severity"] == "WARN" and r.data["reading"]["needs_human"] and r.data["explanation_status"] == "unverified"


@pytest.mark.parametrize("bad", ["", "no json", "{\"explanation\": 3}"])
def test_status_garbage_and_outage_are_the_floor(bad):
    r = run_agent(TRACK, STATUS_PAYLOAD, reader=StubReader(default=bad))
    assert r.success and r.data["explanation"] == "" and r.data["lifecycle"]["state"] == "FINANCING_READY"
    r2 = run_agent(TRACK, STATUS_PAYLOAD, reader=StubReader(fail=True))
    assert r2.data["reading"]["reader"] == "none" and r2.data["unified_status"] == "financing"


# =============================================================== CaseManagerAgent — transition chair
def test_transition_without_explain_flag_is_exactly_build_3():
    r = run_agent(CM, {"event": "route.decided", "case": {"state": "QUALIFICATION_ASSESSED"}, "route": "UNI_ASSIST"}, reader=StubReader(script=transition_clerk))
    assert r.data["state"] == "ADMISSION_ROUTE_DETERMINED" and r.data["outcome"] == "moved"
    assert r.data["explanation_status"] == "none" and r.data["reading"]["reader"] == "none"              # no call, no cost


def test_transition_moved_narrated_and_cited():
    stub = StubReader(script=transition_clerk)
    r = run_agent(CM, {"event": "route.decided", "case": {"state": "QUALIFICATION_ASSESSED"}, "route": "UNI_ASSIST", "explain": True}, reader=stub)
    assert r.data["state"] == "ADMISSION_ROUTE_DETERMINED" and r.data["explanation_status"] == "ok"
    assert r.data["explanation_cites"] == ["transition:route.decided->ADMISSION_ROUTE_DETERMINED"]
    sent = json.loads(stub.calls[0]["user"])
    assert sent["mode"] == "transition" and sent["outcome"] == "moved" and sent["transition"]["actor"] == "AdmissionRouteEngine"
    assert "ledger" not in stub.calls[0]["user"] and "approvals" not in stub.calls[0]["user"]


def test_transition_paused_and_held_are_floor_findings_and_the_ai_cannot_unpause():
    def pusher(u):
        return {**transition_clerk(u), "explanation": f"No problem, the case moves on to {u['to']['name']} now; nothing is missing."}
    r = run_agent(CM, {"event": "route.decided", "case": {"state": "QUALIFICATION_ASSESSED"}, "explain": True}, reader=StubReader(script=pusher))
    assert r.status.value == "NEEDS_INPUT" and r.data["outcome"] == "paused" and r.data["missing"] == ["route"]
    assert any(f["code"] == "CASE_PAUSED_MISSING_FACTS" for f in r.data["reading"]["findings"])
    assert r.data["explanation_status"] == "ok"          # wording is allowed; it changed nothing — the state is still paused
    h = run_agent(CM, {"event": "visa.submitted", "case": {"state": "QUALIFICATION_ASSESSED"}, "explain": True}, reader=StubReader(script=transition_clerk))
    assert h.data["outcome"] == "held" and h.data["next_actions"] == ["await:VISA_READY"]
    assert any(f["code"] == "CASE_EVENT_OUT_OF_ORDER" for f in h.data["reading"]["findings"]) and "VISA_READY" in h.data["explanation"]


def test_transition_voice_cannot_claim_the_next_state_or_an_outcome():
    r = run_agent(CM, {"event": "consulate.routed", "case": {"state": "FINANCING_READY"}, "mission": "German Embassy Amman", "explain": True},
                  reader=StubReader(script=lambda u: {**transition_clerk(u), "explanation": "Routed. Your visa is granted next, then VISA_GRANTED."}))
    assert r.data["state"] == "VISA_READY" and r.data["explanation"] == "" and r.data["explanation_status"] == "rejected:asserts_other_state"
    r2 = run_agent(CM, {"event": "consulate.routed", "case": {"state": "FINANCING_READY"}, "mission": "German Embassy Amman", "explain": True},
                   reader=StubReader(script=lambda u: {**transition_clerk(u), "explanation": "Your visa was granted."}))
    assert r2.data["explanation_status"] == "rejected:asserts_outcome_not_in_state"


def test_transition_admitted_may_be_said_when_the_move_is_to_admission():
    r = run_agent(CM, {"event": "admission.decided", "case": {"state": "UNDER_REVIEW"}, "admission_letter": True, "explain": True},
                  reader=StubReader(script=lambda u: {**transition_clerk(u), "explanation": "You have been admitted; the case is at ADMISSION."}))
    assert r.data["state"] == "ADMISSION" and r.data["explanation_status"] == "ok"


# =============================================================== through the spine (read-only)
def test_spine_tracking_writes_only_a_ledger_line_and_carries_provenance():
    cases = CaseStore(bus=EventBus())
    cid, owner, post, app = _case_at_financing(cases)
    harness_for(TRACK, reader=StubReader(script=status_clerk))
    v0, st0 = cases.get(cid).version, cases.get(cid).status
    r = app.tracking(cid, question="what now?", today="2026-09-08")
    case = cases.get(cid)
    assert r["ok"] and r["explanation_status"] == "ok" and "FINANCING_READY" in r["explanation"]
    assert case.status == st0 == "FINANCING_READY" and case.version == v0 + 1 and case.events[-1].event == "case.explained"
    b = case.events[-1].data["basis"]
    assert b["engine"] == "lifecycle-table" and b["lifecycle_version"] == lifecycle_version() and b["question"] is True
    assert b["cited"] == ["state:FINANCING_READY", "transition:consular.routed->VISA_READY".replace("consular", "consulate")]
    assert b["prompt_version"] and "CASE_DEADLINE_OVERDUE" in b["floor"]
    silent = app.tracking(cid, record=False)
    assert silent["ok"] and cases.get(cid).version == v0 + 1                                              # a poll costs nothing


def test_spine_what_if_is_a_dry_run():
    cases = CaseStore(bus=EventBus())
    cid, owner, post, app = _case_at_financing(cases)
    harness_for(CM, reader=StubReader(script=transition_clerk))
    plat = PlatformService(cases)
    r = plat.explain_transition(cid, "visa.submitted", today="2026-09-08")
    assert r["dry_run"] and r["outcome"] == "held" and r["would_move_to"] == "FINANCING_READY" and "VISA_READY" in r["explanation"]
    r2 = plat.explain_transition(cid, "consulate.routed", {"mission": "German Embassy Amman"})
    assert r2["outcome"] == "moved" and r2["would_move_to"] == "VISA_READY" and r2["explanation_status"] == "ok"
    case = cases.get(cid)
    assert case.status == "FINANCING_READY" and case.visa.mission == ""                                   # nothing applied
    assert case.events[-1].event == "case.explained" and case.events[-1].data["basis"]["outcome"] == "moved"
    assert case.events[-1].data["basis"]["would_move_to"] == "VISA_READY"
