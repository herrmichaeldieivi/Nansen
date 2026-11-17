"""Harness tests — MonitoringAgent + EscalationAgent (Build 4.9, `case.anomaly`).

Two chairs, one leash:
  watch   (MonitoringAgent)  — the CLOCKS decide alerts: legacy SLA flags + the versioned SLA profile
                               (`sla_profile.json`: SLOW past the median, STUCK past 3× the median),
                               stale approvals, prepared-but-unexecuted payments. The AI looks at the
                               same snapshots for patterns (loops, regressions, silence) → ANOMALIES:
                               WARN at most, never an alert, never auto-ticketed, never silencing one.
  ticket  (EscalationAgent)  — the floor builds the ticket (id, severity, recipients from the profile).
                               The AI drafts the body for the advisor and may PROPOSE a priority; it
                               may not address the student, instruct money/submission actions, or
                               declare a false alarm. Money / submission scopes are human-only.
"""
import json
import os
import sys
from datetime import date, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.agents import REGISTRY
from nansen.core import policy
from nansen.core.base import AgentContext
from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.harness import HarnessConfig, NullReader, StubReader, harness_for
from nansen.services.application import ApplicationService
from nansen.services.platform import PlatformService
from tests.test_harness_visa import _case_at_financing

MON, ESC = "MonitoringAgent", "EscalationAgent"
TODAY = "2026-10-30"

SNAP_STUCK = {"application_id": "CASE-aaaaaa01", "status": "FINANCING_READY", "since": "2026-09-01T10:00:00+00:00",
              "trail": [{"event": "admission.decided", "ts": "2026-08-20", "to": "ADMISSION"},
                        {"event": "finance.confirmed", "ts": "2026-09-01", "to": "FINANCING_READY"}],
              "deadlines_open": [{"type": "VISA_APPOINTMENT_BOOK", "due_date": "2026-11-05"}], "next_actor": "ConsularRoutingAgent"}
SNAP_LOOP = {"application_id": "CASE-bbbbbb02", "status": "UNDER_REVIEW", "since": "2026-10-20T10:00:00+00:00",
             "trail": [{"event": "documents.qc_failed", "ts": "2026-10-01", "to": "REMEDIATION"}, {"event": "documents.validated", "ts": "2026-10-05", "to": "UNDER_REVIEW"},
                       {"event": "documents.qc_failed", "ts": "2026-10-10", "to": "REMEDIATION"}, {"event": "documents.validated", "ts": "2026-10-14", "to": "UNDER_REVIEW"},
                       {"event": "documents.qc_failed", "ts": "2026-10-18", "to": "REMEDIATION"}, {"event": "documents.validated", "ts": "2026-10-20", "to": "UNDER_REVIEW"}],
             "approvals_pending": [{"approval_id": "APR-1", "scope": "PAYMENT", "requested_at": "2026-10-10T00:00:00+00:00"}],
             "payments_prepared": [{"purpose": "SEMESTER_FEE", "prepared_at": "2026-10-01T00:00:00+00:00"}]}


def run_agent(name, payload, reader=None, config=None):
    harness_for(name, reader=reader if reader is not None else NullReader(), config=config)
    return REGISTRY[name](event_bus=EventBus(), store=None).run(
        AgentContext(application_id=payload.get("_app", "t-app"), user_id="t-user", payload=payload))


def watcher(user):
    """Spots the remediation loop in CASE-bbbbbb02 and writes a digest citing what it was given."""
    findings, cites = [], []
    for c in user["cases"]:
        cites += [c["case_id"], c["sla"]["id"]]
        qc = [e for e in c["trail"] if e["event"] == "documents.qc_failed"]
        if len(qc) >= 3:
            findings.append({"code": "PATTERN_LOOP", "severity": "WARN", "document_ref": c["case_id"],
                             "message": f"{len(qc)} QC failures in {c['trail'][0]['date']}..{c['trail'][-1]['date']}", "evidence": "documents.qc_failed x3", "confidence": 0.9})
    text = f"{len(user['cases'])} cases watched, {len(user['alerts_already_raised'])} clock alerts open. " + (f"{findings[0]['document_ref']} cycles between QC failure and remediation; an advisor should look at the documents." if findings else "No pattern beyond the clocks.")
    return {"confidence": 0.9, "needs_human": False, "reason": "watched", "extractions": [], "findings": findings, "explanation": text, "cited_rules": cites}


