"""Harness tests — DocumentVaultAgent (Build 4.1, first harnessed agent).

What is proven here, in the bank's words:
  1. The robot floor runs no matter what (model off => identical behaviour).
  2. The AI opens the envelope: Layal's missing page and a mislabeled
     passport are CAUGHT and the document goes on HOLD.
  3. Doubt is a first-class outcome (low confidence => needs_human).
  4. The AI can only ADD findings, never remove the robot's.
  5. Garbage / crashing / slow model => graceful fallback, never an error.
  6. THE VAULT HOLDS: nobody — not a service, not a delegate, not the agent —
     can copy an AI reading onto the record. Only student:{owner}, via
     confirmation, and that confirmation is write-once. (R-AI-ADVISORY)
  7. Provenance is in ink: reader, model, prompt version, confidence, and
     who confirmed, all on the ledger.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.agents import REGISTRY
from nansen.core.base import AgentContext
from nansen.core.bus import EventBus
from nansen.core.case import CaseMutation, MutationKind
from nansen.core.case_store import CaseStore, SpineRejected
from nansen.harness import (Finding, Harness, HarnessConfig, NullReader, Severity,
                            StubReader, harness_for)
from nansen.services.documents import DocumentService
from nansen.services.eligibility import EligibilityService

AGENT = "DocumentVaultAgent"

LAYAL_FILES = [
    {"name": "passport.pdf", "type": "Passport", "language": "en", "certified": True,
     "content": "PASSPORT SYRIAN ARAB REPUBLIC Haddad Layal 2002-05-01 exp 2031"},
    {"name": "thanawiyya.pdf", "type": "DegreeCertificate", "language": "ar",
     "content": "الشهادة الثانوية العامة  ليال حداد  82.4  دمشق 2020  [page 1 of 2]"},
    {"name": "transcript.pdf", "type": "Transcript", "language": "ar",
     "content": "كشف علامات ليال حداد رياضيات فيزياء [page 1 of 1]"},
    {"name": "testdaf.pdf", "type": "LanguageCertificate", "language": "de",
     "content": "TestDaF Zeugnis Layal Haddad TDN 4 4 4 4"},
    {"name": "cv.pdf", "type": "CV", "language": "en", "content": "Layal Haddad — CV"},
]


def smart_clerk(user: dict) -> dict:
    """A scripted 'model' that behaves like a good clerk on Layal's bundle:
    finds the missing page on the Thanawiyya and reads the grade."""
    ex, findings = [], []
    for d in user["documents"]:
        ref, c = d["ref"], d["content"]
        if "PASSPORT" in c:
            ex.append({"detected_type": "Passport", "language": "en", "holder_name": "Layal Haddad",
                       "issuer": "Syrian Arab Republic", "pages_seen": 1, "pages_expected": 1,
                       "has_official_stamp": True, "confidence": 0.97})
        elif "الثانوية" in c:
            ex.append({"detected_type": "DegreeCertificate", "language": "ar", "holder_name": "ليال حداد",
                       "issuer": "Ministry of Education, Damascus", "issue_date": "2020-07-01",
                       "grade": "82.4%", "pages_seen": 1, "pages_expected": 2,
                       "has_official_stamp": True, "has_signature": False, "confidence": 0.88})
            findings.append({"code": "MISSING_PAGE", "severity": "BLOCK", "document_ref": ref,
                             "message": "page 2 of 2 (signature block) not in scan",
                             "evidence": "[page 1 of 2] footer, no page 2", "confidence": 0.9})
        elif "كشف" in c:
            ex.append({"detected_type": "Transcript", "language": "ar", "holder_name": "ليال حداد",
                       "pages_seen": 1, "pages_expected": 1, "confidence": 0.9})
        elif "TestDaF" in c:
            ex.append({"detected_type": "LanguageCertificate", "language": "de",
                       "holder_name": "Layal Haddad", "grade": "TDN 4", "confidence": 0.95})
        else:
            ex.append({"detected_type": "CV", "language": "en", "confidence": 0.8})
    return {"confidence": 0.9, "needs_human": False, "reason": "read 5 documents",
            "extractions": ex, "findings": findings}


def run_agent(payload, reader=None, config=None):
    harness_for(AGENT, reader=reader if reader is not None else NullReader(), config=config)
    ag = REGISTRY[AGENT](event_bus=EventBus(), store=None)
    return ag.run(AgentContext(application_id="t-app", user_id="t-user", payload=payload))


@pytest.fixture(autouse=True)
def _reset_harness():
    yield
    harness_for(AGENT, reader=NullReader())  # never leak a stub into other tests
    harness_for("DocumentQCAgent", reader=NullReader())


# ---------------------------------------------------------------- 1. floor
def test_model_off_is_the_old_robot_exactly():
    r = run_agent({"files": LAYAL_FILES, "route": "UNI_ASSIST"}, reader=NullReader())
    assert r.success
    assert r.data["reading"]["reader"] == "none" and r.data["reading"]["ok"] is False
    assert r.data["checklist"]["missing"] == []          # 5 required, 5 declared
    assert all("reading" not in d for d in r.data["documents"])
    assert r.next_events == ["documents.collected"]


def test_no_files_no_model_call():
    stub = StubReader(script=smart_clerk)
    r = run_agent({"files": [], "route": "UNI_ASSIST"}, reader=stub)
    assert stub.calls == [] and r.data["reading"] is None


# ---------------------------------------------------------------- 2. eyes
def test_smart_clerk_catches_layals_missing_page():
    r = run_agent({"files": LAYAL_FILES, "route": "UNI_ASSIST",
                   "profile": {"full_name": "Layal Haddad"}}, reader=StubReader(script=smart_clerk))
    assert r.success
    rd = r.data["reading"]
    assert rd["reader"] == "stub" and rd["ok"] and not rd["needs_human"]
    assert rd["blocking"] == ["thanawiyya.pdf: MISSING_PAGE"]
    cert = next(d for d in r.data["documents"] if d["type"] == "DegreeCertificate")
    assert cert["status"] == "HOLD"
    assert cert["findings"][0]["code"] == "MISSING_PAGE"
    # the AI read the grade — but ONLY as a proposal
    assert cert["reading"]["proposed"]["grade"] == "82.4%"
    assert cert["reading"]["confirmed"] is False
    assert "grade" not in cert                       # nothing copied onto the record
    # a held doc does not satisfy the checklist
    assert "DegreeCertificate" in r.data["checklist"]["missing"]
    assert r.data["checklist"]["held"] == ["DegreeCertificate"]
    assert r.next_events == ["documents.partial"]
    assert "MISSING_PAGE" in r.summary


def test_mislabeled_passport_is_flagged_not_silently_filed():
    def clerk(user):
        return {"confidence": 0.93, "needs_human": False, "reason": "",
                "extractions": [{"detected_type": "Passport", "language": "en", "confidence": 0.93}],
                "findings": [{"code": "LABEL_MISMATCH", "severity": "BLOCK", "document_ref": "x.pdf",
                              "message": "declared Transcript, content is a passport", "confidence": 0.93}]}
    files = [{"name": "x.pdf", "type": "Transcript", "language": "en", "content": "PASSPORT ..."}]
    r = run_agent({"files": files, "route": "UNI_ASSIST"}, reader=StubReader(script=clerk))
    d = r.data["documents"][0]
    assert d["status"] == "HOLD" and d["reading"]["label_mismatch"] is True
    assert d["type"] == "Transcript"                 # declared label untouched: it's a proposal
    assert "Transcript" in r.data["checklist"]["missing"]


# ---------------------------------------------------------------- 3. doubt
def test_low_confidence_forces_needs_human():
    stub = StubReader(default={"confidence": 0.4, "needs_human": False, "reason": "blurry",
                               "extractions": [], "findings": []})
    r = run_agent({"files": LAYAL_FILES[:1], "route": "DIRECT"}, reader=stub,
                  config=HarnessConfig(threshold=0.75))
    assert r.data["reading"]["needs_human"] is True
    assert "threshold" in r.data["reading"]["reason"]
    assert "NEEDS HUMAN" in r.summary


# ---------------------------------------------------------------- 4. floor is inviolable
def test_ai_can_add_findings_but_never_remove_the_floor():
    h = Harness(reader=StubReader(default={"confidence": 0.99, "needs_human": False,
                                           "extractions": [], "findings": [
                                               {"code": "EMPTY_FILE", "severity": "INFO",
                                                "document_ref": "a.pdf", "message": "fine, really"},
                                               {"code": "ILLEGIBLE", "severity": "WARN",
                                                "document_ref": "a.pdf"}]}))
    floor = [Finding(code="EMPTY_FILE", severity=Severity.BLOCK, document_ref="a.pdf",
                     message="empty upload", confidence=1.0)]
    rd = h.read("document.read", {"documents": []}, floor=floor)
    codes = [(f.code, f.severity.value) for f in rd.findings]
    assert ("EMPTY_FILE", "BLOCK") in codes          # floor kept, at BLOCK
    assert ("EMPTY_FILE", "INFO") not in codes       # AI's downgrade attempt ignored
    assert ("ILLEGIBLE", "WARN") in codes            # AI's addition accepted
    assert rd.provenance["floor_findings"] == 1 and rd.provenance["ai_findings"] == 1


def test_empty_upload_is_a_floor_block_even_with_model_off():
    files = [{"name": "blank.pdf", "type": "Passport", "language": "en", "content": "   "}]
    r = run_agent({"files": files, "route": "DIRECT"}, reader=NullReader())
    assert r.data["documents"][0]["status"] == "HOLD"
    assert r.data["reading"]["reader"] == "none"     # no AI needed for this one


# ---------------------------------------------------------------- 5. degrade, never fail
@pytest.mark.parametrize("bad", ["", "not json at all", "{\"confidence\": \"lots\"}",
                                 "```json\n{\"findings\": \"nope\"}\n```", "[1,2,3]"])
def test_garbage_model_output_falls_back_to_floor(bad):
    r = run_agent({"files": LAYAL_FILES, "route": "UNI_ASSIST"}, reader=StubReader(default=bad))
    assert r.success and r.data["reading"]["reader"] == "none"
    assert r.data["reading"]["provenance"]["fallback"] is True
    assert r.data["checklist"]["missing"] == []      # robot result stands


def test_reader_outage_falls_back_to_floor():
    r = run_agent({"files": LAYAL_FILES, "route": "UNI_ASSIST"}, reader=StubReader(fail=True))
    assert r.success and "reader unavailable" in r.data["reading"]["reason"]


def test_crashing_reader_falls_back_to_floor():
    class Boom:
        name, model_id = "boom", "boom-1"

        def complete(self, system, user, timeout_s):
            raise RuntimeError("segfault in the eyes")
    r = run_agent({"files": LAYAL_FILES, "route": "UNI_ASSIST"}, reader=Boom())
    assert r.success and "reader error" in r.data["reading"]["reason"]


def test_fenced_json_is_accepted():
    fenced = "Sure! Here you go:\n```json\n" + __import__("json").dumps(
        {"confidence": 0.9, "needs_human": False, "extractions": [], "findings": []}) + "\n```"
    r = run_agent({"files": LAYAL_FILES[:1], "route": "DIRECT"}, reader=StubReader(default=fenced))
    assert r.data["reading"]["ok"] is True


def test_model_never_sees_the_case_only_the_files():
    stub = StubReader(script=smart_clerk)
    run_agent({"files": LAYAL_FILES, "route": "UNI_ASSIST", "profile": {"full_name": "Layal Haddad"},
               "prior_documents": [{"type": "X", "secret": "ledger"}]}, reader=stub)
    sent = stub.calls[0]["user"]
    assert "ledger" not in sent and "prior_documents" not in sent and "approvals" not in sent
    assert "declared_full_name" in sent


# ---------------------------------------------------------------- 6. THE VAULT HOLDS
def _case_at_documents(cases: CaseStore):
    cid = cases.create(student={"full_name": "Layal Haddad", "education_country": "Syria",
                                "gpa_percent": 82.0}, programme_id="tu-berlin-bsc-cs").case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    el = EligibilityService(cases)
    el.assess(cid, {"country": "Syria", "title": "Al-Shahada Al-Thanawiyya", "gpa_percent": 82.0})
    el.discover(cid, field="Computer Science")
    el.select(cid, "tu-berlin-bsc-cs")
    el.record_language_profile(cid, german_level="B2", english_level="B2", german_test="TestDaF 4x4")
    el.check_language(cid)
    el.classify(cid)
    el.confirm_route(cid, lambda ap: owner)
    return cid, owner


SYRIA_FILES = LAYAL_FILES + [{"name": "school.pdf", "type": "School recognition evidence",
                              "language": "ar", "content": "اعتراف بالمدرسة"}]


def test_service_ingest_carries_reading_and_hold_through_the_spine():
    cases = CaseStore(bus=EventBus())
    cid, owner = _case_at_documents(cases)
    harness_for(AGENT, reader=StubReader(script=smart_clerk))
    doc = DocumentService(cases)
    out = doc.ingest(cid, SYRIA_FILES)
    assert out["ok"] and out["reading"]["reader"] == "stub"
    assert [h["type"] for h in out["holds"]] == ["DegreeCertificate"]
    case = cases.get(cid)
    assert case.status == "DOCUMENTS_REQUIRED"        # held doc => partial, not collected
    ev = case.events[-1]
    assert ev.data["basis"]["reader"] == "stub" and ev.data["basis"]["blocking"] == ["thanawiyya.pdf: MISSING_PAGE"]
    assert ev.data["basis"]["prompt_version"]        # provenance in ink


def test_nobody_but_the_owner_can_confirm_and_only_once():
    cases = CaseStore(bus=EventBus())
    cid, owner = _case_at_documents(cases)
    harness_for(AGENT, reader=StubReader(script=smart_clerk))
    doc = DocumentService(cases)
    doc.ingest(cid, SYRIA_FILES)
    cert = next(d for d in cases.get(cid).documents.items if d["type"] == "DegreeCertificate")
    did = cert["document_id"]

    # (i) a SERVICE trying to confirm: rejected by the spine, R-AI-ADVISORY
    r = doc.confirm_reading(cid, did, actor="svc:documents")
    assert not r["ok"] and r["details"]["rule"] == "R-AI-ADVISORY"

    # (ii) a granted DELEGATE trying to confirm: rejected too (confirmation is the owner's act)
    case = cases.get(cid)
    cases.apply(CaseMutation(case_id=cid, actor=owner, kind=MutationKind.PATCH, event="case.noted",
                             patch={"grants": [{"delegate_id": "mom", "granted_at": "2026-01-01",
                                                "granted_by": owner}]},
                             expected_version=case.version))
    r = doc.confirm_reading(cid, did, actor="delegate:mom")
    assert not r["ok"] and r["details"]["rule"] == "R-AI-ADVISORY"

    # (iii) the OWNER confirms, correcting the grade the clerk read
    r = doc.confirm_reading(cid, did, actor=owner, accept={"grade": "82.0%", "holder_name": "Layal Haddad"})
    assert r["ok"], r.get("error")
    d = next(x for x in r["case"].documents.items if x["document_id"] == did)
    assert d["grade"] == "82.0%" and d["holder_name"] == "Layal Haddad"
    assert d["reading"]["confirmed"] and d["reading"]["confirmed_by"] == owner
    # both differ from what the clerk read (82.4%, Arabic-script name): trail records both
    assert d["reading"]["corrections"] == {"grade": "82.0%", "holder_name": "Layal Haddad"}
    assert d["reading"]["proposed"]["grade"] == "82.4%"        # the AI's original stays visible
    assert r["case"].events[-1].event == "documents.reading_confirmed"
    assert r["case"].events[-1].actor == owner

    # (iv) write-once: not even the owner can re-confirm or re-attribute
    r2 = doc.confirm_reading(cid, did, actor=owner)
    assert not r2["ok"] and "write-once" in r2["error"]
    case = cases.get(cid)
    items = [dict(x) for x in case.documents.items]
    tgt = next(x for x in items if x["document_id"] == did)
    tgt["reading"] = {**tgt["reading"], "confirmed_by": "svc:documents"}
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(case_id=cid, actor=owner, kind=MutationKind.PATCH, event="case.noted",
                                 patch={"documents.items": items}, expected_version=case.version))
    assert e.value.details["rule"] == "R-AI-ADVISORY"


def test_raw_patch_cannot_copy_ai_value_onto_record():
    """The agent/service path is convenience. Prove the SPINE is the authority:
    a raw PATCH that copies the proposed grade onto the doc, with no
    confirmation, dies at R-AI-ADVISORY regardless of who sends it."""
    cases = CaseStore(bus=EventBus())
    cid, owner = _case_at_documents(cases)
    harness_for(AGENT, reader=StubReader(script=smart_clerk))
    DocumentService(cases).ingest(cid, SYRIA_FILES)
    case = cases.get(cid)
    for actor in (f"svc:documents", owner):
        items = [dict(x) for x in case.documents.items]
        cert = next(x for x in items if x["type"] == "DegreeCertificate")
        cert["grade"] = cert["reading"]["proposed"]["grade"]     # copy without confirming
        with pytest.raises(SpineRejected) as e:
            cases.apply(CaseMutation(case_id=cid, actor=actor, kind=MutationKind.PATCH,
                                     event="case.noted", patch={"documents.items": items},
                                     expected_version=case.version))
        assert e.value.details["rule"] == "R-AI-ADVISORY", actor


def test_reading_cannot_be_born_confirmed_by_a_service():
    cases = CaseStore(bus=EventBus())
    cid, owner = _case_at_documents(cases)
    harness_for(AGENT, reader=StubReader(script=smart_clerk))
    DocumentService(cases).ingest(cid, SYRIA_FILES)
    case = cases.get(cid)
    items = [dict(x) for x in case.documents.items]
    cert = next(x for x in items if x["type"] == "DegreeCertificate")
    cert["reading"] = {**cert["reading"], "confirmed": True, "confirmed_by": "svc:documents",
                       "confirmed_at": "2026-09-06T00:00:00Z"}
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(case_id=cid, actor="svc:documents", kind=MutationKind.PATCH,
                                 event="case.noted", patch={"documents.items": items},
                                 expected_version=case.version))
    assert e.value.details["rule"] == "R-AI-ADVISORY"


def test_hold_resolution_reingests_and_supersedes_never_deletes():
    cases = CaseStore(bus=EventBus())
    cid, owner = _case_at_documents(cases)
    harness_for(AGENT, reader=StubReader(script=smart_clerk))
    doc = DocumentService(cases)
    doc.ingest(cid, SYRIA_FILES)
    held = next(d for d in cases.get(cid).documents.items if d["status"] == "HOLD")
    # Layal re-scans both pages: the clerk no longer sees a missing page
    fixed = {"name": "thanawiyya-full.pdf", "type": "DegreeCertificate", "language": "ar",
             "content": "الشهادة الثانوية العامة ليال حداد 82.4 دمشق 2020 [page 1 of 2] ... [page 2 of 2] signed"}

    def clerk_ok(user):
        out = smart_clerk(user)
        out["findings"] = []
        for ex in out["extractions"]:
            ex["pages_seen"] = ex.get("pages_expected", 1)
            ex["has_signature"] = True
        return out
    harness_for(AGENT, reader=StubReader(script=clerk_ok))
    out = doc.resolve_hold(cid, held["document_id"], actor=owner, replacement=fixed)
    assert out["ok"] and out["holds"] == []
    case = cases.get(cid)
    statuses = {d["document_id"]: d["status"] for d in case.documents.items}
    assert statuses[held["document_id"]] == "SUPERSEDED"      # history kept
    assert case.status == "DOCUMENTS_COLLECTED"               # now complete
    assert case.documents.checklist["missing"] == []


def test_full_flow_to_application_ready_with_smart_clerk():
    """Happy path: no holds, confirm all readings, the rest of the pipeline is untouched."""
    cases = CaseStore(bus=EventBus())
    cid, owner = _case_at_documents(cases)

    def clerk_clean(user):          # a complete scan: both pages seen, no findings
        out = smart_clerk(user)
        out["findings"] = []
        for ex in out["extractions"]:
            ex["pages_seen"] = ex.get("pages_expected", ex.get("pages_seen", 1))
            ex["has_signature"] = True
        return out
    harness_for(AGENT, reader=StubReader(script=clerk_clean))
    doc = DocumentService(cases)
    out = doc.ingest(cid, SYRIA_FILES)
    assert out["ok"] and cases.get(cid).status == "DOCUMENTS_COLLECTED"
    for d in cases.get(cid).documents.items:
        if not d.get("reading"):
            continue
        take = dict(d["reading"]["proposed"])
        if d["original_language"] == "ar":   # "confirm name as on passport" — a correction, kept in the trail
            take["holder_name"] = "Layal Haddad"
        assert doc.confirm_reading(cid, d["document_id"], actor=owner, accept=take)["ok"]
    assert doc.validate(cid)["ok"]
    assert doc.translate(cid)["ok"]
    assert doc.validate(cid)["ok"]
    assert cases.get(cid).status == "APPLICATION_READY"
    # provenance survives to the end: every doc knows which eyes read it and who agreed
    for d in cases.get(cid).documents.items:
        if d.get("reading"):
            assert d["reading"]["reader"] == "stub" and d["reading"]["confirmed_by"] == owner


def test_cross_script_name_is_not_a_mismatch__exposed_by_4_1_fixed_by_4_2():
    """4.1 exposed this: the smart clerk reads the Arabic name off the Thanawiyya,
    Layal confirms it AS PRINTED, and the robot QC rejected her for it.
    4.2: the QC floor marks a cross-script name as NAME_SCRIPT_DIFFERS (WARN);
    the harnessed QC reader settles it as NAME_VARIANT. She passes."""
    cases = CaseStore(bus=EventBus())
    cid, owner = _case_at_documents(cases)

    def clerk_clean(user):
        out = smart_clerk(user)
        out["findings"] = []
        for ex in out["extractions"]:
            ex["pages_seen"] = ex.get("pages_expected", ex.get("pages_seen", 1))
        return out
    harness_for(AGENT, reader=StubReader(script=clerk_clean))
    from tests.test_harness_qc import qc_clerk
    harness_for("DocumentQCAgent", reader=StubReader(script=qc_clerk))
    doc = DocumentService(cases)
    out = doc.ingest(cid, SYRIA_FILES)
    for did in out["to_confirm"]:
        assert doc.confirm_reading(cid, did, actor=owner)["ok"]   # as printed, incl. Arabic name
    r = doc.validate(cid)
    assert r["ok"], r.get("qc")
    assert any("name variant accepted" in i for i in r["qc"]["issues"])
    harness_for("DocumentQCAgent", reader=NullReader())
