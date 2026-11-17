"""Build 5.1 — agents may ask each other, through the dispatcher, on a leash.

Allow-listed edges (agent_graph.json), never Payment/Privacy, depth 3, fan-out 8, no cycles, storeless + silent
sub-calls, the whole tree in the root event's basis. A refused call is NEEDS_INPUT, never an exception.
"""
from __future__ import annotations

import json

import pytest

from nansen.agents import REGISTRY
from nansen.core import policy
from nansen.core.base import AgentContext, BaseAgent
from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.core.dispatch import Dispatcher, graph, may_call
from nansen.core.policy import policy_versions
from nansen.harness import NullReader, harness_for
from nansen.services.application import ApplicationService
from nansen.services.eligibility import EligibilityService

CERT = {"country": "Syria", "title": "General Secondary Education Certificate", "stream": "scientific", "year": 2025, "grade_percent": 82}
PROG = {"programme_id": "tu-berlin-bsc-cs", "university": "TU Berlin", "field_of_study": "Computer Science", "language": "ENGLISH",
        "application_route": "UNI_ASSIST", "deadline": "2026-07-15", "vpd_required": True}


def root(name, payload):
    ctx = AgentContext(user_id="u", application_id="a", payload=payload)
    ctx.dispatcher = Dispatcher(REGISTRY, ctx, name)
    ctx.depth = 0
    return REGISTRY[name]().run(ctx), ctx


@pytest.fixture(autouse=True)
def _reset():
    yield
    policy.clear_overrides()


def test_graph_is_versioned_data_and_every_agent_is_a_node():
    g = graph()
    assert g["version"] and set(g["edges"]) == set(REGISTRY), set(REGISTRY) ^ set(g["edges"])
    assert all(c in REGISTRY for cs in g["edges"].values() for c in cs)
    assert g["never_callees"] == ["PaymentAgent", "PrivacyGDPRAgent"]
    assert may_call("VisaAgent", "ConsularRoutingAgent") == (True, "")
    assert may_call("QualificationAgent", "AdmissionRouteAgent")[0] is False          # no edge
    assert may_call("EnrolmentAgent", "PaymentAgent")[0] is False                     # never-callee beats the documented edge
    assert may_call("UniAssistAgent", "PaymentAgent")[0] is False
    assert policy_versions()["agent_graph"] == g["version"]                            # 10th versioned policy file


def test_refusals_are_results_not_exceptions():
    class Rogue(BaseAgent):
        name = "QualificationAgent"

        def handle(self, ctx):
            a = ctx.ask("PaymentAgent", {"purpose": "VISA_FEE"})
            b = ctx.ask("AdmissionRouteAgent", {"hzb_category": "DIRECT_HZB"})
            c = ctx.ask("NoSuchAgent", {})
            return self.ok("rogue", data={"a": a, "b": b, "c": c})

    ctx = AgentContext(user_id="u", application_id="a", payload={})
    ctx.dispatcher = Dispatcher(REGISTRY, ctx, "QualificationAgent"); ctx.depth = 0
    r = Rogue().run(ctx)
    assert r.success
    for k, why in (("a", "never callable"), ("b", "not in agent_graph"), ("c", "not in agent_graph")):
        sub = r.data[k]
        assert not sub.success and sub.status.value == "NEEDS_INPUT" and why in sub.data["refused"], (k, sub.data)
    assert all(e["status"] == "REFUSED" for e in ctx.dispatcher.trace) and r.data["calls"]["refused"] == 3 and r.data["calls"]["calls"] == 0
    # no dispatcher at all (bare context): refused the same way — an agent's floor must work alone
    bare = Rogue().run(AgentContext(user_id="u", application_id="a", payload={}))
    assert bare.data["b"].data["refused"] == "no dispatcher" and "calls" not in bare.data


