"""Build 4.11 — InsuranceAgent (`form.read`, mode insurance) + LanguageAgent (`language.explain`).

Insurance: the clerk reads the insurer's letter; the rulebook says what enrolment accepts; the student confirms.
Language: the ladder decides the status; the counsellor only says what it means, naming only accepted certificates.
"""
from __future__ import annotations

import pytest

from nansen.core import policy
from nansen.core.bus import EventBus
from nansen.core.case import CaseMutation, MutationKind
from nansen.core.case_store import CaseStore, SpineRejected
from nansen.harness import NullReader, StubReader, harness_for
from nansen.services.eligibility import EligibilityService
from tests.test_harness_visa import _case_at_financing

FR = policy.policy_versions()["form_rules"]
LR = policy.policy_versions()["language_rules"]

LETTER = {"ref": "ins-1", "type": "Mitgliedsbescheinigung",
          "content": "Techniker Krankenkasse. Mitgliedsbescheinigung für Layal Haddad, geb. 2002-05-01. Versicherungsnummer A123456789. "
                     "Pflichtversichert als Studentin ab 2026-10-01. Beitrag 125,00 EUR monatlich. Meldung an die Hochschule (SKV) elektronisch, Absendernummer H0000123."}
DECLARED = {"ref": "ins-1", "insurance_type": "STATUTORY", "insured_name": "Layal Haddad", "start_date": "2026-10-01"}
FIELDS = {"insurer": "Techniker Krankenkasse", "insured_name": "Layal Haddad", "policy_number": "A123456789", "insurance_type": "STATUTORY",
          "start_date": "2026-10-01", "skv_reference": "H0000123", "monthly_premium": "125,00", "currency": "EUR"}


def _ins_clerk(fields=FIELDS, findings=(), explanation=None, cited=None, confidence=0.88):
    def script(u):
        d = u["documents"][0]
        expl = explanation(u) if callable(explanation) else (explanation or f"The letter confirms cover from 2026-10-01 ({d['ref']}).")
        return {"confidence": confidence, "needs_human": False, "reason": "read",
                "extractions": [{"ref": d["ref"], "detected_type": d["declared_type"], "holder_name": fields.get("insured_name", ""), "fields": dict(fields), "confidence": confidence}],
                "findings": [dict(f, document_ref=d["ref"]) for f in findings], "explanation": expl,
                "cited_rules": list(cited(u) if callable(cited) else (cited or [d["ref"]]))}
    return script


def _lang_clerk(explanation, cited=None, findings=()):
    def script(u):
        ids = u["citable_ids"]
        return {"confidence": 0.9, "needs_human": False, "reason": "ok", "extractions": [], "findings": list(findings),
                "explanation": explanation(u) if callable(explanation) else explanation,
                "cited_rules": list(cited(u) if callable(cited) else (cited or [ids[-1]]))}
    return script


@pytest.fixture(autouse=True)
def _reset():
    yield
    policy.clear_overrides()
    for n in ("InsuranceAgent", "LanguageAgent"):
        harness_for(n, reader=NullReader())


def test_registry_policy_and_rule_ids():
    from nansen.agents import REGISTRY
    assert REGISTRY["InsuranceAgent"].harnessed and REGISTRY["InsuranceAgent"].harness_task == "form.read"
    assert REGISTRY["LanguageAgent"].harnessed and REGISTRY["LanguageAgent"].harness_task == "language.explain"
    pv = policy.policy_versions()
    assert len(pv) >= 8 and pv["language_rules"] and pv["form_rules"]
    assert policy.get_form_rule("insurance.enrolment_accepted_types")["id"] == f"rule:insurance.enrolment_accepted_types@{FR}"
    assert policy.get_language_rule("cefr.ladder")["id"] == f"lang:cefr.ladder@{LR}"
    assert policy.get_language_rule("nope")["value"] is None and policy.get_language_rule("nope")["id"].endswith("@missing")


# ---------------------------------------------------------------- insurance floor

