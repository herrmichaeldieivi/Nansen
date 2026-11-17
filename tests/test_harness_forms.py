"""Build 4.10 — HousingAgent / AnmeldungAgent / ResidencePermitAgent on `form.read`.

The clerk reads the form aloud; the rulebook says the limits; the student signs.
"""
from __future__ import annotations

import pytest

from nansen.core import policy
from nansen.core.bus import EventBus
from nansen.core.case import CaseMutation, MutationKind
from nansen.core.case_store import CaseStore, SpineRejected
from nansen.harness import NullReader, StubReader, harness_for
from nansen.services.enrolment import EnrolmentService
from tests.test_harness_visa import FULL_DOCS, _case_at_financing

FR = policy.policy_versions()["form_rules"]          # never pin the data version literally

LEASE = {"ref": "lease-1", "type": "Mietvertrag",
         "content": "MIETVERTRAG. Mieter: Layal Haddad. Kaltmiete 350,00 EUR. Kaution 700,00 EUR. Mietbeginn 2026-09-15. Kündigungsfrist 3 Monate."}
DECLARED = {"ref": "lease-1", "rent_cold": 350, "deposit": 700, "notice_period_months": 3, "tenant": "Layal Haddad", "start_date": "2026-09-15"}
CERT = {"ref": "melde-1", "type": "Meldebescheinigung",
        "content": "MELDEBESCHEINIGUNG. Name: Haddad, Layal. Geburtsdatum 2002-05-01. Anschrift: Hardenbergstr. 34, 10623 Berlin. Einzug 2026-09-15."}
LETTER = {"ref": "abh-1", "type": "Terminbestätigung",
          "content": "Landesamt für Einwanderung. Termin 2026-11-20. Aufenthaltserlaubnis § 16b AufenthG. Beschäftigung bis zu 140 Tage im Jahr gestattet. Gebühr 100 EUR."}


def _clerk(fields, findings=(), explanation=None, cited=None, confidence=0.9):
    def script(u):
        d = u["documents"][0]
        rule = u["rules"][0]["id"]
        expl = explanation(u) if callable(explanation) else (explanation or f"The form was read ({rule}).")
        return {"confidence": confidence, "needs_human": False, "reason": "read",
                "extractions": [{"ref": d["ref"], "detected_type": d["declared_type"], "holder_name": fields.get("tenant") or fields.get("holder", ""),
                                 "fields": dict(fields), "confidence": confidence}],
                "findings": [dict(f, document_ref=d["ref"]) for f in findings],
                "explanation": expl, "cited_rules": list(cited(u) if callable(cited) else (cited or [rule]))}
    return script


def _visa_granted(cases):
    cid, owner, post, app = _case_at_financing(cases)
    post.route_consular(cid)
    post.visa_book(cid, "2026-08-20", lambda ap: owner)
    prep = app.prepare_payment(cid, "VISA_FEE")["prep"]
    app.execute_payment(cid, prep["prep_id"], lambda ap: owner)
    post.visa_submit(cid, [d["type"] for d in FULL_DOCS], lambda ap: owner)
    post.visa_poll(cid, "GRANTED")
    return cid, owner, post, app


def _arrived(cases):
    cid, owner, post, app = _visa_granted(cases)
    harness_for("HousingAgent", reader=NullReader())
    post.housing_secure(cid, "DORM-1", "DORM", "Studierendenwerk Berlin", "2026-09-15")
    post.travel_plan(cid, "AMM", "BER", "2026-10-01")
    post.arrival(cid)
    return cid, owner, post, EnrolmentService(cases)


@pytest.fixture(autouse=True)
def _reset():
    yield
    policy.clear_overrides()
    for n in ("HousingAgent", "AnmeldungAgent", "ResidencePermitAgent"):
        harness_for(n, reader=NullReader())


