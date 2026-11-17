"""Build 4.12 demo — the twelve "counts & pays" chairs get a VOICE, never a hand (`status.narrate`).

Payment, Finance, DeadlineManager, UniAssist, UniversityPortal, VPDPreparation, Travel, Enrolment,
CourseRegistration, Orientation, StudentServices, PrivacyGDPR: the robot decides exactly as before; a
narrator then reads the receipt to the student. Every number it says must be on the receipt.
Run:  PYTHONPATH=. python demo/demo_harness_narrate.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.agents import REGISTRY                          # noqa: E402
from nansen.core.base import AgentContext                   # noqa: E402
from nansen.core.bus import EventBus                        # noqa: E402
from nansen.core.case import CaseMutation, MutationKind     # noqa: E402
from nansen.core.case_store import CaseStore, SpineRejected  # noqa: E402
from nansen.harness import NullReader, StubReader, harness_for  # noqa: E402
from nansen.services.platform import PlatformService        # noqa: E402
from tests.test_harness_visa import _case_at_financing      # noqa: E402


def hr(t):
    print("\n" + "=" * 78 + f"\n{t}\n" + "=" * 78)


def voice(text, cited=None):
    return StubReader(script=lambda u: {"confidence": 0.9, "needs_human": False, "reason": "ok", "extractions": [], "findings": [],
                                        "explanation": text(u), "cited_rules": cited(u) if cited else [u["citable_ids"][0]]})


def call(name, payload):
    return REGISTRY[name]().run(AgentContext(user_id="u", application_id="a", payload=payload))


def show(label, r):
    n = r.data.get("narration") or {}
    print(f"  {label:34s} robot={str(r.status.value if hasattr(r.status,'value') else r.status):14s} voice={n.get('explanation_status','-'):40s}")
    if n.get("explanation"):
        print(f"  {'':34s} → “{n['explanation'][:110]}”")


hr("1. Twelve chairs, one leash: the robot's receipt is the only thing the voice may read")
print(f"  harnessed: {sum(1 for a in REGISTRY.values() if getattr(a, 'harnessed', False))}/{len(REGISTRY)}")
harness_for("PaymentAgent", reader=voice(lambda u: f"Your {u['receipt']['purpose']} of {u['receipt']['amount']} EUR is confirmed; keep receipt {u['receipt']['receipt']} for the embassy file ({u['citable_ids'][0]}, {u['citable_ids'][1]})."))
show("Payment — quotes the receipt", call("PaymentAgent", {"purpose": "VISA_FEE", "state": "VISA_APPOINTMENT"}))
harness_for("FinanceAgent", reader=voice(lambda u: f"The account shows {u['receipt']['amount_provided']} EUR of the {u['receipt']['amount_required']} EUR required; the gap is {u['receipt']['gap']} EUR ({u['citable_ids'][1]}).", lambda u: [u["citable_ids"][1]]))
show("Finance — INSUFFICIENT, explained", call("FinanceAgent", {"amount_provided": 5000, "state": "FINANCING"}))
harness_for("DeadlineManagerAgent", reader=voice(lambda u: f"Everything is planned backwards from {u['receipt']['final_deadline']}; the first dated step is the uni-assist submission ({u['citable_ids'][0]})."))
show("DeadlineManager — cascade", call("DeadlineManagerAgent", {"final_deadline": "2026-07-15", "route": "UNI_ASSIST"}))

hr("2. The vetoes — what gets the voice withheld (status recorded, robot receipt untouched)")
harness_for("PaymentAgent", reader=voice(lambda u: f"Your fee of {u['receipt']['amount']} EUR is confirmed; the embassy also charges 30 EUR for postage ({u['citable_ids'][0]})."))
show("Payment — invents a number", call("PaymentAgent", {"purpose": "VISA_FEE"}))
harness_for("PaymentAgent", reader=voice(lambda u: f"Confirmed. Now pay the semester fee too ({u['citable_ids'][0]})."))
show("Payment — tells the student to pay", call("PaymentAgent", {"purpose": "VISA_FEE"}))
harness_for("FinanceAgent", reader=voice(lambda u: f"Your visa is as good as granted with {u['receipt']['amount_provided']} EUR ({u['citable_ids'][1]}).", lambda u: [u["citable_ids"][1]]))
show("Finance — promises a visa", call("FinanceAgent", {"amount_provided": 12000}))
harness_for("UniversityPortalAgent", reader=voice(lambda u: f"You are admitted to {u['receipt']['portal']} ({u['citable_ids'][0]})."))
show("Portal — 'admitted' on a submission", call("UniversityPortalAgent", {"programme": {"university": "TU Berlin", "programme_id": "x"}}))
show("Portal — 'admitted' on a decision", call("UniversityPortalAgent", {"programme": {"university": "TU Berlin", "programme_id": "x"}, "simulate_portal_decision": "ADMITTED"}))
harness_for("DeadlineManagerAgent", reader=voice(lambda u: f"Processing usually takes 6 weeks ({u['citable_ids'][0]})."))
show("Deadlines — estimates a duration", call("DeadlineManagerAgent", {"final_deadline": "2026-07-15"}))
harness_for("PrivacyGDPRAgent", reader=voice(lambda u: f"You can revoke marketing consent at any time ({u['citable_ids'][0]})."))
show("Privacy — directs (revoke)", call("PrivacyGDPRAgent", {"action": "grant"}))
harness_for("TravelAgent", reader=voice(lambda u: "Arrive early.", lambda u: ["rule:made.up@1"]))
r = call("TravelAgent", {"visa_granted": True}); show("Travel — cites an id it was not shown", r)
print(f"  {'':34s} uncited={r.data['narration']['uncited']} needs_human={r.data['narration']['needs_human']}")

hr("3. The rest of the twelve, with an honest voice")
for name, payload, txt in [
    ("UniAssistAgent", {"programme": {"programme_id": "tu-berlin-bsc-cs"}, "fee_paid": True}, lambda u: f"Application {u['receipt']['uni_assist_id']} is under review at uni-assist ({u['citable_ids'][0]})."),
    ("VPDPreparationAgent", {"route": "UNI_ASSIST"}, lambda u: f"Your VPD request {u['receipt']['vpd_id']} is submitted; you will be told when it is issued ({u['citable_ids'][0]})."),
    ("TravelAgent", {"visa_granted": True, "semester_start": "2026-10-01"}, lambda u: f"The plan has you arriving before {u['facts']['semester_start']} with a temporary stay for the first 14 nights ({u['citable_ids'][0]})."),
    ("EnrolmentAgent", {"admission_letter": True, "semester_fee_paid": True, "m10_receipt": "M10-1"}, lambda u: f"You are enrolled: matriculation number {u['receipt']['matriculation_number']} for {u['receipt']['semester']} ({u['citable_ids'][0]})."),
    ("CourseRegistrationAgent", {"matriculation_number": "123456"}, lambda u: f"You are registered for {u['facts']['count']} courses; each has an exam id on the receipt ({u['citable_ids'][0]})."),
    ("OrientationAgent", {"university": "TU Berlin"}, lambda u: f"There are {u['facts']['count']} recommended sessions in the plan ({u['citable_ids'][0]})."),
    ("StudentServicesAgent", {"university": "TU Berlin"}, lambda u: f"{u['facts']['count']} services are linked for you ({u['citable_ids'][0]})."),
    ("PrivacyGDPRAgent", {"action": "grant", "consents": {"marketing": False}}, lambda u: f"Consent is recorded for the listed categories, not for marketing; data is kept until {u['receipt']['retention_until']} ({u['citable_ids'][0]})."),
]:
    harness_for(name, reader=voice(txt)); show(name, call(name, payload))

hr("4. Through the spine: provenance in the ledger, text never on a fact, model down ⇒ silence")
harness_for("PaymentAgent", reader=voice(lambda u: f"Your {u['receipt']['purpose']} of {u['receipt']['amount']} EUR is confirmed; keep receipt {u['receipt']['receipt']} ({u['citable_ids'][0]})."))
harness_for("FinanceAgent", reader=voice(lambda u: f"The account shows {u['receipt']['amount_provided']} EUR of the {u['receipt']['amount_required']} EUR required ({u['citable_ids'][1]}).", lambda u: [u["citable_ids"][1]]))
cases = CaseStore(bus=EventBus()); cid, owner, post, app = _case_at_financing(cases)
c = cases.get(cid)
for e in [e for e in c.events if e.event in ("payment.confirmed", "finance.confirmed")][-2:]:
    b = e.data["basis"]["narration"]
    print(f"  {e.event:18s} basis.narration = reader={b['reader']} status={b['explanation_status']} cited={b['cited']} prompt={b['prompt_version']}")
print(f"  payments.executed[-1] keys: {sorted(c.payments.executed[-1])}  (no narration inside the receipt list)")
print(f"  payments.voice.explanation_status={c.payments.voice['explanation_status']} advisory={c.payments.voice['advisory']} confirmed={c.payments.voice['confirmed']}")
try:
    cases.apply(CaseMutation(case_id=cid, actor=owner, kind=MutationKind.PATCH, event="case.noted",
                             patch={"payments.voice": {**c.payments.voice, "confirmed": True}}, expected_version=c.version))
except SpineRejected as ex:
    print(f"  owner tries to 'confirm' the voice → REJECTED {ex.details['rule']}: {ex.details['violations'][0]}")
harness_for("PrivacyGDPRAgent", reader=NullReader())
PlatformService(cases).grant_consent(cid, {"marketing": False})
print(f"  model down: privacy.consent_updated basis.narration.reader={cases.get(cid).events[-1].data['basis']['narration']['reader']}  consents stored={cases.get(cid).consents['categories']['marketing']}")
print("\ndone.")
