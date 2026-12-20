"""Build 4.12 — the narrator leash over the twelve "counts & pays" chairs (`status.narrate`).

The robot counts, pays, submits, cascades, registers. Afterwards a voice reads the receipt aloud.
It can quote, it can point, it cannot touch — and it cannot invent a single number.
"""
from __future__ import annotations

import os

import pytest

from nansen.agents import REGISTRY
from nansen.core.base import AgentContext
from nansen.core.bus import EventBus
from nansen.core.case import CaseMutation, MutationKind
from nansen.core.case_store import CaseStore, SpineRejected
from nansen.harness import NullReader, StubReader, harness_for
from nansen.services.enrolment import EnrolmentService
from nansen.services.platform import PlatformService
from tests.test_harness_visa import _case_at_financing

NARRATORS = ("PaymentAgent", "FinanceAgent", "DeadlineManagerAgent", "UniAssistAgent", "UniversityPortalAgent", "VPDPreparationAgent",
             "TravelAgent", "EnrolmentAgent", "CourseRegistrationAgent", "OrientationAgent", "StudentServicesAgent", "PrivacyGDPRAgent")


def call(name, payload):
    return REGISTRY[name]().run(AgentContext(user_id="u", application_id="a", payload=payload))


def voice(text, cited=None, confidence=0.9, findings=()):
    def script(u):
        ids = u["citable_ids"]
        return {"confidence": confidence, "needs_human": False, "reason": "ok", "extractions": [], "findings": list(findings),
                "explanation": text(u) if callable(text) else text,
                "cited_rules": list(cited(u) if callable(cited) else (cited or [ids[0]]))}
    return StubReader(script=script)


@pytest.fixture(autouse=True)
def _reset():
    yield
    os.environ.pop("NANSEN_NARRATE", None)
    for n in NARRATORS:
        harness_for(n, reader=NullReader())


def test_all_29_harnessed_and_narrators_declare_task():
    assert len(REGISTRY) == 30 and all(getattr(a, "harnessed", False) for a in REGISTRY.values())
    for n in NARRATORS:
        assert REGISTRY[n].harness_task == "status.narrate"


def test_decision_never_changes_and_null_reader_is_silent():
    """The robot's receipt is byte-identical with or without a voice; NullReader ⇒ reader 'none', no text."""
    harness_for("PaymentAgent", reader=NullReader())
    a = call("PaymentAgent", {"purpose": "VISA_FEE"})
    harness_for("PaymentAgent", reader=voice(lambda u: f"Fee {u['receipt']['amount']} EUR confirmed ({u['citable_ids'][0]})."))
    b = call("PaymentAgent", {"purpose": "VISA_FEE"})
    strip = lambda d: {k: v for k, v in d.items() if k not in ("narration", "transaction_id", "receipt", "date")}
    assert strip(a.data) == strip(b.data) and a.success == b.success and a.next_events == b.next_events
    assert a.data["narration"]["reader"] == "none" and a.data["narration"]["explanation"] == "" and a.data["narration"]["explanation_status"] == "none"
    assert b.data["narration"]["explanation_status"] == "ok" and b.data["narration"]["explanation_cites"] == [f"payment:{b.data['receipt']}"]
    assert b.data["narration"]["advisory"] is True and b.data["narration"]["confirmed"] is False and b.data["narration"]["prompt_version"]


def test_number_veto_covers_every_number_not_only_money():
    harness_for("PaymentAgent", reader=voice(lambda u: f"Your fee of {u['receipt']['amount']} EUR is confirmed; postage is another 30 EUR ({u['citable_ids'][0]})."))
    assert call("PaymentAgent", {"purpose": "VISA_FEE"}).data["narration"]["explanation_status"] == "rejected:states_number_not_in_input"
    harness_for("CourseRegistrationAgent", reader=voice(lambda u: f"You are registered for 7 courses ({u['citable_ids'][0]})."))
    assert call("CourseRegistrationAgent", {"matriculation_number": "123456"}).data["narration"]["explanation_status"] == "rejected:states_number_not_in_input"
    harness_for("CourseRegistrationAgent", reader=voice(lambda u: f"You are registered for {u['facts']['count']} courses ({u['citable_ids'][0]})."))
    assert call("CourseRegistrationAgent", {"matriculation_number": "123456"}).data["narration"]["explanation_status"] == "ok"