def test_registry_and_policy_keys():
    from nansen.agents import REGISTRY
    for n in ("HousingAgent", "AnmeldungAgent", "ResidencePermitAgent"):
        assert REGISTRY[n].harnessed is True and REGISTRY[n].harness_task == "form.read"
    assert len(policy.policy_versions()) >= 7 and policy.policy_versions()["form_rules"]
    assert policy.get_form_rule("anmeldung.deadline_days")["id"] == f"rule:anmeldung.deadline_days@{FR}"
    assert policy.get_form_rule("nope")["id"] == "rule:nope@missing" and policy.get_form_rule("nope")["value"] is None


# ---------------------------------------------------------------- lease floor

def test_lease_floor_deposit_cap_from_rule_table_and_drift():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _visa_granted(cases)
    r = post.housing_review(cid, [], lease={**DECLARED, "deposit": 1400}, today="2026-09-01")
    codes = [f["code"] for f in r["review"]["reading"]["findings"]]
    assert "LEASE_DEPOSIT_EXCEEDS_CAP" in codes and r["securable"] is True  # WARN, not a block
    assert f"rule:lease.deposit_cap@{FR}" in r["review"]["reading"]["findings"][0]["message"]
    # the rule changes → the floor follows the table, not the code
    fr = policy._load("form_rules.json")
    patched = {**fr, "version": "2099.01.0", "rules": {**fr["rules"], "lease.deposit_cap": {**fr["rules"]["lease.deposit_cap"], "value": 5}}}
    policy.set_override("form_rules", patched)
    r2 = post.housing_review(cid, [], lease={**DECLARED, "deposit": 1400}, today="2026-09-01")
    assert "LEASE_DEPOSIT_EXCEEDS_CAP" not in [f["code"] for f in r2["review"]["reading"]["findings"]]
    assert r2["review"]["rules_version"] == "2099.01.0"


def test_lease_floor_blocks_and_secure_refuses_until_override():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _visa_granted(cases)
    r = post.housing_review(cid, [], lease={**DECLARED, "tenant": "Somebody Else", "anmeldung_ok": False}, today="2026-09-01")
    assert r["securable"] is False
    assert {b.split(": ")[1] for b in r["blocking"]} == {"LEASE_TENANT_NAME_MISMATCH", "LEASE_NO_ANMELDUNG_CLAUSE"}
    s = post.housing_secure(cid, "DORM-1", "DORM", "Studierendenwerk Berlin", "2026-09-15")
    assert s["ok"] is False and cases.get(cid).status == "VISA_GRANTED"
    s2 = post.housing_secure(cid, "DORM-1", "DORM", "Studierendenwerk Berlin", "2026-09-15", human_override="staff:ops-lead")
    assert s2["ok"] is True and cases.get(cid).status == "HOUSING_SECURED"
    assert cases.get(cid).events[-1].data["basis"]["human_override"] == "staff:ops-lead"


def test_lease_floor_term_and_notice():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _visa_granted(cases)
    r = post.housing_review(cid, [], lease={**DECLARED, "notice_period_months": 6, "end_date": "2026-12-01"}, today="2026-09-01")
    codes = {f["code"] for f in r["review"]["reading"]["findings"]}
    assert "LEASE_NOTICE_EXCEEDS_LAW" in codes
    # LEASE_TERM_ENDS_EARLY only when the case knows a semester start — this fixture has none
    assert r["securable"] is True


# ---------------------------------------------------------------- lease AI

def test_ai_lease_proposals_are_receipts_not_facts():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _visa_granted(cases)
    harness_for("HousingAgent", reader=StubReader(script=_clerk({"tenant": "Layal Haddad", "address": "Hardenbergstr. 34", "deposit": "700,00"})))
    r = post.housing_review(cid, [LEASE], lease=DECLARED, today="2026-09-01")
    rd = cases.get(cid).housing.lease_reading
    assert rd["proposed"][0]["fields"]["address"] == "Hardenbergstr. 34" and rd["confirmed"] is False
    assert "address" not in cases.get(cid).housing.lease          # proposal did not land
    assert rd["reader"] == "stub" and rd["prompt_version"] and rd["provenance"]["prompt_version"]
    basis = cases.get(cid).events[-1].data["basis"]
    assert basis["engine"] == "form-rules" and basis["reader"] == "stub" and basis["rules_version"] == FR


