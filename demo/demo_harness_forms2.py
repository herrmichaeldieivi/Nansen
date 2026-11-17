"""Build 4.11 demo — InsuranceAgent (`form.read`, mode insurance) + LanguageAgent (`language.explain`).

Insurance: the clerk reads the insurer's letter; the rulebook says what enrolment accepts; the student confirms.
Language: the ladder decides; the counsellor only says what it means — and may name only accepted certificates.
Run:  PYTHONPATH=. python demo/demo_harness_forms2.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.core.bus import EventBus                      # noqa: E402
from nansen.core.case import CaseMutation, MutationKind    # noqa: E402
from nansen.core.case_store import CaseStore, SpineRejected  # noqa: E402
from nansen.harness import NullReader, StubReader, harness_for  # noqa: E402
from nansen.services.eligibility import EligibilityService  # noqa: E402
from tests.test_harness_visa import _case_at_financing     # noqa: E402


def hr(t):
    print("\n" + "=" * 78 + f"\n{t}\n" + "=" * 78)


cases = CaseStore(bus=EventBus())
cid, owner, post, app = _case_at_financing(cases)
el = EligibilityService(cases)
print(f"case {cid} owner {owner} status {cases.get(cid).status}")

# ---------------------------------------------------------------- language
hr("1. Language — the ladder decides from language_rules.json; the counsellor explains and cites")


def counsellor(u):
    r, ids = u["engine_result"], u["citable_ids"]
    if r["status"] == "READY":
        text = f"You have a {r['test']} certificate, which is on the accepted list for this programme ({ids[-1]}). Attach it to the application; the university checks it when it looks at your file."
    else:
        text = f"Your level is {r['level']} and the programme expects {r['threshold']}: the plan sizes {r['prep_weeks']} weeks of intensive study, and the test should be booked {r['booking_lead_weeks']} weeks before {r['deadline']} ({ids[0]}). Accepted here: TestDaF 4x4 or DSH-2."
    return {"confidence": 0.9, "needs_human": False, "reason": "ok", "extractions": [], "findings": [], "explanation": text, "cited_rules": [ids[-1], ids[0]]}


harness_for("LanguageAgent", reader=StubReader(script=counsellor))
d = el.check_language(cid)["language"]
print("status  :", d["language_status"], "| threshold", d["threshold"], "| rules", d["rules_version"], "| floor cites", d["rules_cited"][:2])
print("voice   :", d["explanation_status"], "—", d["explanation"])
print("basis   :", {k: cases.get(cid).events[-1].data["basis"][k] for k in ("engine", "rules_version", "reader", "explanation_status")})

hr("1b. Same student at A2 — the ladder says PREPARATION_NEEDED (gap 2 × 12 weeks, a planning row, not a promise)")
el.record_language_profile(cid, german_level="A2", german_test=None)
d = el.check_language(cid)["language"]
print("status  :", d["language_status"], "| gap", d["gap_levels"], "levels | plan[0]:", d["prep_plan"][0])
print("voice   :", d["explanation_status"], "—", d["explanation"])

hr("1c. Three counsellors that get muzzled")
for label, text in (("names IELTS for a German-taught programme", "Your German is fine; an IELTS 7.0 would also help."),
                    ("claims the requirement is met", "Good news: the language requirement is met."),
                    ("estimates freely", "Most students need about 4 months.")):
    harness_for("LanguageAgent", reader=StubReader(script=lambda u, t=text: {"confidence": 0.9, "needs_human": False, "reason": "ok", "extractions": [], "findings": [],
                                                                            "explanation": f"{t} ({u['citable_ids'][0]})", "cited_rules": [u["citable_ids"][0]]}))
    d = el.check_language(cid)["language"]
    print(f"  {label:45s} → {d['explanation_status']:38s} status stays {d['language_status']}")
harness_for("LanguageAgent", reader=NullReader())
d = el.check_language(cid)["language"]
print("no model:", d["language_status"], "| reader", d["reading"]["reader"], "| the plan is the floor's:", d["prep_plan"][1][:60], "…")
el.record_language_profile(cid, german_level="B2", german_test="TestDaF 4x4")

# ---------------------------------------------------------------- insurance
hr("2. Insurance — floor first: travel insurance is not accepted for enrolment (§ 5 / § 8 SGB V) → BLOCK, M10 refused")
harness_for("InsuranceAgent", reader=NullReader())
r = post.insurance_review(cid, [], policy={"insurance_type": "TRAVEL", "start_date": "2026-11-01"}, today="2026-09-01")
print("blocking:", r["blocking"], "|", r["review"]["floor_findings"][0]["message"])
print("record  :", post.record_insurance(cid, "TK", "TK-1")["error"][:88], "…")
r = post.insurance_review(cid, [], policy={"insurance_type": "PRIVATE", "exemption_certificate": False}, today="2026-09-01")
print("private :", [f["code"] for f in r["review"]["floor_findings"]])

hr("2b. The real letter — the clerk reads it; proposals are a receipt, not facts")
LETTER = {"ref": "ins-1", "type": "Mitgliedsbescheinigung",
          "content": "Techniker Krankenkasse. Mitgliedsbescheinigung für Layal Haddad, geb. 2002-05-01. Versicherungsnummer A123456789. "
                     "Pflichtversichert als Studentin ab 2026-10-01. Beitrag 125,00 EUR monatlich. Meldung an die Hochschule (SKV) elektronisch, Absendernummer H0000123."}


def ins_clerk(u):
    d = u["documents"][0]; m10 = next(r["id"] for r in u["rules"] if r["key"] == "insurance.m10_notification")
    return {"confidence": 0.88, "needs_human": False, "reason": "read",
            "extractions": [{"ref": d["ref"], "detected_type": "Mitgliedsbescheinigung", "holder_name": "Layal Haddad",
                             "fields": {"insurer": "Techniker Krankenkasse", "insured_name": "Layal Haddad", "policy_number": "A123456789", "insurance_type": "STATUTORY",
                                        "start_date": "2026-10-01", "skv_reference": "H0000123", "monthly_premium": "125,00", "currency": "EUR"}, "confidence": 0.88}],
            "findings": [],
            "explanation": f"The letter confirms statutory student cover with Techniker Krankenkasse from 2026-10-01 at 125 EUR a month ({d['ref']}). The notification to the university is electronic ({m10}); you give the insurer the university's sender number. Check that the start date is not after your arrival.",
            "cited_rules": [d["ref"], m10]}


harness_for("InsuranceAgent", reader=StubReader(script=ins_clerk))
r = post.insurance_review(cid, [LETTER], policy={"ref": "ins-1", "insurance_type": "STATUTORY", "insured_name": "Layal Haddad", "start_date": "2026-10-01"}, today="2026-09-01")
rd = r["review"]["reading"]
print("proposed:", rd["proposed"][0]["fields"]["policy_number"], rd["proposed"][0]["fields"]["skv_reference"], "| confirmed:", rd["confirmed"], "| on case policy_number:", cases.get(cid).insurance.model_dump().get("policy_number"))
print("voice   :", rd["explanation_status"], "cites", rd["explanation_cites"]); print("says    :", rd["explanation"])

hr("2c. Spine guard, then the student signs, then the M10 is recorded")
c = cases.get(cid)
try:
    cases.apply(CaseMutation(case_id=cid, actor="svc:postadmission", kind=MutationKind.PATCH, event="case.noted", patch={"insurance.policy_number": "A123456789"}, expected_version=c.version))
except SpineRejected as e:
    print("REJECTED:", e.details["rule"], "—", e.details["violations"][0]["message"])
ok = post.confirm_form_reading(cid, "insurance", owner, accept={"policy_number": "A123456789", "insurer": "Techniker Krankenkasse", "skv_reference": "H0000123"})
print("owner confirms →", ok["ok"], "| policy_number on case:", cases.get(cid).insurance.model_dump()["policy_number"])
ri = post.record_insurance(cid, "Techniker Krankenkasse", "A123456789")
print("M10     :", ri["m10"], "| basis.insurance_review.confirmed =", cases.get(cid).events[-1].data["basis"]["insurance_review"]["confirmed"])

hr("2d. A pushy clerk — 'pay the first premium now' is withheld; a confident 'different person' blocks")
harness_for("InsuranceAgent", reader=StubReader(script=lambda u: {**ins_clerk(u), "explanation": f"Cover costs 125 EUR; pay the first premium now ({u['documents'][0]['ref']}).",
                                                                  "findings": [{"code": "FORM_NAME_MISMATCH", "severity": "BLOCK", "document_ref": "ins-1", "confidence": 0.96, "message": "letter names Ahmad Haddad"}]}))
r = post.insurance_review(cid, [LETTER], policy={"insurance_type": "STATUTORY"}, today="2026-09-01")
print("voice   :", r["review"]["reading"]["explanation_status"], "| blocking:", r["blocking"], "| reading supersedes the confirmed one:", "supersedes" in cases.get(cid).insurance.reading)
print("\nevents:", [e.event for e in cases.get(cid).events[-8:]])
print("\nOK — 4.11: the ladder and the rulebook decided; the clerk read and explained; the student signed; nothing was paid, booked or notified by a model.")