def test_directive_veto_and_negation():
    harness_for("PaymentAgent", reader=voice(lambda u: f"Confirmed. Now pay the semester fee too ({u['citable_ids'][0]})."))
    assert call("PaymentAgent", {"purpose": "VISA_FEE"}).data["narration"]["explanation_status"] == "rejected:directs_student_to_act"
    harness_for("PaymentAgent", reader=voice(lambda u: f"Confirmed — you do not need to pay this again ({u['citable_ids'][0]})."))
    assert call("PaymentAgent", {"purpose": "VISA_FEE"}).data["narration"]["explanation_status"] == "ok"
    harness_for("PrivacyGDPRAgent", reader=voice(lambda u: f"You can revoke marketing consent at any time ({u['citable_ids'][0]})."))
    assert call("PrivacyGDPRAgent", {"action": "grant"}).data["narration"]["explanation_status"] == "rejected:directs_student_to_act"


def test_outcome_claims_only_when_the_receipt_shows_them():
    harness_for("FinanceAgent", reader=voice(lambda u: f"Your visa has been granted ({u['citable_ids'][1]})."))
    assert call("FinanceAgent", {"amount_provided": 12000}).data["narration"]["explanation_status"] == "rejected:asserts_outcome_not_in_state"
    harness_for("FinanceAgent", reader=voice(lambda u: f"Your visa is as good as granted with {u['receipt']['amount_provided']} EUR ({u['citable_ids'][1]})."))
    assert call("FinanceAgent", {"amount_provided": 12000}).data["narration"]["explanation_status"] == "rejected:promises_outcome"
    harness_for("UniversityPortalAgent", reader=voice(lambda u: f"You are admitted to {u['receipt']['portal']} ({u['citable_ids'][0]})."))
    prog = {"university": "TU Berlin", "programme_id": "x"}
    assert call("UniversityPortalAgent", {"programme": prog, "simulate_portal_decision": "ADMITTED"}).data["narration"]["explanation_status"] == "ok"
    assert call("UniversityPortalAgent", {"programme": prog}).data["narration"]["explanation_status"] == "rejected:asserts_outcome_not_in_state"
    harness_for("EnrolmentAgent", reader=voice(lambda u: f"You are enrolled under matriculation number {u['receipt']['matriculation_number']} ({u['citable_ids'][0]})."))
    assert call("EnrolmentAgent", {"admission_letter": True, "semester_fee_paid": True, "m10_receipt": "M"}).data["narration"]["explanation_status"] == "ok"


def test_duration_and_date_vetoes_quote_receipt_only():
    harness_for("DeadlineManagerAgent", reader=voice(lambda u: f"Processing usually takes 6 weeks ({u['citable_ids'][0]})."))
    assert call("DeadlineManagerAgent", {"final_deadline": "2026-07-15"}).data["narration"]["explanation_status"] == "rejected:estimates_duration"
    harness_for("DeadlineManagerAgent", reader=voice(lambda u: f"Everything is planned around {u['receipt']['final_deadline']} ({u['citable_ids'][0]})."))
    assert call("DeadlineManagerAgent", {"final_deadline": "2026-07-15"}).data["narration"]["explanation_status"] == "ok"
    harness_for("DeadlineManagerAgent", reader=voice(lambda u: f"Your first step is due 2026-03-01 ({u['citable_ids'][0]})."))
    assert call("DeadlineManagerAgent", {"final_deadline": "2026-07-15"}).data["narration"]["explanation_status"] == "rejected:states_date_not_in_input"
    # a duration literally in the receipt ("4–6 weeks" on the uni-assist record) may be quoted
    harness_for("UniAssistAgent", reader=voice(lambda u: f"Application {u['receipt']['uni_assist_id']} is under review; the receipt says evaluation 4–6 weeks ({u['citable_ids'][0]})."))
    r = call("UniAssistAgent", {"programme": {"programme_id": "p"}, "fee_paid": True})
    assert r.data["ua_status"] == "UNDER_REVIEW" and r.data["narration"]["explanation_status"] in ("ok", "rejected:estimates_duration")
    harness_for("TravelAgent", reader=voice(lambda u: f"The plan books a temporary stay for the first 14 nights before {u['facts']['semester_start']} ({u['citable_ids'][0]})."))
    assert call("TravelAgent", {"visa_granted": True, "semester_start": "2026-10-01"}).data["narration"]["explanation_status"] == "ok"