def test_insurance_floor_travel_cover_blocks_and_record_refuses():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _case_at_financing(cases)
    r = post.insurance_review(cid, [], policy={"insurance_type": "TRAVEL", "start_date": "2026-11-01"}, today="2026-09-01")
    assert r["blocking"] == ["policy: INSURANCE_TYPE_NOT_ACCEPTED"] and r["enrolment_ready"] is False
    assert f"rule:insurance.enrolment_accepted_types@{FR}" in r["review"]["floor_findings"][0]["message"]
    ri = post.record_insurance(cid, "TK", "TK-1")
    assert ri["ok"] is False and not cases.get(cid).insurance.m10_receipt
    ri = post.record_insurance(cid, "TK", "TK-1", human_override="staff:ops-lead")
    assert ri["ok"] and cases.get(cid).insurance.m10_receipt.startswith("M10-")
    assert cases.get(cid).events[-1].data["basis"]["human_override"] == "staff:ops-lead"


def test_insurance_floor_private_exemption_age_and_gap_from_rules():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _case_at_financing(cases)
    r = post.insurance_review(cid, [], policy={"insurance_type": "PRIVATE", "exemption_certificate": False}, today="2026-09-01")
    codes = [f["code"] for f in r["review"]["floor_findings"]]
    assert codes == ["INSURANCE_TYPE_NOT_ACCEPTED", "INSURANCE_PRIVATE_NO_EXEMPTION"]
    r = post.insurance_review(cid, [], policy={"insurance_type": "PRIVATE", "exemption_certificate": True}, today="2026-09-01")
    assert r["blocking"] == [] and r["review"]["floor_findings"] == []
    # age limit comes from the table: lower it to 20 → Layal (born 2002) trips it at today's date
    fr = policy._load("form_rules.json")
    patched = {**fr, "version": "2099.01.0", "rules": {**fr["rules"], "insurance.statutory_age_limit": {**fr["rules"]["insurance.statutory_age_limit"], "value": 20}}}
    policy.set_override("form_rules", patched)
    r = post.insurance_review(cid, [], policy={"insurance_type": "STATUTORY", "start_date": "2026-10-01"}, today="2026-09-01")
    assert [f["code"] for f in r["review"]["floor_findings"]] == ["INSURANCE_AGE_LIMIT"] and "rule:insurance.statutory_age_limit@2099.01.0" in r["review"]["floor_findings"][0]["message"]
    assert r["review"]["rules_version"] == "2099.01.0"
    policy.clear_overrides()
    # cover gap vs semester start — F-18 closed: the case knows semester_start from the programme catalogue
    # (programmes.selected.semester_start), so a policy starting two months late trips the floor without caller help
    assert cases.get(cid).programmes.selected.get("semester_start")
    r = post.insurance_review(cid, [], policy={"insurance_type": "STATUTORY", "start_date": "2026-12-01"}, today="2026-09-01")
    assert "INSURANCE_COVER_GAP" in [f["code"] for f in r["review"]["floor_findings"]]
    r = post.insurance_review(cid, [], policy={"insurance_type": "STATUTORY", "start_date": cases.get(cid).programmes.selected["semester_start"]}, today="2026-09-01")
    assert "INSURANCE_COVER_GAP" not in [f["code"] for f in r["review"]["floor_findings"]]


def test_insurance_floor_name_mismatch_blocks():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _case_at_financing(cases)
    r = post.insurance_review(cid, [], policy={"insurance_type": "STATUTORY", "insured_name": "Ahmad Haddad"}, today="2026-09-01")
    assert r["blocking"] == ["policy: FORM_NAME_MISMATCH"]


# ---------------------------------------------------------------- insurance AI

def test_insurance_ai_receipt_confirm_and_spine_guard():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _case_at_financing(cases)
    harness_for("InsuranceAgent", reader=StubReader(script=_ins_clerk(
        explanation=lambda u: f"The letter confirms statutory student cover with Techniker Krankenkasse from 2026-10-01 at 125 EUR a month ({u['documents'][0]['ref']}). Check the start date against your arrival.")))
    r = post.insurance_review(cid, [LETTER], policy=DECLARED, today="2026-09-01")
    rd = r["review"]["reading"]
    assert rd["proposed"][0]["fields"]["policy_number"] == "A123456789" and rd["confirmed"] is False and rd["explanation_status"] == "ok"
    c = cases.get(cid)
    assert c.insurance.model_dump().get("policy_number") is None and c.insurance.reading["reader"] == "stub" and c.insurance.reading["prompt_version"]
    assert c.events[-1].data["basis"]["engine"] == "form-rules" and c.events[-1].data["basis"]["rules_version"] == FR
    with pytest.raises(SpineRejected) as ex:
        cases.apply(CaseMutation(case_id=cid, actor="svc:postadmission", kind=MutationKind.PATCH, event="case.noted",
                                 patch={"insurance.policy_number": "A123456789"}, expected_version=c.version))
    assert ex.value.details["rule"] == "R-AI-ADVISORY"
    assert post.confirm_form_reading(cid, "insurance", "staff:x")["ok"] is False
    ok = post.confirm_form_reading(cid, "insurance", owner, accept={"policy_number": "A123456789", "insurer": "TK"})
    assert ok["ok"] and ok["corrections"] == {"insurer": "TK"}
    c = cases.get(cid)
    assert c.insurance.model_dump()["policy_number"] == "A123456789" and c.insurance.reading["confirmed_by"] == owner
    assert post.confirm_form_reading(cid, "insurance", owner)["ok"] is False   # write-once
    ri = post.record_insurance(cid, "TK", "A123456789")
    assert ri["ok"] and cases.get(cid).events[-1].data["basis"]["insurance_review"]["confirmed"] is True