def test_ai_block_below_threshold_becomes_warn_needs_human():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _visa_granted(cases)
    harness_for("HousingAgent", reader=StubReader(script=_clerk({"tenant": "?"}, findings=[
        {"code": "LEASE_TENANT_NAME_MISMATCH", "severity": "BLOCK", "confidence": 0.4, "message": "unsure"}])))
    r = post.housing_review(cid, [LEASE], lease=DECLARED, today="2026-09-01")
    f = [x for x in r["review"]["reading"]["findings"] if x["code"] == "LEASE_TENANT_NAME_MISMATCH"][0]
    assert f["severity"] == "WARN" and r["review"]["reading"]["needs_human"] is True and r["securable"] is True


def test_ai_block_above_threshold_blocks_secure():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _visa_granted(cases)
    harness_for("HousingAgent", reader=StubReader(script=_clerk({"tenant": "Ahmad Haddad"}, findings=[
        {"code": "LEASE_TENANT_NAME_MISMATCH", "severity": "BLOCK", "confidence": 0.95, "message": "tenant is Ahmad Haddad"}])))
    r = post.housing_review(cid, [LEASE], lease=DECLARED, today="2026-09-01")
    assert r["securable"] is False and r["review"]["reading"]["ai_blocking"][0]["code"] == "LEASE_TENANT_NAME_MISMATCH"
    assert post.housing_secure(cid, "DORM-1", "DORM", "X", "2026-09-15")["ok"] is False


def test_ai_cannot_clear_a_floor_block():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _visa_granted(cases)
    harness_for("HousingAgent", reader=StubReader(script=_clerk({"tenant": "Layal Haddad"}, explanation="Everything is fine.")))
    r = post.housing_review(cid, [LEASE], lease={**DECLARED, "anmeldung_ok": False}, today="2026-09-01")
    assert "lease-1: LEASE_NO_ANMELDUNG_CLAUSE" in r["blocking"] and r["securable"] is False


def test_invented_rule_id_stripped_and_directive_voice_rejected():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _visa_granted(cases)
    harness_for("HousingAgent", reader=StubReader(script=_clerk(
        {"tenant": "Layal Haddad"}, explanation=lambda u: f"Deposit 700 EUR is within the cap ({u['rules'][0]['id']}). Pay the deposit now to keep the flat.",
        cited=lambda u: [u["rules"][0]["id"], "rule:lease.made_up@2026.09.0"])))
    r = post.housing_review(cid, [LEASE], lease=DECLARED, today="2026-09-01")
    rd = r["review"]["reading"]
    assert rd["uncited"] == ["rule:lease.made_up@2026.09.0"] and rd["needs_human"] is True
    assert rd["explanation"] == "" and rd["explanation_status"] == "rejected:directs_student_to_act"


def test_voice_amount_not_in_input_rejected_but_rule_duration_allowed():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _visa_granted(cases)
    harness_for("HousingAgent", reader=StubReader(script=_clerk({"tenant": "Layal Haddad"},
        explanation=lambda u: f"Deposit 700 EUR is within the 3 months cap ({u['rules'][0]['id']}). Utilities usually add 120 EUR.")))
    r = post.housing_review(cid, [LEASE], lease=DECLARED, today="2026-09-01")
    assert r["review"]["reading"]["explanation_status"] == "rejected:states_amount_not_in_input"
    harness_for("HousingAgent", reader=StubReader(script=_clerk({"tenant": "Layal Haddad"},
        explanation=lambda u: f"Deposit 700 EUR is within the 3 months cap on cold rent 350 EUR ({u['rules'][0]['id']}). Do not pay before you have seen the flat.")))
    r = post.housing_review(cid, [LEASE], lease=DECLARED, today="2026-09-01")
    assert r["review"]["reading"]["explanation_status"] == "ok" and r["review"]["reading"]["explanation_cites"] == [f"rule:lease.deposit_cap@{FR}"]