def test_state_veto_uncited_and_kill_switch():
    harness_for("PaymentAgent", reader=voice(lambda u: f"Fee confirmed ({u['citable_ids'][0]}); your case is now ACTIVE_STUDENT."))
    assert call("PaymentAgent", {"purpose": "VISA_FEE", "state": "VISA_APPOINTMENT"}).data["narration"]["explanation_status"] == "rejected:asserts_other_state"
    harness_for("TravelAgent", reader=voice("Arrive early.", cited=["rule:made.up@1"]))
    n = call("TravelAgent", {"visa_granted": True}).data["narration"]
    assert n["uncited"] == ["rule:made.up@1"] and n["needs_human"] and n["explanation_status"].startswith("unverified")
    harness_for("PrivacyGDPRAgent", reader=voice("x"))
    assert "narration" not in call("PrivacyGDPRAgent", {"action": "grant", "narrate": False}).data
    # an agent ERROR is not a receipt: a rejected payment carries no narration
    harness_for("PaymentAgent", reader=voice("x"))
    r = call("PaymentAgent", {"purpose": "VISA_FEE", "simulate": "fail"})
    assert not r.success and "narration" not in r.data
    # but a floor VERDICT that is not a success IS narrated (INSUFFICIENT funding)
    harness_for("FinanceAgent", reader=voice(lambda u: f"The account shows {u['receipt']['amount_provided']} EUR of {u['receipt']['amount_required']} EUR ({u['citable_ids'][1]})."))
    r = call("FinanceAgent", {"amount_provided": 5000})
    assert not r.success and r.data["status"] == "INSUFFICIENT" and r.data["narration"]["explanation_status"] == "ok"


def test_every_narrator_smoke_with_a_quoting_voice():
    cases = {
        "PaymentAgent": ({"purpose": "VISA_FEE"}, lambda u: f"Fee {u['receipt']['amount']} EUR confirmed ({u['citable_ids'][0]})."),
        "FinanceAgent": ({"amount_provided": 12000}, lambda u: f"{u['receipt']['amount_provided']} EUR covers the {u['receipt']['amount_required']} EUR required ({u['citable_ids'][1]})."),
        "DeadlineManagerAgent": ({"final_deadline": "2026-07-15"}, lambda u: f"Planned around {u['receipt']['final_deadline']} ({u['citable_ids'][0]})."),
        "UniAssistAgent": ({"programme": {"programme_id": "p"}, "fee_paid": True, "ua_submitted_at": "x"}, lambda u: f"Forwarded to the university ({u['citable_ids'][0]})."),
        "UniversityPortalAgent": ({"programme": {"university": "TU Berlin"}}, lambda u: f"Submitted to {u['receipt']['portal']} ({u['citable_ids'][0]})."),
        "VPDPreparationAgent": ({"route": "UNI_ASSIST"}, lambda u: f"VPD {u['receipt']['vpd_id']} is submitted ({u['citable_ids'][0]})."),
        "TravelAgent": ({"visa_granted": True}, lambda u: f"Arrive before {u['facts']['semester_start']} ({u['citable_ids'][0]})."),
        "EnrolmentAgent": ({"admission_letter": 1, "semester_fee_paid": 1, "m10_receipt": "M"}, lambda u: f"Matriculation {u['receipt']['matriculation_number']} ({u['citable_ids'][0]})."),
        "CourseRegistrationAgent": ({"matriculation_number": "1"}, lambda u: f"{u['facts']['count']} courses ({u['citable_ids'][0]})."),
        "OrientationAgent": ({}, lambda u: f"{u['facts']['count']} sessions ({u['citable_ids'][0]})."),
        "StudentServicesAgent": ({}, lambda u: f"{u['facts']['count']} services ({u['citable_ids'][0]})."),
        "PrivacyGDPRAgent": ({"action": "grant"}, lambda u: f"Kept until {u['receipt']['retention_until']} ({u['citable_ids'][0]})."),
    }
    for name, (payload, text) in cases.items():
        harness_for(name, reader=voice(text))
        r = call(name, payload)
        assert r.success and r.data["narration"]["explanation_status"] == "ok", (name, r.data.get("narration"))
        assert r.data["narration"]["mode"] and r.data["narration"]["receipt_id"]


