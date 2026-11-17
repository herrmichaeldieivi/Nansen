"""Build 4.3 demo — the Translation clerk checks the pair, character by character.

Failure C in Nansen's own taxonomy: "Translation problem (rejected /
inconsistent)". Layal's sworn translator transposes two digits: 82.4 → 84.2.
Nobody would notice until uni-assist did. Watch:
  1. DISPATCH (Build 3 behaviour, unchanged): translations "done", nothing checked.
  2. VERIFY, floor only (no model): the transposed grade is caught deterministically —
     Arabic-Indic digits and all. Wrong language, empty file, missing seal too.
  3. VERIFY + smart clerk: an omitted subject (all digits present!) is caught;
     the transliterated name is a VARIANT, not a problem.
  4. THE AI CANNOT CLEAR THE FLOOR / CANNOT BLOCK ON A HUNCH.
  5. THROUGH THE SPINE: rejected pair recorded, case does not move; good pair advances.

Run:  python -m demo.demo_harness_translator        (from /home/user/nansen)
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.agents import REGISTRY
from nansen.core.base import AgentContext
from nansen.core.bus import EventBus
from nansen.harness import HarnessConfig, NullReader, StubReader, harness_for

AGENT = "TranslatorAgent"
ORIGINAL_AR = ("الشهادة الثانوية العامة — الفرع العلمي — الاسم: ليال حداد — تاريخ الميلاد ٢٠٠٢/٠٥/٠١ — "
               "المجموع ٨٢٫٤ — رياضيات ٩٢ — فيزياء ٨٨ — كيمياء ٧٩ — دمشق ٢٠٢٠")
GOOD_DE = ("Allgemeine Hochschulreife (Thanawiyya) — Naturwissenschaftlicher Zweig — Name: Layal Haddad — "
           "geboren 01.05.2002 — Gesamtnote 82.4 — Mathematik 92 — Physik 88 — Chemie 79 — Damaskus 2020 — "
           "Beglaubigte Übersetzung: Die Richtigkeit und Vollständigkeit wird bescheinigt. Vereidigte Übersetzerin DE-042")


def docs():
    return [{"document_id": "c1", "client_ref": "thanawiyya.pdf", "type": "DegreeCertificate", "original_language": "ar",
             "needs_translation": True, "status": "UPLOADED", "content": ORIGINAL_AR}]


def tr(content, **kw):
    return {"document_id": "c1", "type": "DegreeCertificate", "client_ref": "thanawiyya-de.pdf", "translator": "DE-042",
            "content": content, **kw}


def clerk(user):
    findings = []
    for p in user["pairs"]:
        o, t, ref = p["original"], p["translation"], p["ref"]
        if "كيمياء" in o and "Chemie" not in t:
            findings.append({"code": "TRANSLATION_OMISSION", "severity": "BLOCK", "document_ref": ref,
                             "message": "subject 'Chemistry 79' omitted", "evidence": "كيمياء ٧٩ → (absent)", "confidence": 0.94})
        if "ليال حداد" in o and "Layal Haddad" in t:
            findings.append({"code": "TRANSLATION_NAME_VARIANT", "severity": "INFO", "document_ref": ref,
                             "message": "name transliterated", "evidence": "ليال حداد = Layal Haddad", "confidence": 0.95})
    return {"confidence": 0.93, "needs_human": False, "reason": "checked pairs", "extractions": [], "findings": findings}


def run(payload, reader, config=None):
    harness_for(AGENT, reader=reader, config=config)
    return REGISTRY[AGENT](event_bus=EventBus(), store=None).run(AgentContext(application_id="demo", user_id="demo", payload=payload))


def banner(t):
    print("\n" + "=" * 78 + f"\n{t}\n" + "=" * 78)


def show(r):
    rd = r.data.get("reading") or {}
    print(f"  mode={r.data.get('mode')}  ok={r.success}  reader={rd.get('reader', '-')}  conf={rd.get('confidence', 0):.2f}"
          f"  needs_human={rd.get('needs_human', False)}  failure={r.data.get('failure_code', '-')}")
    for t in r.data["translations"]:
        print(f"    {t['type']}: {t['status']}  certified={t.get('certified')}")
        for f in t.get("findings", []):
            print(f"      · {f['code']} ({f['severity']}): {f['message']}" + (f"  [{f['evidence']}]" if f.get('evidence') else ""))


def main():
    banner("1. DISPATCH (Build 3, unchanged): send to sworn translator, record CERTIFIED")
    show(run({"documents": docs()}, StubReader(script=clerk)))
    print("  -> Nothing was checked. Nothing could be: there was no translation to read yet.")

    banner("2. VERIFY, floor only (no model): translator transposed 82.4 → 84.2")
    show(run({"documents": docs(), "translations": [tr(GOOD_DE.replace("Gesamtnote 82.4", "Gesamtnote 84.2"))]}, NullReader()))
    print("  -> Digit signature of the ORIGINAL (٨٢٫٤ → 82, 4) not found in the translation. Failure C, deterministically.")

    banner("2b. VERIFY, floor only: French translation / empty file / no seal")
    show(run({"documents": docs(), "translations": [tr("Traduction assermentée: Layal Haddad, née 01.05.2002, moyenne 82.4, "
                                                      "mathématiques 92, physique 88, chimie 79, Damas 2020")]}, NullReader()))
    show(run({"documents": docs(), "translations": [tr(GOOD_DE.split(" — Beglaubigte")[0])]}, NullReader()))
    print("  -> Wrong language BLOCKs. A missing attestation is a WARN (certified=False) — a human decides if it matters.")

    banner("3. VERIFY + smart clerk: 'Chemie 79' became 'Physik 79' — every digit still present")
    show(run({"documents": docs(), "translations": [tr(GOOD_DE.replace("Chemie 79", "Physik 79"))]}, StubReader(script=clerk)))
    print("  -> The floor is blind to this (digits all there). The clerk reads the pair and catches the omission.")
    print("     The name ليال حداد → Layal Haddad is recorded as a VARIANT, not raised as a problem.")

    banner("4. THE LEASH")
    def blesser(user):
        return {"confidence": 0.99, "needs_human": False, "reason": "perfect", "extractions": [],
                "findings": [{"code": "TRANSLATION_NUMBER_MISMATCH", "severity": "INFO", "document_ref": "thanawiyya-de.pdf",
                              "message": "rounding, fine", "confidence": 0.99}]}
    show(run({"documents": docs(), "translations": [tr(GOOD_DE.replace("Gesamtnote 82.4", "Gesamtnote 84.2"))]}, StubReader(script=blesser)))
    print("  -> 0.99 'rounding, fine' vs the floor's BLOCK. The floor wins.")
    def hunch(user):
        return {"confidence": 0.9, "needs_human": False, "reason": "", "extractions": [],
                "findings": [{"code": "TRANSLATION_OMISSION", "severity": "BLOCK", "document_ref": "thanawiyya-de.pdf",
                              "message": "maybe a seal is missing", "confidence": 0.3}]}
    show(run({"documents": docs(), "translations": [tr(GOOD_DE)]}, StubReader(script=hunch), HarnessConfig(threshold=0.75)))
    print("  -> BLOCK at 0.30 → WARN + needs_human. Verified, flagged for a look, nobody re-pays a translator on a hunch.")

    banner("5. THROUGH THE SPINE")
    from tests.test_harness_translator import _to_validated, _uploads  # reuse the journey fixture
    from nansen.core.case_store import CaseStore
    cases = CaseStore(bus=EventBus())
    cid, owner, doc = _to_validated(cases)
    harness_for(AGENT, reader=StubReader(script=clerk))
    v0 = cases.get(cid).version
    r = doc.translate(cid, translations=_uploads(cases.get(cid), GOOD_DE.replace("Gesamtnote 82.4", "Gesamtnote 84.2")))
    c = cases.get(cid)
    print(f"  bad pair:  ok={r['ok']}  status={c.status} (unchanged)  v{v0}→v{c.version}  event={c.events[-1].event}"
          f"  basis={c.events[-1].data['basis']['blocking']}")
    r = doc.translate(cid, translations=_uploads(cases.get(cid), GOOD_DE))
    c = cases.get(cid)
    print(f"  good pair: ok={r['ok']}  status={c.status}  translations on case: "
          + ", ".join(f"{t['type']}={t['status']}" for t in c.documents.translations))
    print("  -> The rejection is in ink (ledger), the case did not move, the fix advanced it. Nothing was overwritten.")

    harness_for(AGENT, reader=NullReader())
    banner("TRANSLATOR HARNESS DEMO COMPLETE — the floor checks the digits; the clerk checks the meaning.")


if __name__ == "__main__":
    main()