def test_scam_signal_is_warn_and_null_reader_fallback():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _visa_granted(cases)
    harness_for("HousingAgent", reader=StubReader(script=_clerk({"tenant": "Layal Haddad"}, findings=[
        {"code": "LEASE_SCAM_SIGNAL", "severity": "WARN", "confidence": 0.8, "message": "deposit before viewing"}])))
    r = post.housing_review(cid, [LEASE], lease=DECLARED, today="2026-09-01")
    assert ("LEASE_SCAM_SIGNAL", "WARN") in [(f["code"], f["severity"]) for f in r["review"]["reading"]["findings"]] and r["securable"]
    harness_for("HousingAgent", reader=NullReader())
    r = post.housing_review(cid, [LEASE], lease={**DECLARED, "deposit": 1400}, today="2026-09-01")
    rd = r["review"]["reading"]
    assert rd["reader"] == "none" and rd["proposed"] == [] and [f["code"] for f in rd["findings"]] == ["LEASE_DEPOSIT_EXCEEDS_CAP"]


# ---------------------------------------------------------------- confirmation + spine guard

def test_owner_confirms_and_values_land_write_once():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _visa_granted(cases)
    harness_for("HousingAgent", reader=StubReader(script=_clerk({"tenant": "Layal Haddad", "address": "Hardenbergstr. 34", "deposit": "700,00"})))
    post.housing_review(cid, [LEASE], lease=DECLARED, today="2026-09-01")
    bad = post.confirm_form_reading(cid, "lease", "svc:postadmission")
    assert bad["ok"] is False and "R-AI-ADVISORY" in str(bad.get("details", bad.get("error")))
    ok = post.confirm_form_reading(cid, "lease", owner, accept={"address": "Hardenbergstr. 34", "deposit": "720,00"})
    assert ok["ok"] and ok["corrections"] == {"deposit": "720,00"}
    c = cases.get(cid)
    assert c.housing.lease["address"] == "Hardenbergstr. 34" and c.housing.lease["deposit"] == "720,00"
    assert c.housing.lease_reading["confirmed"] and c.housing.lease_reading["confirmed_by"] == owner
    assert c.events[-1].event == "lease.reading_confirmed" and c.events[-1].data["basis"]["corrected"] == ["deposit"]
    assert post.confirm_form_reading(cid, "lease", owner)["ok"] is False   # write-once
    assert post.confirm_form_reading(cid, "nope", owner)["ok"] is False


def test_spine_rejects_service_copying_ai_value_without_confirmation():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _visa_granted(cases)
    harness_for("HousingAgent", reader=StubReader(script=_clerk({"tenant": "Layal Haddad", "address": "Hardenbergstr. 34"})))
    post.housing_review(cid, [LEASE], lease=DECLARED, today="2026-09-01")
    c = cases.get(cid)
    with pytest.raises(SpineRejected) as ex:
        cases.apply(CaseMutation(case_id=cid, actor="svc:postadmission", kind=MutationKind.PATCH, event="case.noted",
                                 patch={"housing.lease": {**c.housing.lease, "address": "Hardenbergstr. 34"}}, expected_version=c.version))
    assert ex.value.details["rule"] == "R-AI-ADVISORY"
    with pytest.raises(SpineRejected):   # staff cannot confirm on the student's behalf either
        cases.apply(CaseMutation(case_id=cid, actor="staff:x", kind=MutationKind.PATCH, event="case.noted",
                                 patch={"housing.lease_reading": {**c.housing.lease_reading, "confirmed": True, "confirmed_by": "staff:x", "confirmed_at": "2026-09-02T00:00:00Z"}},
                                 expected_version=c.version))


# ---------------------------------------------------------------- anmeldung

