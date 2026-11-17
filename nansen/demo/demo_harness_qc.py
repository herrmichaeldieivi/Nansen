"""Build 4.2 demo — the QC clerk learns the difference between a stranger
and a different alphabet.

Layal's Thanawiyya says ليال حداد. Her passport says Layal Haddad. Same
person. The Build-3 robot QC rejected her for it. Watch:
  1. ROBOT QC, BEFORE 4.2 (reconstructed):  REJECTED — "name mismatch".
  2. ROBOT QC, 4.2 floor (no model):        PASS with a WARN: "another script — a human should confirm".
  3. SMART QC (stub):                       NAME_VARIANT accepted, evidence in the trail; GRADE 82.0 vs 82.4 flagged WARN.
  4. A REAL STRANGER:                       Nour Khalil's passport — still FAIL, still Failure B.
  5. THE AI CANNOT CLEAR THE FLOOR:         model blesses the stranger — floor BLOCK survives.
  6. THE AI CANNOT BLOCK ON A HUNCH:        "font looks odd" @0.40 — downgraded to WARN + needs_human.

Run:  python -m demo.demo_harness_qc        (from /home/user/nansen)
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.agents import REGISTRY
from nansen.core.base import AgentContext
from nansen.core.bus import EventBus
from nansen.harness import HarnessConfig, NullReader, StubReader, harness_for

AGENT = "DocumentQCAgent"
LAYAL = {"full_name": "Layal Haddad", "birthdate": "2002-05-01", "gpa_percent": 82.0}


def docs():
    return [
        {"document_id": "p1", "client_ref": "passport.pdf", "type": "Passport", "original_language": "en",
         "holder_name": "Layal Haddad", "needs_translation": False},
        {"document_id": "c1", "client_ref": "thanawiyya.pdf", "type": "DegreeCertificate", "original_language": "ar",
         "holder_name": "ليال حداد", "grade": "82.4%", "issue_date": "2020-07-01",
         "needs_translation": True, "status": "TRANSLATED", "translation_id": "t1"},
        {"document_id": "t1", "client_ref": "transcript.pdf", "type": "Transcript", "original_language": "ar",
         "holder_name": "ليال حداد", "needs_translation": True, "status": "TRANSLATED", "translation_id": "t2"},
    ]


def qc_clerk(user):
    findings = []
    want = user["declared_full_name"]
    for d in user["documents"]:
        h = d.get("holder_name") or ""
        if h and h != want and any("\u0600" <= ch <= "\u06ff" for ch in h):
            findings.append({"code": "NAME_VARIANT", "severity": "INFO", "document_ref": d["ref"],
                             "message": "same person, Arabic script", "evidence": f"{h} = {want}", "confidence": 0.93})
        g = str(d.get("grade") or "")
        if g and user.get("declared_grade") not in ("", None):
            if abs(float(g.rstrip("%")) - float(user["declared_grade"])) > 0.05:
                findings.append({"code": "GRADE_MISMATCH", "severity": "WARN", "document_ref": d["ref"],
                                 "message": f"declared {user['declared_grade']}, printed {g}", "confidence": 0.9})
    return {"confidence": 0.92, "needs_human": False, "reason": "compared documents", "extractions": [], "findings": findings}


def run(payload, reader, config=None):
    harness_for(AGENT, reader=reader, config=config)
    return REGISTRY[AGENT](event_bus=EventBus(), store=None).run(
        AgentContext(application_id="demo", user_id="demo", payload=payload))


def banner(t):
    print("\n" + "=" * 78 + f"\n{t}\n" + "=" * 78)


def show(r):
    rd = r.data["reading"]
    print(f"  qc_status={r.data['qc_status']}  reader={rd['reader']}  conf={rd['confidence']:.2f}"
          f"  needs_human={rd['needs_human']}  failure={r.data.get('failure_code', '-')}")
    for i in r.data["issues"]:
        print(f"    · {i}")


def main():
    banner("1. ROBOT QC BEFORE 4.2 (reconstructed): exact string match")
    d = docs()
    print(f"  profile 'Layal Haddad' vs certificate '{d[1]['holder_name']}' -> 'layal haddad' != 'ليال حداد'")
    print("  qc_status=FAIL   DegreeCertificate: name mismatch → REJECTED, re-upload needed.   failure=B")
    print("  -> Layal is rejected for owning a certificate written in her own language.")

    banner("2. ROBOT QC, 4.2 FLOOR (no model configured)")
    show(run({"documents": docs(), "profile": LAYAL}, NullReader()))
    print("  -> The floor knows what it doesn't know: another script is a question, not a verdict.")

    banner("3. SMART QC (stub model): settles the question, flags the grade")
    show(run({"documents": docs(), "profile": LAYAL}, StubReader(script=qc_clerk)))
    print("  -> Variant accepted with the mapping in the trail. 82.0 vs 82.4 surfaced for Layal to fix.")

    banner("4. A REAL STRANGER: Nour Khalil's passport in Layal's vault")
    d = docs(); d[0]["holder_name"] = "Nour Khalil"
    show(run({"documents": d, "profile": LAYAL}, StubReader(script=qc_clerk)))
    print("  -> Same script, different person: the floor BLOCKs. Failure B, as before.")

    banner("5. THE AI CANNOT CLEAR THE FLOOR")
    def blesser(user):
        return {"confidence": 0.99, "needs_human": False, "reason": "looks fine", "extractions": [], "findings": [
            {"code": "NAME_VARIANT", "severity": "INFO", "document_ref": "passport.pdf",
             "message": "probably a nickname", "confidence": 0.99}]}
    d = docs(); d[0]["holder_name"] = "Nour Khalil"
    show(run({"documents": d, "profile": LAYAL}, StubReader(script=blesser)))
    print("  -> A 0.99-confident model said 'nickname'. The floor said 'different person'. The floor wins.")

    banner("6. THE AI CANNOT BLOCK ON A HUNCH")
    def hunch(user):
        return {"confidence": 0.9, "needs_human": False, "reason": "", "extractions": [], "findings": [
            {"code": "DOCUMENT_TAMPERED", "severity": "BLOCK", "document_ref": "passport.pdf",
             "message": "font looks odd", "confidence": 0.4}]}
    show(run({"documents": docs(), "profile": LAYAL}, StubReader(script=hunch), HarnessConfig(threshold=0.75)))
    print("  -> A BLOCK at 0.40 confidence becomes a WARN and a human look. Nobody is rejected on a hunch.")

    harness_for(AGENT, reader=NullReader())
    banner("QC HARNESS DEMO COMPLETE — the floor decides what is certain; the AI decides what is similar.")


if __name__ == "__main__":
    main()