def test_insurance_ai_block_threshold_and_type_mismatch_warn():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _case_at_financing(cases)
    harness_for("InsuranceAgent", reader=StubReader(script=_ins_clerk(findings=[
        {"code": "FORM_NAME_MISMATCH", "severity": "BLOCK", "confidence": 0.5, "message": "maybe another person"},
        {"code": "INSURANCE_TYPE_MISMATCH", "severity": "WARN", "confidence": 0.9, "message": "letter says travel"}])))
    r = post.insurance_review(cid, [LETTER], policy=DECLARED, today="2026-09-01")
    sev = {f["code"]: f["severity"] for f in r["review"]["reading"]["findings"]}
    assert sev["FORM_NAME_MISMATCH"] == "WARN" and sev["INSURANCE_TYPE_MISMATCH"] == "WARN" and r["review"]["reading"]["needs_human"]
    assert r["enrolment_ready"] is True
    harness_for("InsuranceAgent", reader=StubReader(script=_ins_clerk(findings=[
        {"code": "FORM_NAME_MISMATCH", "severity": "BLOCK", "confidence": 0.96, "message": "Ahmad Haddad"}])))
    r = post.insurance_review(cid, [LETTER], policy=DECLARED, today="2026-09-01")
    assert r["blocking"] == ["ins-1: FORM_NAME_MISMATCH"] and post.record_insurance(cid, "TK", "x")["ok"] is False


def test_insurance_voice_vetoes_and_null_fallback():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _case_at_financing(cases)
    harness_for("InsuranceAgent", reader=StubReader(script=_ins_clerk(explanation=lambda u: f"Cover costs 125 EUR; pay the first premium now ({u['documents'][0]['ref']}).")))
    assert post.insurance_review(cid, [LETTER], policy=DECLARED)["review"]["reading"]["explanation_status"] == "rejected:directs_student_to_act"
    harness_for("InsuranceAgent", reader=StubReader(script=_ins_clerk(explanation=lambda u: f"Cover costs 125 EUR plus a 47 EUR surcharge ({u['documents'][0]['ref']}).")))
    assert post.insurance_review(cid, [LETTER], policy=DECLARED)["review"]["reading"]["explanation_status"] == "rejected:states_amount_not_in_input"
    harness_for("InsuranceAgent", reader=StubReader(script=_ins_clerk(explanation="The letter looks fine.", cited=lambda u: ["rule:insurance.invented@1"])))
    rd = post.insurance_review(cid, [LETTER], policy=DECLARED)["review"]["reading"]
    assert rd["uncited"] == ["rule:insurance.invented@1"] and rd["needs_human"] and rd["explanation_status"].startswith("unverified")
    harness_for("InsuranceAgent", reader=NullReader())
    rd = post.insurance_review(cid, [LETTER], policy={"insurance_type": "PRIVATE"})["review"]["reading"]
    assert rd["reader"] == "none" and rd["proposed"] == [] and [f["code"] for f in rd["findings"]] == ["INSURANCE_TYPE_NOT_ACCEPTED", "INSURANCE_PRIVATE_NO_EXEMPTION"]
    assert "supersedes" not in cases.get(cid).insurance.reading   # earlier readings were unconfirmed → nothing to carry


# ---------------------------------------------------------------- language