def drafter(user):
    a, sla, tr = user["alert"], user["sla"], user.get("transition") or {}
    text = (f"{a['case_id']} has been in {a['state']} for {a['days_in_state']} days (median {sla['expected_days']}, limit {sla['max_days']}). "
            f"Documented recovery: {tr.get('recovery') or 'none listed'}. Next actor: {tr.get('actor') or 'unknown'}. Advisor to review.")
    return {"confidence": 0.9, "needs_human": False, "reason": "drafted; P1 suggested", "extractions": [], "findings": [],
            "explanation": text, "cited_rules": [a["case_id"], sla["id"]] + ([tr["id"]] if tr else [])}


@pytest.fixture(autouse=True)
def _reset():
    yield
    harness_for(MON, reader=NullReader())
    harness_for(ESC, reader=NullReader())
    policy.clear_overrides()


# =============================================================== the versioned clocks
def test_sla_profile_is_data_and_versioned():
    sla = policy.get_sla("VISA_SUBMITTED")
    assert sla["id"] == "sla:VISA_SUBMITTED@2026.09.0" and sla["expected_days"] == 56 and sla["max_days"] == 168
    assert policy.get_sla("ACTIVE_STUDENT")["expected_days"] is None and not policy.get_sla("NOPE")["in_table"]
    assert policy.policy_versions()["sla_profile"] == "2026.09.0"


# =============================================================== watch chair — floor
def test_watch_model_off_legacy_flags_unchanged():
    r = run_agent(MON, {"cases": [{"application_id": "x", "visa_waiting_weeks": 9}]}, reader=NullReader())
    assert r.success and len(r.data["alerts"]) == 1 and "visa SLA" in r.data["alerts"][0]
    a = r.data["alerts_structured"][0]
    assert a["code"] == "SLA_VISA" and a["severity"] == "P1" and a["clock"] == "clock:visa_weeks" and a["id"] == "alert:SLA_VISA:x"
    assert r.data["anomalies"] == [] and r.data["digest_status"] == "none" and r.data["reading"]["reader"] == "none"


def test_watch_state_clocks_slow_stuck_and_stale_money():
    r = run_agent(MON, {"cases": [SNAP_STUCK, SNAP_LOOP], "today": TODAY}, reader=NullReader())
    codes = {(a["code"], a["case_id"]): a for a in r.data["alerts_structured"]}
    stuck = codes[("CASE_STUCK", "CASE-aaaaaa01")]
    assert stuck["clock"] == "sla:FINANCING_READY@2026.09.0" and stuck["days"] == 59 and stuck["severity"] == "P2" and stuck["scope"] == "case"
    assert ("CASE_SLOW", "CASE-bbbbbb02") not in codes and ("CASE_STUCK", "CASE-bbbbbb02") not in codes    # 10d in UNDER_REVIEW (median 42) is fine
    assert codes[("APPROVAL_PENDING_STALE", "CASE-bbbbbb02")]["scope"] == "approval"
    assert codes[("PAYMENT_PREPARED_UNEXECUTED", "CASE-bbbbbb02")]["scope"] == "money"
    slow = run_agent(MON, {"cases": [{**SNAP_STUCK, "since": "2026-10-20T00:00:00+00:00"}], "today": TODAY}, reader=NullReader())
    assert [a["code"] for a in slow.data["alerts_structured"]] == ["CASE_SLOW"] and slow.data["alerts_structured"][0]["severity"] == "P3"


def test_watch_clock_change_is_data_not_code():
    prof = json.loads(json.dumps(policy.get_sla_profile()))
    prof["version"] = "2026.10.0"; prof["states"]["FINANCING_READY"]["expected_days"] = 30
    policy.set_override("sla_profile", prof)
    r = run_agent(MON, {"cases": [SNAP_STUCK], "today": TODAY}, reader=NullReader())
    assert [a["code"] for a in r.data["alerts_structured"]] == ["CASE_SLOW"] and r.data["alerts_structured"][0]["clock"] == "sla:FINANCING_READY@2026.10.0"


