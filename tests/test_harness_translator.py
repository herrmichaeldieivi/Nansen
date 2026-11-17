"""Harness tests — TranslatorAgent (Build 4.3, third harnessed agent).

Failure C in the product's own taxonomy: "Translation problem (rejected /
inconsistent)" — recovery: "re-check name/grades character by character".
That is this chair. What 4.3 proves:
  1. DISPATCH (no translations supplied) is byte-for-byte the old agent.
  2. VERIFY floor, model off: wrong language, empty file, a grade that
     vanished in translation (incl. Arabic-Indic digits), missing attestation,
     suspiciously short translation — all caught deterministically.
  3. AI eyes: an omitted subject line, a name that became a different person,
     a transliteration variant that is NOT a problem.
  4. The AI cannot clear a floor BLOCK; an uncertain AI cannot block.
  5. Garbage / outage => floor.
  6. Through the spine: a rejected pair is recorded (`translation.rejected`,
     Failure C) and the case does NOT advance; a verified pair advances to
     TRANSLATIONS_READY and preflight pairs originals with translations.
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

AGENT = "TranslatorAgent"

ORIGINAL_AR = ("الشهادة الثانوية العامة — الفرع العلمي — الاسم: ليال حداد — تاريخ الميلاد ٢٠٠٢/٠٥/٠١ — "
               "المجموع ٨٢٫٤ — رياضيات ٩٢ — فيزياء ٨٨ — كيمياء ٧٩ — دمشق ٢٠٢٠")
GOOD_DE = ("Allgemeine Hochschulreife (Thanawiyya) — Naturwissenschaftlicher Zweig — Name: Layal Haddad — "
           "geboren 01.05.2002 — Gesamtnote 82.4 — Mathematik 92 — Physik 88 — Chemie 79 — Damaskus 2020 — "
           "Beglaubigte Übersetzung: Die Richtigkeit und Vollständigkeit wird bescheinigt. Vereidigte Übersetzerin DE-042")

DOCS = [
    {"document_id": "c1", "client_ref": "thanawiyya.pdf", "type": "DegreeCertificate", "original_language": "ar",
     "needs_translation": True, "status": "UPLOADED", "content": ORIGINAL_AR},
    {"document_id": "p1", "client_ref": "passport.pdf", "type": "Passport", "original_language": "en",
     "needs_translation": False, "status": "UPLOADED", "content": "PASSPORT Layal Haddad"},
]


def tr(content, **kw):
    return {"document_id": "c1", "type": "DegreeCertificate", "client_ref": "thanawiyya-de.pdf",
            "translator": "DE-042", "content": content, **kw}


def careful_clerk(user):
    """Reads pairs properly: catches an omitted subject, a swapped name; treats
    transliteration as a variant."""
    findings = []
    for p in user["pairs"]:
        o, t, ref = p["original"], p["translation"], p["ref"]
        if "كيمياء" in o and "Chemie" not in t and "Chemistry" not in t:
            findings.append({"code": "TRANSLATION_OMISSION", "severity": "BLOCK", "document_ref": ref,
                             "message": "subject 'Chemistry 79' omitted", "evidence": "كيمياء ٧٩ → (absent)",
                             "confidence": 0.94})
        if "ليال حداد" in o and "Layal Haddad" in t:
            findings.append({"code": "TRANSLATION_NAME_VARIANT", "severity": "INFO", "document_ref": ref,
                             "message": "name transliterated", "evidence": "ليال حداد = Layal Haddad", "confidence": 0.95})
        elif "ليال حداد" in o and "Haddad" not in t:
            findings.append({"code": "TRANSLATION_NAME_MISMATCH", "severity": "BLOCK", "document_ref": ref,
                             "message": "translated name is a different person", "evidence": "ليال حداد → Nour Khalil",
                             "confidence": 0.96})
    return {"confidence": 0.93, "needs_human": False, "reason": "checked pairs", "extractions": [], "findings": findings}


def run_agent(payload, reader=None, config=None):
    harness_for(AGENT, reader=reader if reader is not None else NullReader(), config=config)
    return REGISTRY[AGENT](event_bus=EventBus(), store=None).run(
        AgentContext(application_id="t-app", user_id="t-user", payload=payload))


def _docs():
    return [dict(d) for d in DOCS]


@pytest.fixture(autouse=True)
def _reset():
    yield
    for n in (AGENT, "DocumentVaultAgent", "DocumentQCAgent"):
        harness_for(n, reader=NullReader())


# ---------------------------------------------------------------- 1. dispatch unchanged
def test_dispatch_mode_is_the_old_agent():
    stub = StubReader(script=careful_clerk)
    r = run_agent({"documents": _docs()}, reader=stub)
    assert r.success and r.data["mode"] == "DISPATCH" and stub.calls == []   # no model call
    assert r.data["translations"][0]["certified"] is True and r.data["translations"][0]["status"] == "CERTIFIED"
    assert r.next_events == ["translation.done"]


# ---------------------------------------------------------------- 2. verify floor
def test_floor_good_pair_verifies_with_model_off():
    r = run_agent({"documents": _docs(), "translations": [tr(GOOD_DE)]}, reader=NullReader())
    assert r.success and r.data["mode"] == "VERIFY"
    t = r.data["translations"][0]
    assert t["status"] == "VERIFIED" and t["certified"] is True and t["findings"] == []
    assert r.data["reading"]["reader"] == "none"
    assert r.data["documents"][0]["status"] == "TRANSLATED"


def test_floor_catches_a_vanished_grade_across_digit_systems():
    bad = GOOD_DE.replace("Gesamtnote 82.4", "Gesamtnote 84.2")       # transposed digits
    r = run_agent({"documents": _docs(), "translations": [tr(bad)]}, reader=NullReader())
    assert not r.success and r.data["failure_code"] == "C"
    f = r.data["translations"][0]["findings"][0]
    assert f["code"] == "TRANSLATION_NUMBER_MISMATCH" and "82" in f["message"]
    assert r.data["translations"][0]["status"] == "REJECTED"
    assert r.next_events == ["translation.rejected", "escalation.required"]


def test_floor_wrong_language_blocks():
    r = run_agent({"documents": _docs(), "translations": [tr("Traduction assermentée: Layal Haddad, née 01.05.2002, "
                                                              "moyenne 82.4, mathématiques 92, physique 88, chimie 79, Damas 2020")]},
                  reader=NullReader())
    assert not r.success
    assert any(f["code"] == "TRANSLATION_WRONG_LANGUAGE" for f in r.data["translations"][0]["findings"])


def test_floor_empty_translation_blocks():
    r = run_agent({"documents": _docs(), "translations": [tr("   ")]}, reader=NullReader())
    assert not r.success and r.data["translations"][0]["findings"][0]["code"] == "TRANSLATION_EMPTY"


def test_floor_missing_attestation_is_a_warn_not_a_block():
    naked = GOOD_DE.split(" — Beglaubigte")[0]
    r = run_agent({"documents": _docs(), "translations": [tr(naked)]}, reader=NullReader())
    assert r.success
    t = r.data["translations"][0]
    assert t["status"] == "VERIFIED" and t["certified"] is False
    assert any(f["code"] == "TRANSLATION_UNCERTIFIED" for f in t["findings"])
    # …unless the uploader vouches it is certified (then the WARN is not raised)
    r2 = run_agent({"documents": _docs(), "translations": [tr(naked, certified=True)]}, reader=NullReader())
    assert r2.data["translations"][0]["certified"] is True


def test_floor_partial_translation_warns():
    short = "Zeugnis Haddad 1 5 2002 82 4 92 88 79 2020 beglaubigt"     # digits all there, text gutted
    r = run_agent({"documents": _docs(), "translations": [tr(short)]}, reader=NullReader())
    assert r.success and any(f["code"] == "TRANSLATION_PARTIAL" for f in r.data["translations"][0]["findings"])


def test_orphan_translation_needs_input():
    r = run_agent({"documents": _docs(), "translations": [{"type": "Nope", "content": "x"}]}, reader=NullReader())
    assert r.status.value == "NEEDS_INPUT" and r.data["orphans"] == ["Nope"]


# ---------------------------------------------------------------- 3. eyes
def test_ai_catches_an_omitted_subject_the_floor_cannot():
    omitted = GOOD_DE.replace("Chemie 79", "Physik 79")   # every digit still present: the floor is blind to this
    r = run_agent({"documents": _docs(), "translations": [tr(omitted)]}, reader=StubReader(script=careful_clerk))
    assert not r.success and r.data["failure_code"] == "C"
    codes = {f["code"] for f in r.data["translations"][0]["findings"]}
    assert "TRANSLATION_OMISSION" in codes and "TRANSLATION_NUMBER_MISMATCH" not in codes


def test_ai_variant_is_not_a_problem_and_is_recorded():
    r = run_agent({"documents": _docs(), "translations": [tr(GOOD_DE)]}, reader=StubReader(script=careful_clerk))
    assert r.success
    t = r.data["translations"][0]
    assert t["status"] == "VERIFIED"
    assert any(f["code"] == "TRANSLATION_NAME_VARIANT" and "ليال حداد = Layal Haddad" in f["evidence"] for f in t["findings"])
    assert any("TRANSLATION_NAME_VARIANT" in i for i in r.data["issues"])


def test_ai_catches_a_swapped_name():
    swapped = GOOD_DE.replace("Layal Haddad", "Nour Khalil")
    r = run_agent({"documents": _docs(), "translations": [tr(swapped)]}, reader=StubReader(script=careful_clerk))
    assert not r.success and any(f["code"] == "TRANSLATION_NAME_MISMATCH" for f in r.data["translations"][0]["findings"])


# ---------------------------------------------------------------- 4. leash
def test_ai_cannot_clear_a_floor_block():
    def blesser(user):
        return {"confidence": 0.99, "needs_human": False, "reason": "perfect translation", "extractions": [],
                "findings": [{"code": "TRANSLATION_NUMBER_MISMATCH", "severity": "INFO", "document_ref": "thanawiyya-de.pdf",
                              "message": "rounding, fine", "confidence": 0.99}]}
    bad = GOOD_DE.replace("Gesamtnote 82.4", "Gesamtnote 84.2")
    r = run_agent({"documents": _docs(), "translations": [tr(bad)]}, reader=StubReader(script=blesser))
    assert not r.success and r.data["translations"][0]["findings"][0]["severity"] == "BLOCK"


def test_uncertain_ai_cannot_block():
    def hunch(user):
        return {"confidence": 0.9, "needs_human": False, "reason": "", "extractions": [],
                "findings": [{"code": "TRANSLATION_OMISSION", "severity": "BLOCK", "document_ref": "thanawiyya-de.pdf",
                              "message": "maybe a seal is missing", "confidence": 0.3}]}
    r = run_agent({"documents": _docs(), "translations": [tr(GOOD_DE)]}, reader=StubReader(script=hunch),
                  config=HarnessConfig(threshold=0.75))
    assert r.success and r.data["reading"]["needs_human"] is True
    assert r.data["translations"][0]["status"] == "VERIFIED"
    assert any("downgraded" in i for i in r.data["issues"])


# ---------------------------------------------------------------- 5. degrade
@pytest.mark.parametrize("bad", ["", "not json", "{\"findings\": 3}"])
def test_garbage_is_the_floor(bad):
    r = run_agent({"documents": _docs(), "translations": [tr(GOOD_DE)]}, reader=StubReader(default=bad))
    assert r.success and r.data["reading"]["reader"] == "none" and r.data["reading"]["provenance"]["fallback"]


def test_outage_is_the_floor():
    bad = GOOD_DE.replace("Gesamtnote 82.4", "Gesamtnote 84.2")
    r = run_agent({"documents": _docs(), "translations": [tr(bad)]}, reader=StubReader(fail=True))
    assert not r.success and r.data["reading"]["reader"] == "none"


def test_model_sees_pairs_only():
    stub = StubReader(script=careful_clerk)
    docs = _docs()
    docs[0]["reading"] = {"proposed": {"grade": "82.4%"}, "confirmed_by": "student:S"}
    docs[0]["file_url"] = "vault://secret"
    run_agent({"documents": docs, "translations": [tr(GOOD_DE)], "approvals": ["APR-9"]}, reader=stub)
    sent = stub.calls[0]["user"]
    assert "vault://" not in sent and "confirmed_by" not in sent and "APR-9" not in sent
    assert "pairs" in sent and "PASSPORT" not in sent        # only pairs, not untranslated docs


# ---------------------------------------------------------------- 6. through the spine
def _to_validated(cases):
    from tests.test_harness_vault import SYRIA_FILES, _case_at_documents, smart_clerk
    cid, owner = _case_at_documents(cases)

    def vault_clean(user):
        out = smart_clerk(user)
        out["findings"] = []
        for ex in out["extractions"]:
            ex["pages_seen"] = ex.get("pages_expected", ex.get("pages_seen", 1))
        return out
    harness_for("DocumentVaultAgent", reader=StubReader(script=vault_clean))
    files = [dict(f) for f in SYRIA_FILES]
    files[1]["content"] = ORIGINAL_AR       # real original text on the certificate
    doc = DocumentService(cases)
    out = doc.ingest(cid, files)
    for d in cases.get(cid).documents.items:
        if d.get("reading"):
            take = dict(d["reading"]["proposed"])
            if d["original_language"] == "ar":
                take["holder_name"] = "Layal Haddad"
            assert doc.confirm_reading(cid, d["document_id"], actor=owner, accept=take)["ok"]
    assert doc.validate(cid)["ok"]
    assert cases.get(cid).status == "DOCUMENTS_VALIDATED"
    return cid, owner, doc


def _uploads(case, cert_text, others_ok=True):
    ups = []
    for d in case.documents.items:
        if not d.get("needs_translation"):
            continue
        if d["type"] == "DegreeCertificate":
            ups.append({"document_id": d["document_id"], "type": d["type"], "content": cert_text, "translator": "DE-042"})
        elif others_ok:
            ups.append({"document_id": d["document_id"], "type": d["type"], "translator": "DE-042",
                        "content": f"Beglaubigte Übersetzung des Dokuments {d['type']}: Layal Haddad — "
                                   f"{d.get('content', '')} — Richtigkeit und Vollständigkeit bescheinigt, vereidigt"})
    return ups


def test_spine_rejected_pair_is_recorded_and_case_does_not_advance():
    cases = CaseStore(bus=EventBus())
    cid, owner, doc = _to_validated(cases)
    harness_for(AGENT, reader=StubReader(script=careful_clerk))
    bad = GOOD_DE.replace("Gesamtnote 82.4", "Gesamtnote 84.2")
    v_before = cases.get(cid).version
    r = doc.translate(cid, translations=_uploads(cases.get(cid), bad))
    assert not r["ok"] and r["failure_code"] == "C"
    case = cases.get(cid)
    assert case.status == "DOCUMENTS_VALIDATED"                 # did not move
    assert case.version == v_before + 1                          # but the rejection IS on the ledger
    ev = case.events[-1]
    assert ev.event == "translation.rejected" and ev.data["basis"]["mode"] == "VERIFY"
    assert ev.data["basis"]["reader"] == "stub" and ev.data["basis"]["blocking"]
    rej = [t for t in case.documents.translations if t["status"] == "REJECTED"]
    assert len(rej) == 1 and rej[0]["type"] == "DegreeCertificate"
    assert rej[0]["findings"][0]["code"] == "TRANSLATION_NUMBER_MISMATCH"
    ok = [t for t in case.documents.translations if t["status"] == "VERIFIED"]
    assert len(ok) == 1 and ok[0]["type"] == "Transcript"      # the good pair is recorded as verified


def test_spine_verified_pairs_advance_and_preflight_pairs_them():
    cases = CaseStore(bus=EventBus())
    cid, owner, doc = _to_validated(cases)
    harness_for(AGENT, reader=StubReader(script=careful_clerk))
    r = doc.translate(cid, translations=_uploads(cases.get(cid), GOOD_DE))
    assert r["ok"], r.get("error")
    case = cases.get(cid)
    assert case.status == "TRANSLATIONS_READY"
    assert all(t["status"] == "VERIFIED" for t in case.documents.translations)
    assert case.events[-1].data["basis"]["prompt_version"]       # provenance in ink
    # every translated original now points at its verified translation
    for d in case.documents.items:
        if d.get("needs_translation"):
            assert d["status"] == "TRANSLATED" and d["translation_id"]
    assert doc.validate(cid)["ok"] and cases.get(cid).status == "APPLICATION_READY"


def test_spine_dispatch_path_unchanged_for_existing_callers():
    cases = CaseStore(bus=EventBus())
    cid, owner, doc = _to_validated(cases)
    r = doc.translate(cid)                                       # no uploads: dispatch, as Build 3
    assert r["ok"] and cases.get(cid).status == "TRANSLATIONS_READY"
    assert cases.get(cid).events[-1].data["basis"]["mode"] == "DISPATCH"
