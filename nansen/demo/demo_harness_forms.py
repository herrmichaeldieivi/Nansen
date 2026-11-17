"""Build 4.10 demo — HousingAgent, AnmeldungAgent, ResidencePermitAgent on `form.read`.

The clerk reads the form aloud. The rulebook says the limits. The student signs.
Run:  PYTHONPATH=. python demo/demo_harness_forms.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.core.bus import EventBus                      # noqa: E402
from nansen.core.case import CaseMutation, MutationKind    # noqa: E402
from nansen.core.case_store import CaseStore, SpineRejected  # noqa: E402
from nansen.harness import NullReader, StubReader, harness_for  # noqa: E402
from nansen.services.enrolment import EnrolmentService     # noqa: E402
from tests.test_harness_visa import FULL_DOCS, _case_at_financing  # noqa: E402


def hr(t):
    print("\n" + "=" * 78 + f"\n{t}\n" + "=" * 78)


def findings(rd):
    return ", ".join(f"{f['code']}({f['severity']})" for f in rd["findings"]) or "none"


cases = CaseStore(bus=EventBus())
cid, owner, post, app = _case_at_financing(cases)
post.route_consular(cid); post.visa_book(cid, "2026-08-20", lambda ap: owner)
prep = app.prepare_payment(cid, "VISA_FEE")["prep"]; app.execute_payment(cid, prep["prep_id"], lambda ap: owner)
post.visa_submit(cid, [d["type"] for d in FULL_DOCS], lambda ap: owner); post.visa_poll(cid, "GRANTED")
print(f"case {cid} owner {owner} status {cases.get(cid).status}")

# ---------------------------------------------------------------- 1. Lease
hr("1. Lease review — floor first: deposit 1,400 vs cap 3 × 350 (§ 551 BGB), read from form_rules.json")
LEASE = {"ref": "lease-1", "type": "Mietvertrag",
         "content": "MIETVERTRAG. Mieter: Layal Haddad. Kaltmiete 350,00 EUR. Kaution 1400,00 EUR. Mietbeginn 2026-09-15. Kündigungsfrist 3 Monate."}
declared = {"ref": "lease-1", "rent_cold": 350, "deposit": 1400, "notice_period_months": 3, "tenant": "Layal Haddad", "start_date": "2026-09-15"}


def pushy_clerk(u):
    d = u["documents"][0]; cap = u["rules"][0]["id"]
    return {"confidence": 0.9, "needs_human": False, "reason": "read",
            "extractions": [{"ref": d["ref"], "detected_type": "Mietvertrag", "holder_name": "Layal Haddad",
                             "fields": {"tenant": "Layal Haddad", "rent_cold": "350,00", "deposit": "1400,00", "start_date": "2026-09-15", "address": "Hardenbergstr. 34, 10623 Berlin"}, "confidence": 0.9}],
            "findings": [{"code": "LEASE_SCAM_SIGNAL", "severity": "WARN", "document_ref": d["ref"], "confidence": 0.8, "message": "deposit requested before viewing"},
                         {"code": "LEASE_TENANT_NAME_MISMATCH", "severity": "BLOCK", "document_ref": d["ref"], "confidence": 0.5, "message": "not sure it is the same person"}],
            "explanation": f"The deposit of 1400 EUR is above the 3 months cap on cold rent 350 EUR ({cap}). Pay the deposit now to keep the flat; utilities add about 120 EUR.",
            "cited_rules": [cap, "rule:lease.made_up@2026.09.0"]}


harness_for("HousingAgent", reader=StubReader(script=pushy_clerk))
r = post.housing_review(cid, [LEASE], lease=declared, today="2026-09-01")
rd = r["review"]["reading"]
print("findings :", findings(rd))
print("AI BLOCK at 0.5 →", [f["severity"] for f in rd["findings"] if f["code"] == "LEASE_TENANT_NAME_MISMATCH"][0], "+ needs_human", rd["needs_human"])
print("invented rule id stripped:", rd["uncited"])
print("voice    :", rd["explanation_status"], "→ explanation withheld (told the student to pay + invented 120 EUR)")
print("securable:", r["securable"], "| basis:", {k: cases.get(cid).events[-1].data["basis"][k] for k in ("engine", "rules_version", "reader", "confidence", "explanation_status")})


def careful_clerk(u):
    out = pushy_clerk(u); out["findings"] = out["findings"][:1]; out["cited_rules"] = out["cited_rules"][:1]
    out["explanation"] = f"The deposit of 1400 EUR is above the 3 months cap on cold rent 350 EUR ({u['rules'][0]['id']}). The landlord asks for it before a viewing, a common scam pattern. Do not pay before you have seen the flat."
    return out


hr("1b. Same lease, careful clerk — voice passes (numbers are in the form or the rules, no directive)")
harness_for("HousingAgent", reader=StubReader(script=careful_clerk))
r = post.housing_review(cid, [LEASE], lease=declared, today="2026-09-01")
rd = r["review"]["reading"]
print("findings :", findings(rd)); print("voice    :", rd["explanation_status"], "cites", rd["explanation_cites"]); print("says     :", rd["explanation"])
print("proposed address (unconfirmed):", rd["proposed"][0]["fields"]["address"], "| on record:", cases.get(cid).housing.lease.get("address"))

hr("1c. Spine guard — a service tries to copy the AI's address onto the record")
c = cases.get(cid)
try:
    cases.apply(CaseMutation(case_id=cid, actor="svc:postadmission", kind=MutationKind.PATCH, event="case.noted",
                             patch={"housing.lease": {**c.housing.lease, "address": "Hardenbergstr. 34, 10623 Berlin"}}, expected_version=c.version))
except SpineRejected as e:
    print("REJECTED:", e.details["rule"], "—", e.details["violations"][0]["message"])
ok = post.confirm_form_reading(cid, "lease", owner, accept={"address": "Hardenbergstr. 34, 10623 Berlin", "deposit": "1400,00"})
print("owner confirms →", ok["ok"], "| on record now:", cases.get(cid).housing.lease["address"], "| event:", cases.get(cid).events[-1].event)
print("second confirm →", post.confirm_form_reading(cid, "lease", owner)["error"])

hr("1d. Floor BLOCK: contract excludes Anmeldung (§ 19 BMG) → secure refuses until a named human overrides")
harness_for("HousingAgent", reader=NullReader())
r = post.housing_review(cid, [], lease={**declared, "anmeldung_ok": False}, today="2026-09-01")
print("blocking :", r["blocking"], "| reader:", r["review"]["reading"]["reader"])
print("secure   :", post.housing_secure(cid, "DORM-1", "DORM", "Studierendenwerk Berlin", "2026-09-15")["error"][:90], "...")
s = post.housing_secure(cid, "DORM-1", "DORM", "Studierendenwerk Berlin", "2026-09-15", human_override="staff:ops-lead")
print("override :", s["ok"], cases.get(cid).status, "| basis.human_override =", cases.get(cid).events[-1].data["basis"]["human_override"])

# ---------------------------------------------------------------- 2. Anmeldung
post.travel_plan(cid, "AMM", "BER", "2026-10-01"); post.arrival(cid)
enr = EnrolmentService(cases)
hr("2. Anmeldung — prefill from CONFIRMED case facts only (no model); deadline = move-in + 14 days (§ 17 BMG)")
pf = enr.anmeldung_prefill(cid, move_in_date="2026-09-15", today="2026-09-20")
print("form     :", {k: v for k, v in pf["form"].items() if v}); print("missing  :", pf["missing"], "| deadline:", pf["deadline"], "| bring:", pf["bring"])
print("basis    :", cases.get(cid).events[-1].data["basis"])
enr.anmeldung(cid, "2026-09-15")
print("registered:", cases.get(cid).status, cases.get(cid).residence.anmeldung["certificate"])

hr("2b. The clerk reads the Meldebescheinigung back — a spelling difference is a WARN mismatch, the certificate number is untouched")
CERT = {"ref": "melde-1", "type": "Meldebescheinigung", "content": "MELDEBESCHEINIGUNG. Name: Hadad, Layal. Geburtsdatum 2002-05-01. Anschrift: Hardenbergstr. 34, 10623 Berlin. Einzug 2026-09-15."}


def melde_clerk(u):
    d = u["documents"][0]
    return {"confidence": 0.85, "needs_human": False, "reason": "read",
            "extractions": [{"ref": d["ref"], "detected_type": "Meldebescheinigung", "holder_name": "Layal Hadad",
                             "fields": {"family_name": "Hadad", "given_names": "Layal", "birthdate": "2002-05-01", "address": "Hardenbergstr. 34, 10623 Berlin", "move_in_date": "2026-09-15", "certificate": "FAKE-1"}, "confidence": 0.85}],
            "findings": [{"code": "FORM_FIELD_MISMATCH", "severity": "WARN", "document_ref": d["ref"], "confidence": 0.85, "message": "family name spelled Hadad"}],
            "explanation": f"The certificate lists Hadad, Layal at Hardenbergstr. 34 from 2026-09-15 ({d['ref']}). Compare the spelling with your passport; a typo here follows you to the permit.", "cited_rules": [d["ref"]]}


harness_for("AnmeldungAgent", reader=StubReader(script=melde_clerk))
rv = enr.anmeldung_review(cid, [CERT], today="2026-09-20")
print("mismatch :", rv["mismatches"]); print("voice    :", rv["review"]["reading"]["explanation_status"], "—", rv["review"]["reading"]["explanation"])
print("certificate on record:", cases.get(cid).residence.anmeldung["certificate"], "(AI proposed FAKE-1 — ignored unless the owner accepts it)")

# ---------------------------------------------------------------- 3. Permit
hr("3. Permit — floor: renewal window = valid_until − 8 weeks (illustrative rule), short validity, appointment after visa expiry")
enr.permit_apply(cid, "2026-10-10")
LETTER = {"ref": "abh-1", "type": "Terminbestätigung", "content": "Landesamt für Einwanderung. Termin 2026-11-20. Aufenthaltserlaubnis § 16b AufenthG. Nebenbestimmung: Beschäftigung bis zu 140 Tage im Jahr gestattet. Gebühr 100 EUR."}


def permit_clerk(u):
    d = u["documents"][0]
    return {"confidence": 0.8, "needs_human": False, "reason": "read",
            "extractions": [{"ref": d["ref"], "detected_type": "appointment letter", "holder_name": "",
                             "fields": {"legal_basis": "§ 16b AufenthG", "appointment_date": "2026-11-20", "conditions": "Beschäftigung bis zu 140 Tage im Jahr gestattet", "fee": "100 EUR"}, "confidence": 0.8}],
            "findings": [{"code": "PERMIT_CONDITION_NOTE", "severity": "INFO", "document_ref": d["ref"], "confidence": 0.8, "message": "Beschäftigung bis zu 140 Tage im Jahr gestattet"}],
            "explanation": f"Your appointment is on 2026-11-20 under § 16b AufenthG ({u['rules'][0]['id']}). The letter allows work up to 140 days a year and names a fee of 100 EUR ({d['ref']}).",
            "cited_rules": [u["rules"][0]["id"], d["ref"]]}


harness_for("ResidencePermitAgent", reader=StubReader(script=permit_clerk))
pr = enr.permit_review(cid, [LETTER], permit={"appointment_date": "2026-11-20", "valid_from": "2026-11-20", "valid_until": "2027-08-31"}, today="2026-10-01", visa_expiry="2026-11-15")
print("floor    :", [f["code"] for f in pr["review"]["floor_findings"]], "| renew_by:", pr["review"]["permit"]["renew_by"])
print("AI       :", findings(pr["review"]["reading"]), "| condition verbatim:", pr["conditions"][0]["message"])
print("voice    :", pr["review"]["reading"]["explanation_status"], "—", pr["review"]["reading"]["explanation"])

hr("3b. No model at all (NullReader) — the floor still runs; nothing about the permit changes")
harness_for("ResidencePermitAgent", reader=NullReader())
pr = enr.permit_review(cid, [LETTER], permit={"valid_until": "2027-08-31"}, today="2027-07-15")
print("reader   :", pr["review"]["reading"]["reader"], "| findings:", findings(pr["review"]["reading"]))
print("permit_status:", cases.get(cid).residence.permit["permit_status"], "| issue →", enr.permit_issue(cid)["ok"], cases.get(cid).status)
print("\nevents:", [e.event for e in cases.get(cid).events[-12:]])
print("\nOK — 4.10: three chairs, one leash; the rules came from form_rules.json v2026.09.0; the AI never signed, paid, registered or decided.")