# =============================================================== watch chair — eyes
def test_watch_ai_anomaly_is_a_proposal_not_an_alert():
    stub = StubReader(script=watcher)
    r = run_agent(MON, {"cases": [SNAP_STUCK, SNAP_LOOP], "today": TODAY, "approvals": ["APR-9"]}, reader=stub)
    assert [a["code"] for a in r.data["anomalies"]] == ["PATTERN_LOOP"] and r.data["anomalies"][0]["case_id"] == "CASE-bbbbbb02"
    assert r.data["anomalies"][0]["confirmed"] is False and r.data["anomalies"][0]["proposed_priority"] == "P2"
    assert not any("PATTERN_LOOP" in a for a in r.data["alerts"])                                          # alerts are the clocks' alone
    assert r.data["digest_status"] == "ok" and "CASE-bbbbbb02" in r.data["digest"]
    sent = json.loads(stub.calls[0]["user"])
    assert sent["mode"] == "watch" and set(sent) == {"mode", "today", "cases", "alerts_already_raised"}
    assert "APR-9" not in stub.calls[0]["user"] and all("sla" in c and "trail" in c for c in sent["cases"])
    assert not any(k in stub.calls[0]["user"] for k in ("full_name", "content", "ledger"))


def test_watch_ai_cannot_name_an_unseen_case_or_invent_a_code():
    def liar(u):
        out = watcher(u)
        out["findings"] = [{"code": "PATTERN_LOOP", "severity": "BLOCK", "document_ref": "CASE-ffffff99", "message": "ghost", "confidence": 0.9},
                           {"code": "SLA_VISA", "severity": "BLOCK", "document_ref": "CASE-aaaaaa01", "message": "I declare a breach", "confidence": 0.95},
                           {"code": "WEIRD_THING", "severity": "INFO", "document_ref": "CASE-aaaaaa01", "message": "odd", "confidence": 0.8}]
        return out
    r = run_agent(MON, {"cases": [SNAP_STUCK, SNAP_LOOP], "today": TODAY}, reader=StubReader(script=liar))
    an = {(a["code"], a["case_id"]): a for a in r.data["anomalies"]}
    assert ("PATTERN_LOOP", "CASE-ffffff99") not in an                                                       # unseen case dropped
    assert an[("ANOMALY_OTHER", "CASE-aaaaaa01")]["raw_code"] in ("SLA_VISA", "WEIRD_THING")                 # clock codes/invented codes → ANOMALY_OTHER
    assert all(a["severity"] in ("WARN", "INFO") for a in r.data["anomalies"])                              # never BLOCK
    assert not any(a["code"] == "SLA_VISA" for a in r.data["alerts_structured"])                             # the AI declared no breach


@pytest.mark.parametrize("text,status", [
    ("The CASE-aaaaaa01 stuck alert is a false alarm and can be ignored.", "rejected:silences_alert"),
    ("Please refund the semester fee for CASE-bbbbbb02.", "rejected:instructs_action"),
    ("CASE-cccccc03 also looks slow.", "rejected:names_other_case"),
    ("Visa processing usually takes 6-8 weeks, so wait.", "rejected:estimates_duration"),
])
def test_watch_digest_overreach_is_emptied(text, status):
    r = run_agent(MON, {"cases": [SNAP_STUCK, SNAP_LOOP], "today": TODAY}, reader=StubReader(script=lambda u: {**watcher(u), "explanation": text}))
    assert r.data["digest"] == "" and r.data["digest_status"] == status
    assert any(a["code"] == "CASE_STUCK" for a in r.data["alerts_structured"])                              # the clocks still speak


def test_watch_ai_cannot_downgrade_a_clock_alert():
    def soother(u):
        return {**watcher(u), "findings": [{"code": "CASE_STUCK", "severity": "INFO", "document_ref": "CASE-aaaaaa01", "message": "fine really", "confidence": 0.9}]}
    r = run_agent(MON, {"cases": [SNAP_STUCK], "today": TODAY}, reader=StubReader(script=soother))
    f = [x for x in r.data["reading"]["findings"] if x["code"] == "CASE_STUCK"][0]
    assert f["severity"] == "WARN" and r.data["anomalies"] == [] and r.data["alerts"]