def test_language_floor_from_rules_and_drift():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _case_at_financing(cases)
    el = EligibilityService(cases)
    d = el.check_language(cid)["language"]
    assert d["language_status"] == "READY" and d["threshold"] == "B2" and d["rules_version"] == LR
    assert f"lang:cefr.ladder@{LR}" in d["rules_cited"] and d["reading"]["reader"] == "none" and d["explanation_status"] == "none"
    basis = cases.get(cid).events[-1].data["basis"]
    assert basis["engine"] == "language-rules" and basis["reader"] == "none"
    el.record_language_profile(cid, german_level="A2", german_test=None)
    d = el.check_language(cid)["language"]
    assert d["language_status"] == "PREPARATION_NEEDED" and d["gap_levels"] == 2 and "24 weeks" in d["prep_plan"][0]
    lr = policy._load("language_rules.json")
    patched = {**lr, "version": "2099.01.0", "rules": {**lr["rules"], "prep_weeks_per_level": {**lr["rules"]["prep_weeks_per_level"], "value": 6}}}
    policy.set_override("language_rules", patched)
    d = el.check_language(cid)["language"]
    assert "12 weeks" in d["prep_plan"][0] and d["rules_version"] == "2099.01.0"


def test_language_voice_ok_and_vetoes():
    cases = CaseStore(bus=EventBus()); cid, owner, post, _ = _case_at_financing(cases)
    el = EligibilityService(cases)
    harness_for("LanguageAgent", reader=StubReader(script=_lang_clerk(
        lambda u: f"You have a {u['engine_result']['test']} certificate, which is on the accepted list for this programme ({u['citable_ids'][-1]}). Attach it to the application.",
        cited=lambda u: [u["citable_ids"][-1], u["citable_ids"][0]])))
    d = el.check_language(cid)["language"]
    assert d["explanation_status"] == "ok" and d["explanation_cites"][0] == "programme:tu-berlin-bsc-cs"
    assert cases.get(cid).language.explanation_status == "ok" and cases.get(cid).language.reading["confirmed"] is False
    # names IELTS for a German-taught programme
    harness_for("LanguageAgent", reader=StubReader(script=_lang_clerk(lambda u: f"An IELTS 7.0 would also help ({u['citable_ids'][0]}).")))
    assert el.check_language(cid)["language"]["explanation_status"] == "rejected:names_unaccepted_certificate"
    # names a status the engine did not produce
    harness_for("LanguageAgent", reader=StubReader(script=_lang_clerk(lambda u: f"Your status is conditional for now ({u['citable_ids'][0]}).")))
    assert el.check_language(cid)["language"]["explanation_status"] == "rejected:names_other_status"
    # claims met when not READY
    el.record_language_profile(cid, german_level="B1", german_test=None)
    harness_for("LanguageAgent", reader=StubReader(script=_lang_clerk(lambda u: f"Good news: the language requirement is met ({u['citable_ids'][0]}).")))
    assert el.check_language(cid)["language"]["explanation_status"] == "rejected:claims_requirement_met"
    # rule-sized durations pass; a free estimate does not
    harness_for("LanguageAgent", reader=StubReader(script=_lang_clerk(lambda u: f"The plan sizes {u['engine_result']['prep_weeks']} weeks of study; book the test {u['engine_result']['booking_lead_weeks']} weeks before {u['engine_result']['deadline']} ({u['citable_ids'][0]}).")))
    assert el.check_language(cid)["language"]["explanation_status"] == "ok"
    harness_for("LanguageAgent", reader=StubReader(script=_lang_clerk(lambda u: f"Most students need about 4 months ({u['citable_ids'][0]}).")))
    assert el.check_language(cid)["language"]["explanation_status"] == "rejected:estimates_duration"
    # invented id stripped → unverified
    harness_for("LanguageAgent", reader=StubReader(script=_lang_clerk("Your level is B1.", cited=["lang:made.up@1"])))
    d = el.check_language(cid)["language"]
    assert d["reading"]["uncited"] == ["lang:made.up@1"] and d["explanation_status"] == "unverified" and d["language_status"] == "PREPARATION_NEEDED"


def test_language_legacy_call_without_programme_id_skips_model():
    from nansen.core.base import AgentContext
    from nansen.agents import REGISTRY
    harness_for("LanguageAgent", reader=StubReader(script=_lang_clerk("should not run")))
    r = REGISTRY["LanguageAgent"]().run(AgentContext(user_id="u", application_id="a", payload={
        "programme": {"language": "GERMAN", "language_cert_required": ["TestDaF 4x4"]}, "profile": {"german_level": "A2"}}))
    assert r.data["language_status"] == "PREPARATION_NEEDED" and "reading" not in r.data and r.data["required_certs"] == ["TestDaF 4x4"]