@pytest.mark.xfail(
    reason="M0-ISSUE-1: bring-list encoding mangled on some platforms; see docs/ops/ISSUES.md",
    strict=False,
)
def test_anmeldung_prefill_is_deterministic_and_cites_rules():
    cases = CaseStore(bus=EventBus()); cid, owner, post, enr = _arrived(cases)
    pf = enr.anmeldung_prefill(cid, move_in_date="2026-09-15", today="2026-09-20")
    assert pf["deadline"] == "2026-09-29" and pf["missing"] == ["address"] and "Wohnungsgeberbestätigung" in pf["bring"]
    basis = cases.get(cid).events[-1].data["basis"]
    assert basis["cited"] == [f"rule:anmeldung.deadline_days@{FR}", f"rule:anmeldung.documents@{FR}"] and basis["source"] == "case facts"
    late = enr.anmeldung_prefill(cid, move_in_date="2026-09-01", today="2026-09-20")
    assert cases.get(cid).residence.anmeldung_prefill["floor_findings"][0]["code"] == "ANMELDUNG_DEADLINE_PASSED"
    assert cases.get(cid).status == "ARRIVED"   # nothing registered


def test_anmeldung_review_mismatch_and_certificate_untouched():
    cases = CaseStore(bus=EventBus()); cid, owner, post, enr = _arrived(cases)
    enr.anmeldung(cid, "2026-09-15")
    cert_no = cases.get(cid).residence.anmeldung["certificate"]
    harness_for("AnmeldungAgent", reader=StubReader(script=_clerk(
        {"family_name": "Hadad", "given_names": "Layal", "birthdate": "2002-05-01", "address": "Hardenbergstr. 34", "certificate": "FAKE-1"},
        explanation=lambda u: f"The certificate lists Hadad, Layal at Hardenbergstr. 34 ({u['documents'][0]['ref']}). Compare the spelling with your passport.",
        cited=lambda u: [u["documents"][0]["ref"]])))
    rv = enr.anmeldung_review(cid, [CERT], today="2026-09-20")
    assert rv["mismatches"] == [{"ref": "melde-1", "field": "family_name", "form": "Hadad", "case": "Haddad"}]
    assert rv["review"]["reading"]["explanation_status"] == "ok"
    c = cases.get(cid)
    assert c.residence.anmeldung["certificate"] == cert_no and "address" not in c.residence.anmeldung
    ok = enr.confirm_form_reading(cid, "anmeldung", owner, accept={"address": "Hardenbergstr. 34"})
    assert ok["ok"] and cases.get(cid).residence.anmeldung["address"] == "Hardenbergstr. 34"
    assert cases.get(cid).residence.anmeldung["certificate"] == cert_no
    empty = enr.anmeldung_review(cid, [], today="2026-09-20")   # re-read after confirmation: history kept
    assert empty["blocking"] == ["form: FORM_MISSING"] and empty["review"]["reading"]["reader"] == "none"
    rd = cases.get(cid).residence.anmeldung_reading
    assert rd["confirmed"] is False and rd["supersedes"]["confirmed"] is True and rd["supersedes"]["confirmed_by"] == owner
    assert cases.get(cid).residence.anmeldung["address"] == "Hardenbergstr. 34"   # confirmed facts are not rolled back


def test_anmeldung_name_block_needs_confidence():
    cases = CaseStore(bus=EventBus()); cid, owner, post, enr = _arrived(cases)
    enr.anmeldung(cid, "2026-09-15")
    harness_for("AnmeldungAgent", reader=StubReader(script=_clerk({"family_name": "Other"}, findings=[
        {"code": "FORM_NAME_MISMATCH", "severity": "BLOCK", "confidence": 0.97, "message": "different person"}])))
    rv = enr.anmeldung_review(cid, [CERT], today="2026-09-20")
    assert rv["blocking"] == ["melde-1: FORM_NAME_MISMATCH"]
    harness_for("AnmeldungAgent", reader=StubReader(script=_clerk({"family_name": "Other"}, findings=[
        {"code": "FORM_NAME_MISMATCH", "severity": "BLOCK", "confidence": 0.5, "message": "maybe"}])))
    rv = enr.anmeldung_review(cid, [CERT], today="2026-09-20")
    assert rv["blocking"] == [] and rv["review"]["reading"]["needs_human"] is True


# ---------------------------------------------------------------- permit