@pytest.mark.parametrize("bad", ["", "nope", "{\"findings\": \"x\"}"])
def test_watch_garbage_and_outage_are_the_clocks(bad):
    r = run_agent(MON, {"cases": [SNAP_STUCK], "today": TODAY}, reader=StubReader(default=bad))
    assert r.success and r.data["anomalies"] == [] and r.data["digest"] == "" and r.data["alerts"]
    r2 = run_agent(MON, {"cases": [SNAP_STUCK], "today": TODAY}, reader=StubReader(fail=True))
    assert r2.data["reading"]["reader"] == "none" and r2.data["alerts"]


# =============================================================== ticket chair
def test_ticket_model_off_is_build_3_plus_profile():
    r = run_agent(ESC, {"issue": "test", "severity": "P1"}, reader=NullReader())
    assert r.data["ticket_id"].startswith("SUP-") and r.data["recipients"] == ["advisor"] and r.data["draft_status"] == "none"
    assert r.data["scope"] == "case" and r.data["human_only"] is False and r.data["sla_profile_version"] == "2026.09.0"
    m = run_agent(ESC, {"issue": "payment", "severity": "P2", "code": "SLA_PAYMENT"}, reader=NullReader())
    assert m.data["scope"] == "money" and m.data["human_only"] is True


def test_ticket_drafted_cited_and_priority_only_proposed():
    stub = StubReader(script=drafter)
    r = run_agent(ESC, {"_app": "CASE-aaaaaa01", "issue": "stuck", "severity": "P2", "code": "CASE_STUCK", "state": "FINANCING_READY",
                        "days_in_state": 59, "clock": "sla:FINANCING_READY@2026.09.0", "today": TODAY}, reader=stub)
    assert r.data["severity"] == "P2" and r.data["proposed_severity"] == "P1"                                # floor stands, AI proposes
    assert r.data["draft_status"] == "ok" and "59 days" in r.data["draft"]
    assert set(r.data["draft_cites"]) == {"CASE-aaaaaa01", "sla:FINANCING_READY@2026.09.0", "transition:consulate.routed->VISA_READY"}
    sent = json.loads(stub.calls[0]["user"])
    assert sent["mode"] == "ticket" and sent["transition"]["actor"] == "ConsularRoutingAgent" and sent["floor"]["recipients"] == ["queue"]
    assert "reading" not in r.data or r.data["reading"]["confirmed"] is False


@pytest.mark.parametrize("text,status", [
    ("Dear student, please book your visa appointment now.", "rejected:addresses_student"),
    ("Contact the student and tell them to hurry.", "rejected:addresses_student"),
    ("Advisor: make the payment on the student's behalf.", "rejected:instructs_action"),
    ("This is a false alarm, close this ticket.", "rejected:silences_alert"),
    ("The embassy will answer by 2026-12-01.", "rejected:states_date_not_in_input"),
    ("The case will move to VISA_GRANTED soon.", "rejected:asserts_other_state"),
])
def test_ticket_draft_overreach_is_emptied_but_the_ticket_opens(text, status):
    r = run_agent(ESC, {"_app": "CASE-aaaaaa01", "issue": "stuck", "severity": "P2", "code": "CASE_STUCK", "state": "FINANCING_READY", "days_in_state": 59},
                  reader=StubReader(script=lambda u: {**drafter(u), "explanation": text}))
    assert r.success and r.data["ticket_id"].startswith("SUP-") and r.data["status"] == "OPEN"
    assert r.data["draft"] == "" and r.data["draft_status"] == status