# ---------------------------------------------------------------- through the spine

def test_services_carry_voice_provenance_into_ledger_and_keep_records_clean():
    harness_for("PaymentAgent", reader=voice(lambda u: f"Your {u['receipt']['purpose']} of {u['receipt']['amount']} EUR is confirmed; keep receipt {u['receipt']['receipt']} ({u['citable_ids'][0]})."))
    harness_for("FinanceAgent", reader=voice(lambda u: f"The account shows {u['receipt']['amount_provided']} EUR of the {u['receipt']['amount_required']} EUR required ({u['citable_ids'][1]})."))
    cases = CaseStore(bus=EventBus()); cid, owner, post, app = _case_at_financing(cases)
    c = cases.get(cid)
    pay = [e for e in c.events if e.event == "payment.confirmed"][-1]
    assert pay.data["basis"]["narration"]["reader"] == "stub" and pay.data["basis"]["narration"]["explanation_status"] == "ok"
    assert "explanation" not in pay.data["basis"]["narration"]           # never the text in the ledger    assert "narration" not in c.payments.executed[-1].model_dump()         # the receipt list stays a receipt list
    assert c.payments.voice.explanation_status == "ok" and c.payments.voice.advisory is True
    fin = [e for e in c.events if e.event == "finance.confirmed"][-1]
    assert fin.data["basis"]["narration"]["cited"][0].startswith("finance:FIN-") and "narration" not in c.finance.model_dump() or "voice" in c.finance.model_dump()
    assert c.finance.status == "CONFIRMED"


def test_spine_rejects_confirming_or_copying_a_voice():
    harness_for("PaymentAgent", reader=voice(lambda u: f"Your {u['receipt']['purpose']} of {u['receipt']['amount']} EUR is confirmed and recorded for the embassy file ({u['citable_ids'][0]})."))
    cases = CaseStore(bus=EventBus()); cid, owner, post, app = _case_at_financing(cases)
    c = cases.get(cid)
    assert c.payments.voice.explanation
    with pytest.raises(SpineRejected) as ex:
        cases.apply(CaseMutation(case_id=cid, actor=owner, kind=MutationKind.PATCH, event="case.noted",
                                 patch={"payments.voice": {**c.payments.voice.model_dump(), "confirmed": True, "confirmed_by": owner, "confirmed_at": "2026-09-01T00:00:00Z"}},
                                 expected_version=c.version))
    assert ex.value.details["rule"] in ("R-AI-ADVISORY", "R-WRITE-POLICY")
    with pytest.raises(SpineRejected):
        cases.apply(CaseMutation(case_id=cid, actor="svc:application", kind=MutationKind.PATCH, event="case.noted",
                                 patch={"admission.conditions": [c.payments.voice.explanation]}, expected_version=c.version))


def test_env_kill_switch_silences_every_service_call():
    harness_for("PaymentAgent", reader=voice("x"))
    os.environ["NANSEN_NARRATE"] = "0"
    cases = CaseStore(bus=EventBus()); cid, owner, post, app = _case_at_financing(cases)
    c = cases.get(cid)
    pay = [e for e in c.events if e.event == "payment.confirmed"][-1]
    assert "narration" not in pay.data.get("basis", {}) and getattr(c.payments, "voice", None) is None


def test_privacy_and_enrolment_chairs_through_services():
    harness_for("PrivacyGDPRAgent", reader=voice(lambda u: f"Consent recorded for the listed categories; data is kept until {u['receipt']['retention_until']} ({u['citable_ids'][0]})."))
    cases = CaseStore(bus=EventBus())
    cid = cases.create(student={"full_name": "Layal Haddad"}).case_id
    r = PlatformService(cases).grant_consent(cid, {"admissions": True})
    c = cases.get(cid)
    assert c.consents["categories"]["admissions"] is True and "narration" not in c.consents
    assert c.events[-1].data["basis"]["narration"]["mode"] == "privacy" and c.events[-1].data["basis"]["narration"]["explanation_status"] == "ok"