def test_permit_floor_from_declared_dates_and_rule_lead():
    cases = CaseStore(bus=EventBus()); cid, owner, post, enr = _arrived(cases)
    enr.anmeldung(cid, "2026-09-15"); enr.permit_apply(cid, "2026-10-10")
    pr = enr.permit_review(cid, [], permit={"appointment_date": "2026-11-20", "valid_from": "2026-11-20", "valid_until": "2027-08-31"},
                           today="2027-07-15", visa_expiry="2026-11-15")
    codes = [f["code"] for f in pr["review"]["floor_findings"]]
    assert codes == ["PERMIT_RENEWAL_DUE", "PERMIT_SHORT_VALIDITY", "PERMIT_APPOINTMENT_AFTER_VISA_EXPIRY"]
    assert pr["review"]["permit"]["renew_by"] == "2027-07-06"           # 2027-08-31 − 8 weeks
    assert f"rule:permit.renewal_lead_weeks@{FR}" in pr["review"]["floor_findings"][0]["message"]
    c = cases.get(cid)
    assert c.residence.permit["renew_by"] == "2027-07-06" and c.residence.permit["permit_status"] == "APPLIED"
    assert c.status == "ANMELDUNG"


def test_permit_ai_conditions_verbatim_and_voice_quotes_rules_only():
    cases = CaseStore(bus=EventBus()); cid, owner, post, enr = _arrived(cases)
    enr.anmeldung(cid, "2026-09-15"); enr.permit_apply(cid, "2026-10-10")
    harness_for("ResidencePermitAgent", reader=StubReader(script=_clerk(
        {"legal_basis": "§ 16b AufenthG", "appointment_date": "2026-11-20", "conditions": "Beschäftigung bis zu 140 Tage im Jahr gestattet", "fee": "100 EUR"},
        findings=[{"code": "PERMIT_CONDITION_NOTE", "severity": "INFO", "confidence": 0.8, "message": "Beschäftigung bis zu 140 Tage im Jahr gestattet"}],
        explanation=lambda u: f"Your appointment is on 2026-11-20 under § 16b AufenthG ({u['rules'][0]['id']}). Work is allowed up to 140 days a year and the fee is 100 EUR ({u['documents'][0]['ref']}).",
        cited=lambda u: [u["rules"][0]["id"], u["documents"][0]["ref"]], confidence=0.8)))
    pr = enr.permit_review(cid, [LETTER], permit={"appointment_date": "2026-11-20"}, today="2026-10-01", visa_expiry="2026-12-31")
    assert pr["conditions"][0]["message"] == "Beschäftigung bis zu 140 Tage im Jahr gestattet"
    assert pr["review"]["reading"]["explanation_status"] == "ok" and pr["blocking"] == []
    # a fee the letter and the rules never mention → rejected
    harness_for("ResidencePermitAgent", reader=StubReader(script=_clerk({"fee": "100 EUR"},
        explanation=lambda u: f"The fee is 110 EUR ({u['rules'][0]['id']}).")))
    pr = enr.permit_review(cid, [LETTER], today="2026-10-01")
    assert pr["review"]["reading"]["explanation_status"] == "rejected:states_amount_not_in_input"
    # the AI can never set the permit's status / validity years
    pi = enr.permit_issue(cid)
    assert pi["ok"] and cases.get(cid).residence.permit["valid_years"] == 2 and cases.get(cid).status == "RESIDENCE_PERMIT"


def test_legacy_outputs_and_events_intact():
    cases = CaseStore(bus=EventBus()); cid, owner, post, enr = _arrived(cases)
    c = cases.get(cid)
    assert c.housing.secured["status"] == "SECURED" and c.housing.secured["housing_case_id"] == "DORM-1"
    a = enr.anmeldung(cid, "2026-09-15")
    assert a["ok"] and c.__class__ and cases.get(cid).residence.anmeldung["certificate"].startswith("MELDE-")
    enr.permit_apply(cid, "2026-10-10"); enr.permit_issue(cid)
    ev = [e.event for e in cases.get(cid).events]
    for e in ("housing.secured", "anmeldung.registered", "permit.applied", "permit.issued"):
        assert e in ev
    assert cases.get(cid).residence.permit["renewal_due"] == "2028-09-30"