def test_depth_cycle_and_fanout_limits():
    class Deep(BaseAgent):
        name = "VisaAgent"

        def handle(self, ctx):
            return self.ok("d", data={"m": ctx.ask("ConsularRoutingAgent", {"residence_country": "Syria", "nationality": "Syrian"})})

    ctx = AgentContext(user_id="u", application_id="a", payload={}); ctx.dispatcher = Dispatcher(REGISTRY, ctx, "VisaAgent"); ctx.depth = 0
    assert Deep().run(ctx).data["m"].data.get("mission")
    ctx = AgentContext(user_id="u", application_id="a", payload={}); ctx.dispatcher = Dispatcher(REGISTRY, ctx, "VisaAgent"); ctx.depth = 3
    assert "exceeds max_depth" in Deep().run(ctx).data["m"].data["refused"]
    ctx = AgentContext(user_id="u", application_id="a", payload={}); ctx.dispatcher = Dispatcher(REGISTRY, ctx, "VisaAgent"); ctx.depth = 0
    ctx.chain = ("ConsularRoutingAgent", "VisaAgent")
    assert Deep().run(ctx).data["m"].data["refused"].startswith("cycle:")

    class Fan(BaseAgent):
        name = "VisaAgent"

        def handle(self, ctx):
            outs = [ctx.ask("ConsularRoutingAgent", {"residence_country": "Syria", "nationality": "Syrian"}) for _ in range(12)]
            return self.ok("f", data={"ok": sum(1 for o in outs if o.success), "refused": sum(1 for o in outs if not o.success)})

    ctx = AgentContext(user_id="u", application_id="a", payload={}); ctx.dispatcher = Dispatcher(REGISTRY, ctx, "VisaAgent"); ctx.depth = 0
    r = Fan().run(ctx)
    assert r.data["ok"] == graph()["limits"]["max_calls_per_root"] == 8 and r.data["refused"] == 4
    # limits are data
    g = json.loads(json.dumps(graph())); g["limits"]["max_depth"] = 0; g["version"] = "test"
    policy.set_override("agent_graph", g)
    ctx = AgentContext(user_id="u", application_id="a", payload={}); ctx.dispatcher = Dispatcher(REGISTRY, ctx, "VisaAgent"); ctx.depth = 0
    assert "exceeds max_depth 0" in Deep().run(ctx).data["m"].data["refused"]


def test_deadline_manager_asks_instead_of_guessing_the_route():
    r, ctx = root("DeadlineManagerAgent", {"programme": PROG, "certificate": CERT, "profile": {"education_country": "Syria"}})
    assert r.success and r.data["asked"]["route"] == "STUDIENKOLLEG" and r.data["asked"]["hzb_category"] == "STUDIENKOLLEG"
    assert r.data["asked"]["final_deadline"] == "2026-07-15"                        # taken from the programme row, visibly
    assert [(e["callee"], e["status"], e["depth"]) for e in r.data["calls"]["trace"]] == [("QualificationAgent", "OK", 1), ("AdmissionRouteAgent", "OK", 1)]
    assert "STUDIENKOLLEG" in r.summary
    # explicit route → no calls at all (the caller's word is final)
    r2, _ = root("DeadlineManagerAgent", {"final_deadline": "2026-07-15", "route": "DIRECT", "programme": PROG, "certificate": CERT})
    assert "calls" not in r2.data and "DIRECT" in r2.summary
    # legacy pin unchanged: old-style payload, old-style answer
    r3, _ = root("DeadlineManagerAgent", {"final_deadline": "2026-07-15"})
    assert "UNI_ASSIST" in r3.summary and "asked" not in r3.data


def test_visa_asks_mission_and_funding_and_stops_on_insufficient():
    r, _ = root("VisaAgent", {"admission": True, "residence_country": "Syria", "nationality": "Syrian", "amount_provided": 5000, "action": "book", "today": "2026-08-01"})
    assert not r.success and r.status.value == "NEEDS_INPUT" and r.data["asked"]["finance_status"] == "INSUFFICIENT"
    assert "FinanceAgent" in r.summary and r.data["asked"]["mission"]
    assert [e["callee"] for e in r.data["calls"]["trace"]] == ["ConsularRoutingAgent", "FinanceAgent"]
    r2, _ = root("VisaAgent", {"admission": True, "residence_country": "Syria", "nationality": "Syrian", "amount_provided": 12000, "action": "book", "today": "2026-08-01"})
    assert r2.success and r2.data.get("mission")
    # legacy path: caller passes finance_proof + mission → nothing asked
    r3, _ = root("VisaAgent", {"admission": True, "finance_proof": True, "mission": "Beirut", "action": "book", "today": "2026-08-01"})
    assert r3.success and "calls" not in r3.data