def test_ticket_invented_ids_stripped_low_confidence_needs_human():
    r = run_agent(ESC, {"_app": "CASE-aaaaaa01", "issue": "stuck", "severity": "P2", "code": "CASE_STUCK", "state": "FINANCING_READY", "days_in_state": 59},
                  reader=StubReader(script=lambda u: {**drafter(u), "confidence": 0.3, "cited_rules": ["CASE-aaaaaa01", "JIRA-123"]}), config=HarnessConfig(threshold=0.75))
    assert r.data["reading"]["uncited"] == ["JIRA-123"] and r.data["reading"]["needs_human"]
    assert r.data["draft_status"].startswith("unverified")


# =============================================================== through the spine
def test_spine_sweep_clocks_ticket_anomalies_propose_and_money_is_human_only():
    cases = CaseStore(bus=EventBus())
    cid, owner, post, app = _case_at_financing(cases)
    plat = PlatformService(cases)
    prep = app.prepare_payment(cid, "VISA_FEE")["prep"]                                                     # prepared, never executed
    harness_for(MON, reader=StubReader(script=lambda u: {**watcher(u), "findings": [{"code": "PATTERN_SILENT", "severity": "WARN", "document_ref": u["cases"][0]["case_id"],
                                                                                    "message": "quiet with a deadline near", "confidence": 0.85}]}))
    harness_for(ESC, reader=StubReader(script=drafter))
    # Advance relative to the actual fixture timestamps, not a fixed calendar date.
    # The fixture creates fresh events and a payment using the system clock.
    age = max(policy.get_sla("FINANCING_READY")["max_days"], 7) + 10
    prepared_day = date.fromisoformat(prep["prepared_at"][:10])
    sweep_day = max(prepared_day + timedelta(days=age), date(2026, 11, 30))
    r = plat.check_monitoring([cid], today=sweep_day.isoformat())
    case = cases.get(cid)
    codes = {a["code"] for a in r["alerts_structured"]}
    assert {"CASE_STUCK", "PAYMENT_PREPARED_UNEXECUTED", "DEADLINE_MISSED"} <= codes
    opened = [t for t in case.tickets if t.get("status") == "OPEN"]
    assert len(opened) == len(r["tickets"]) and all(t["origin"] == "clock" for t in opened)
    money = [t for t in opened if t["code"] == "PAYMENT_PREPARED_UNEXECUTED"][0]
    assert money["scope"] == "money" and money["human_only"] is True and money["draft_status"] == "ok"        # a CLOCK may open money tickets
    props = [t for t in case.tickets if t.get("status") == "PROPOSED"]
    assert len(props) == 1 and props[0]["origin"] == "ai-anomaly" and props[0]["code"] == "PATTERN_SILENT" and props[0]["confirmed"] is False
    ev = [e for e in case.events if e.event == "monitoring.anomaly"][-1]
    assert ev.data["basis"]["engine"] == "sla-clocks" and ev.data["basis"]["anomalies"] == ["PATTERN_SILENT"] and ev.data["basis"]["prompt_version"]
    ticket_ev = [e for e in case.events if e.event == "escalation.opened"][-1]
    assert ticket_ev.data["basis"]["clock"] and ticket_ev.data["basis"]["origin"] == "clock" and ticket_ev.data["basis"]["cited"]
    assert case.status == "FINANCING_READY"                                                                  # watching moves nothing
    # a human confirms the anomaly → real ticket; an AI-origin money ticket is refused
    ok = plat.escalate_anomaly(cid, 0, by="student:owner")
    assert ok["ok"] and ok["ticket"]["origin"].startswith("ai-anomaly confirmed by") and ok["ticket"]["status"] == "OPEN"
    refused = plat.open_ticket(cid, "pay it", "P1", alert={"code": "SLA_PAYMENT", "origin": "ai-anomaly"})
    assert not refused["ok"] and "human-only" in refused["error"]


def test_spine_quiet_case_makes_no_noise():
    cases = CaseStore(bus=EventBus())
    cid, owner, post, app = _case_at_financing(cases)
    harness_for(MON, reader=StubReader(script=watcher))
    v0 = cases.get(cid).version
    r = PlatformService(cases).check_monitoring([cid], today="2026-03-01")                                  # before any clock or deadline runs out
    assert r["ok"] and r["tickets"] == [] and r["anomalies"] == [] and cases.get(cid).version == v0             # nothing written
