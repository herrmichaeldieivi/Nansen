"""Harness tests — DocumentQCAgent (Build 4.2, second harnessed agent).

What 4.2 proves, in the bank's words:
  1. The robot floor still runs: same-script different name => BLOCK,
     missing pages => BLOCK, exactly as before. Model off is the old QC —
     except that a name in ANOTHER SCRIPT is now a WARN for a human, not a
     rejection (the 4.1 false positive).
  2. The AI settles the cross-script question: NAME_VARIANT clears it,
     NAME_MISMATCH escalates it. Grade/date inconsistencies surface as WARN.
  3. The AI cannot CLEAR a floor BLOCK (same-script mismatch stays a fail no
     matter what the model says).
  4. An uncertain AI cannot BLOCK: an AI BLOCK below threshold is downgraded
     to WARN + needs_human. Nobody gets rejected on a model's hunch.
  5. Garbage / outage => floor result, flagged.
  6. Through the spine: Layal's Arabic name passes QC; a genuine stranger's
     passport still fails; provenance and findings are on the ledger.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.agents import REGISTRY
from nansen.core.base import AgentContext
from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.harness import HarnessConfig, NullReader, StubReader, harness_for
from nansen.services.documents import DocumentService

AGENT = "DocumentQCAgent"

LAYAL = {"full_name": "Layal Haddad", "birthdate": "2002-05-01", "gpa_percent": 82.0}

DOCS = [
    {"document_id": "p1", "client_ref": "passport.pdf", "type": "Passport", "original_language": "en",
     "holder_name": "Layal Haddad", "issue_date": "2021-03-01", "needs_translation": False},
    {"document_id": "c1", "client_ref": "thanawiyya.pdf", "type": "DegreeCertificate", "original_language": "ar",
     "holder_name": "ليال حداد", "grade": "82.4%", "issue_date": "2020-07-01",
     "needs_translation": True, "status": "TRANSLATED", "translation_id": "t1"},
    {"document_id": "t1", "client_ref": "transcript.pdf", "type": "Transcript", "original_language": "ar",
     "holder_name": "ليال حداد", "needs_translation": True, "status": "TRANSLATED", "translation_id": "t2"},
]


def qc_clerk(user: dict) -> dict:
    """A careful QC clerk: Arabic names are Layal's (variant); the declared 82.0
    vs printed 82.4 is worth a WARN; nothing else."""
    findings = []
    want = user.get("declared_full_name", "")
    for d in user["documents"]:
        h = d.get("holder_name") or ""
        if h and h != want and any("\u0600" <= ch <= "\u06ff" for ch in h):
            findings.append({"code": "NAME_VARIANT", "severity": "INFO", "document_ref": d["ref"],
                             "message": "same person, Arabic script", "evidence": f"{h} = {want}",
                             "confidence": 0.93})
        g = str(d.get("grade") or "")
        dg = user.get("declared_grade")
        if g and dg not in ("", None):
            try:
                if abs(float(g.rstrip("%")) - float(dg)) > 0.05:
                    findings.append({"code": "GRADE_MISMATCH", "severity": "WARN", "document_ref": d["ref"],
                                     "message": f"declared {dg}, printed {g}", "confidence": 0.9})
            except ValueError:
                pass
    return {"confidence": 0.92, "needs_human": False, "reason": "compared 3 documents",
            "extractions": [], "findings": findings}


def run_agent(payload, reader=None, config=None):
    harness_for(AGENT, reader=reader if reader is not None else NullReader(), config=config)
    ag = REGISTRY[AGENT](event_bus=EventBus(), store=None)
    return ag.run(AgentContext(application_id="t-app", user_id="t-user", payload=payload))


def _docs():
    return [dict(d) for d in DOCS]


@pytest.fixture(autouse=True)
def _reset():
    yield
    harness_for(AGENT, reader=NullReader())
    harness_for("DocumentVaultAgent", reader=NullReader())


# ---------------------------------------------------------------- 1. floor
def test_model_off_same_script_stranger_still_fails():
    docs = _docs()
    docs[0]["holder_name"] = "Someone Else"
    r = run_agent({"documents": docs, "profile": LAYAL}, reader=NullReader())
    assert r.data["qc_status"] == "FAIL"
    assert docs[0]["status"] == "REJECTED" and "NAME_MISMATCH" in r.data["issues"][0]
    assert r.data["reading"]["reader"] == "none"


def test_model_off_cross_script_is_a_warn_not_a_rejection():
    """The 4.1 false positive, fixed at the floor: Arabic name != rejection."""
    r = run_agent({"documents": _docs(), "profile": LAYAL}, reader=NullReader())
    assert r.data["qc_status"] == "PASS"
    assert any("another script" in i and "human" in i for i in r.data["issues"])
    cert = next(d for d in r.data["documents"] if d["type"] == "DegreeCertificate")
    assert cert["status"] == "VALIDATED"
    assert cert["qc_findings"][0]["code"] == "NAME_SCRIPT_DIFFERS"


def test_model_off_missing_pages_block():
    docs = _docs()
    docs[1]["pages_seen"], docs[1]["pages_expected"] = 1, 2
    r = run_agent({"documents": docs, "profile": LAYAL}, reader=NullReader())
    assert r.data["qc_status"] == "FAIL" and "MISSING_PAGE" in r.data["issues"][0]


def test_diacritics_and_hyphens_are_not_mismatches_at_the_floor():
    docs = _docs()
    docs[0]["holder_name"] = "Layál  Haddad"
    r = run_agent({"documents": docs, "profile": LAYAL}, reader=NullReader())
    assert r.data["qc_status"] == "PASS" and not r.data["documents"][0].get("qc_findings")


# ---------------------------------------------------------------- 2. eyes
def test_ai_settles_variant_and_flags_grade():
    r = run_agent({"documents": _docs(), "profile": LAYAL}, reader=StubReader(script=qc_clerk))
    assert r.data["qc_status"] == "PASS"
    assert any("name variant accepted" in i and "ليال حداد = Layal Haddad" in i for i in r.data["issues"])
    assert any("GRADE_MISMATCH" in i and "82.4" in i for i in r.data["issues"])
    assert r.data["reading"]["reader"] == "stub" and r.data["reading"]["confidence"] == 0.92


def test_ai_escalates_a_real_stranger_in_another_script():
    def clerk(user):
        return {"confidence": 0.95, "needs_human": False, "reason": "different family name",
                "extractions": [], "findings": [
                    {"code": "NAME_MISMATCH", "severity": "BLOCK", "document_ref": "thanawiyya.pdf",
                     "message": "holder is Nour Khalil, not Layal Haddad", "confidence": 0.95}]}
    docs = _docs()
    docs[1]["holder_name"] = "نور خليل"
    r = run_agent({"documents": docs, "profile": LAYAL}, reader=StubReader(script=clerk))
    assert r.data["qc_status"] == "FAIL"
    assert docs[1]["status"] == "REJECTED" and "NAME_MISMATCH" in r.data["issues"][0]


# ---------------------------------------------------------------- 3. AI cannot clear the floor
def test_ai_cannot_clear_a_same_script_mismatch():
    def clerk(user):
        return {"confidence": 0.99, "needs_human": False, "reason": "looks fine to me",
                "extractions": [], "findings": [
                    {"code": "NAME_VARIANT", "severity": "INFO", "document_ref": "passport.pdf",
                     "message": "probably a nickname", "confidence": 0.99}]}
    docs = _docs()
    docs[0]["holder_name"] = "Someone Else"
    r = run_agent({"documents": docs, "profile": LAYAL}, reader=StubReader(script=clerk))
    assert r.data["qc_status"] == "FAIL"                      # floor BLOCK survives the AI's blessing
    assert "NAME_MISMATCH" in r.data["issues"][0]


# ---------------------------------------------------------------- 4. uncertain AI cannot block
def test_low_confidence_ai_block_becomes_warn_plus_human():
    def clerk(user):
        return {"confidence": 0.9, "needs_human": False, "reason": "",
                "extractions": [], "findings": [
                    {"code": "DOCUMENT_TAMPERED", "severity": "BLOCK", "document_ref": "passport.pdf",
                     "message": "font looks odd", "confidence": 0.4}]}
    r = run_agent({"documents": _docs(), "profile": LAYAL}, reader=StubReader(script=clerk),
                  config=HarnessConfig(threshold=0.75))
    assert r.data["qc_status"] == "PASS"                      # nobody is rejected on a hunch
    assert r.data["reading"]["needs_human"] is True
    assert any("DOCUMENT_TAMPERED" in i and "downgraded" in i for i in r.data["issues"])


def test_low_variant_confidence_leaves_it_to_a_human():
    def clerk(user):
        return {"confidence": 0.9, "needs_human": False, "reason": "", "extractions": [], "findings": [
            {"code": "NAME_VARIANT", "severity": "INFO", "document_ref": "thanawiyya.pdf",
             "message": "maybe", "confidence": 0.5}]}
    r = run_agent({"documents": _docs(), "profile": LAYAL}, reader=StubReader(script=clerk))
    assert r.data["qc_status"] == "PASS"
    assert any("human should confirm" in i for i in r.data["issues"])   # not "accepted"
    assert not any("variant accepted" in i for i in r.data["issues"])


# ---------------------------------------------------------------- 5. degrade
@pytest.mark.parametrize("bad", ["", "nope", "{\"findings\": {}}", "[]"])
def test_garbage_output_is_the_floor(bad):
    r = run_agent({"documents": _docs(), "profile": LAYAL}, reader=StubReader(default=bad))
    assert r.data["qc_status"] == "PASS" and r.data["reading"]["reader"] == "none"
    assert r.data["reading"]["provenance"]["fallback"] is True


def test_outage_is_the_floor():
    docs = _docs()
    docs[0]["holder_name"] = "Someone Else"
    r = run_agent({"documents": docs, "profile": LAYAL}, reader=StubReader(fail=True))
    assert r.data["qc_status"] == "FAIL" and r.data["reading"]["reader"] == "none"


def test_model_sees_fields_not_files_or_case():
    stub = StubReader(script=qc_clerk)
    docs = _docs()
    docs[0]["file_url"] = "vault://secret"
    docs[0]["reading"] = {"proposed": {"x": 1}, "confirmed_by": "student:S"}
    run_agent({"documents": docs, "profile": LAYAL, "approvals": ["APR-1"]}, reader=stub)
    sent = stub.calls[0]["user"]
    assert "vault://" not in sent and "confirmed_by" not in sent and "APR-1" not in sent
    assert "declared_birthdate" in sent and "holder_name" in sent


def test_findings_matched_by_ref_not_position():
    def clerk(user):   # answers out of order, only for the last doc
        return {"confidence": 0.9, "needs_human": False, "reason": "", "extractions": [], "findings": [
            {"code": "DATE_INCONSISTENT", "severity": "WARN", "document_ref": "transcript.pdf",
             "message": "issued before certificate", "confidence": 0.9}]}
    r = run_agent({"documents": _docs(), "profile": LAYAL}, reader=StubReader(script=clerk))
    tr = next(d for d in r.data["documents"] if d["type"] == "Transcript")
    assert "DATE_INCONSISTENT" in {f["code"] for f in tr["qc_findings"]}
    assert not next(d for d in r.data["documents"] if d["type"] == "Passport").get("qc_findings")


# ---------------------------------------------------------------- 6. through the spine
def test_through_the_spine_layal_passes_a_stranger_does_not():
    from tests.test_harness_vault import SYRIA_FILES, _case_at_documents, smart_clerk
    cases = CaseStore(bus=EventBus())
    cid, owner = _case_at_documents(cases)

    def vault_clean(user):
        out = smart_clerk(user)
        out["findings"] = []
        for ex in out["extractions"]:
            ex["pages_seen"] = ex.get("pages_expected", ex.get("pages_seen", 1))
        return out
    harness_for("DocumentVaultAgent", reader=StubReader(script=vault_clean))
    harness_for(AGENT, reader=StubReader(script=qc_clerk))
    doc = DocumentService(cases)
    out = doc.ingest(cid, SYRIA_FILES)
    for did in out["to_confirm"]:
        assert doc.confirm_reading(cid, did, actor=owner)["ok"]       # names as printed, in Arabic
    r = doc.validate(cid)
    assert r["ok"] and r["qc"]["qc_status"] == "PASS"
    case = cases.get(cid)
    assert case.status == "DOCUMENTS_VALIDATED"
    assert case.events[-1].data["basis"]["reader"] == "stub"          # provenance in ink
    cert = next(d for d in case.documents.items if d["type"] == "DegreeCertificate")
    assert cert["qc_findings"][0]["code"] == "NAME_SCRIPT_DIFFERS"     # the floor's note stays
    assert any(f["code"] == "NAME_VARIANT" for f in cert["qc_findings"])

    # now a genuine stranger's passport lands in the vault: still a FAIL
    cases2 = CaseStore(bus=EventBus())
    cid2, owner2 = _case_at_documents(cases2)
    files = [dict(f) for f in SYRIA_FILES]
    files[0] = {**files[0], "content": "PASSPORT SYRIAN ARAB REPUBLIC Khalil Nour 1999-01-01"}

    def vault_stranger(user):
        out = vault_clean(user)
        for ex in out["extractions"]:
            if ex["detected_type"] == "Passport":
                ex["holder_name"] = "Nour Khalil"
        return out
    harness_for("DocumentVaultAgent", reader=StubReader(script=vault_stranger))
    doc2 = DocumentService(cases2)
    out2 = doc2.ingest(cid2, files)
    for did in out2["to_confirm"]:
        assert doc2.confirm_reading(cid2, did, actor=owner2)["ok"]
    r2 = doc2.validate(cid2)
    assert not r2["ok"] and r2["qc"]["qc_status"] == "FAIL" and r2["qc"]["failure_code"] == "B"
    assert cases2.get(cid2).status == "REMEDIATION"