def test_enrolment_asks_insurance_before_claiming_m10_missing_and_never_payment():
    r, _ = root("EnrolmentAgent", {"admission_letter": True, "semester_fee_paid": True, "insurance_policy": {"insurance_type": "TRAVEL"}})
    assert r.status.value == "FAILED_BLOCKED" and r.data["asked"]["insurance_findings"] == ["INSURANCE_TYPE_NOT_ACCEPTED"]
    r2, _ = root("EnrolmentAgent", {"admission_letter": True, "semester_fee_paid": True, "insurance_policy": {"insurance_type": "STATUTORY"}})
    assert r2.status.value == "NEEDS_INPUT" and r2.data["missing"] == ["m10_receipt"]
    # money is never asked for: a fee is a fact the SERVICE establishes behind an approval
    assert "PaymentAgent" not in [e["callee"] for e in r2.data["calls"]["trace"]]
    r3, _ = root("EnrolmentAgent", {"admission_letter": True, "semester_fee_paid": True, "m10_receipt": "M10-1"})
    assert r3.success and "calls" not in r3.data


def test_outreach_asks_for_hzb_category_when_given_a_certificate():
    r, _ = root("OutreachAgent", {"action": "questions", "kind": "ADMISSIONS_OFFICE", "programme": PROG, "certificate": CERT, "profile": {"full_name": "Layal Haddad", "nationality": "Syrian"}})
    assert "STUDIENKOLLEG" in r.data["questions"][0] and "[hzb_category]" not in r.data["questions"][0]
    assert r.data["calls"]["trace"][0]["callee"] == "QualificationAgent"
    r2, _ = root("OutreachAgent", {"action": "questions", "kind": "ADMISSIONS_OFFICE", "programme": PROG, "profile": {"full_name": "Layal Haddad"}})
    assert "[hzb_category]" in r2.data["questions"][0] and "calls" not in r2.data          # nothing to ask with → visible placeholder


def test_sub_calls_are_silent_and_the_root_event_carries_the_tree():
    cases = CaseStore(bus=EventBus())
    c = cases.create(student={"full_name": "Layal Haddad", "nationality": "Syrian", "residence_country": "Syria", "education_country": "Syria", "gpa_percent": 82})
    cid = c.case_id
    el, app = EligibilityService(cases), ApplicationService(cases)
    el.assess(cid, CERT)
    el.discover(cid, field="Computer Science")
    el.select(cid, "tu-berlin-bsc-cs")
    assert cases.get(cid).route.route == ""                     # route never classified on this case
    n_events = len(cases.get(cid).events)
    out = app.cascade(cid, "2026-07-15")
    assert out["ok"] and len(out["deadlines"]) == 8
    case = cases.get(cid)
    assert len(case.events) == n_events + 1 and case.events[-1].event == "deadlines.cascaded"      # ONE event: the root's
    calls = case.events[-1].data["basis"]["calls"]
    assert calls["n"] == 1 and calls["tree"][0]["callee"] == "AdmissionRouteAgent" and calls["tree"][0]["status"] == "OK" and calls["graph_version"] == graph()["version"]
    assert case.route.route == ""                                # the sub-call computed a route; it did NOT write one
    assert "route" not in case.events[-1].data.get("patch", {}) if "patch" in case.events[-1].data else True
    # once the case HAS a route, the cascade uses it and asks nobody
    el.classify(cid)
    el.confirm_route(cid, lambda ap: f"student:{cases.get(cid).student.student_id}")
    assert cases.get(cid).route.route
    out2 = app.cascade(cid, "2026-07-15", stage="post_admission")
    assert out2["ok"] and "calls" not in cases.get(cid).events[-1].data["basis"]
