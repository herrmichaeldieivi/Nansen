"""Build 4.1 demo — the smart Filing Clerk, on a leash.

Layal uploads five files. Her Thanawiyya scan is missing page 2 (the
signature block). Watch:
  1. ROBOT ONLY (no model):  files accepted, nobody notices the page.
  2. SMART CLERK (stub):     page caught, doc on HOLD, grade read as PROPOSAL.
  3. THE VAULT HOLDS:        a service tries to bless the AI's reading -> rejected.
  4. LAYAL CONFIRMS:         she corrects the grade; value lands; trail in ink.
  5. RE-SCAN:                hold resolved via full re-intake; old file SUPERSEDED.
  6. MODEL OUTAGE:           garbage output -> robot floor stands, flagged.

Run:  python -m demo.demo_harness_vault        (from /home/user/nansen)
      NANSEN_LLM_URL=... NANSEN_LLM_KEY=... to use a real model instead of the stub.
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.core.bus import EventBus
from nansen.core.case_store import CaseStore
from nansen.harness import HttpLLMReader, NullReader, StubReader, harness_for
from nansen.services.documents import DocumentService
from nansen.services.eligibility import EligibilityService

AGENT = "DocumentVaultAgent"

FILES = [
    {"name": "passport.pdf", "type": "Passport", "language": "en", "certified": True,
     "content": "PASSPORT SYRIAN ARAB REPUBLIC  HADDAD  LAYAL  02 MAY 2002  expiry 2031-03-01"},
    {"name": "thanawiyya.pdf", "type": "DegreeCertificate", "language": "ar",
     "content": "الشهادة الثانوية العامة — الفرع العلمي — ليال حداد — المجموع 82.4% — دمشق 2020 — [page 1 of 2]"},
    {"name": "transcript.pdf", "type": "Transcript", "language": "ar",
     "content": "كشف علامات — ليال حداد — رياضيات 92 فيزياء 88 — [page 1 of 1]"},
    {"name": "testdaf.pdf", "type": "LanguageCertificate", "language": "de",
     "content": "TestDaF-Zeugnis  Layal Haddad  TDN 4 / 4 / 4 / 4  Institut Amman 2026-03"},
    {"name": "cv.pdf", "type": "CV", "language": "en", "content": "Layal Haddad — Curriculum Vitae"},
    {"name": "school.pdf", "type": "School recognition evidence", "language": "ar",
     "content": "وثيقة اعتراف بالمدرسة — دمشق"},
]


def smart_clerk(user: dict) -> dict:
    """Stand-in model. Behaves like a careful clerk on this bundle."""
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
            if "page 2 of 2" not in c:
                findings.append({"code": "MISSING_PAGE", "severity": "BLOCK", "document_ref": ref,
                                 "message": "page 2 of 2 (signature block) is not in the scan",
                                 "evidence": "footer reads [page 1 of 2]; no second page", "confidence": 0.9})
        elif "كشف" in c:
            ex.append({"detected_type": "Transcript", "language": "ar", "holder_name": "ليال حداد",
                       "pages_seen": 1, "pages_expected": 1, "confidence": 0.9})
        elif "TestDaF" in c:
            ex.append({"detected_type": "LanguageCertificate", "language": "de",
                       "holder_name": "Layal Haddad", "grade": "TDN 4", "confidence": 0.95})
        elif "اعتراف" in c:
            ex.append({"detected_type": "Other", "language": "ar", "confidence": 0.7})
        else:
            ex.append({"detected_type": "CV", "language": "en", "confidence": 0.8})
    return {"confidence": 0.9, "needs_human": False,
            "reason": f"read {len(user['documents'])} documents", "extractions": ex, "findings": findings}


def banner(t):
    print("\n" + "=" * 78 + f"\n{t}\n" + "=" * 78)


def open_case(cases):
    cid = cases.create(student={"full_name": "Layal Haddad", "nationality": "Syrian",
                                "residence_country": "Jordan", "education_country": "Syria",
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


def main():
    real = bool(os.environ.get("NANSEN_LLM_URL"))
    reader = HttpLLMReader() if real else StubReader(script=smart_clerk)

    # ---------- 1. robot only ----------
    banner("1. ROBOT CLERK ONLY (no model configured)")
    cases = CaseStore(bus=EventBus())
    cid, owner = open_case(cases)
    harness_for(AGENT, reader=NullReader())
    doc = DocumentService(cases)
    out = doc.ingest(cid, FILES)
    print(f"  status: {cases.get(cid).status}   reader: {out['reading']['reader']}   "
          f"missing: {out['checklist']['missing']}   holds: {len(out['holds'])}")
    print("  -> The robot read the sticky notes. Page 2 of the Thanawiyya is missing. Nobody noticed.")

    # ---------- 2. smart clerk ----------
    banner(f"2. SMART CLERK ({'real model: ' + reader.model_id if real else 'stub model'}) on the same files")
    cases = CaseStore(bus=EventBus())
    cid, owner = open_case(cases)
    harness_for(AGENT, reader=reader)
    doc = DocumentService(cases)
    out = doc.ingest(cid, FILES)
    rd = out["reading"]
    print(f"  status: {cases.get(cid).status}   reader: {rd['reader']}   confidence: {rd['confidence']:.2f}"
          f"   needs_human: {rd['needs_human']}")
    print(f"  blocking: {rd['blocking']}")
    for h in out["holds"]:
        for f in h.get("findings", []):
            print(f"  HOLD {h['type']} <- {f['code']} ({f['severity']}): {f['message']}")
    cert = next(d for d in cases.get(cid).documents.items if d["type"] == "DegreeCertificate")
    print(f"  proposed (NOT on record): {json.dumps(cert['reading']['proposed'], ensure_ascii=False)}")
    print(f"  record grade field present? {'grade' in cert}   confirmed? {cert['reading']['confirmed']}")
    print(f"  ledger basis: {json.dumps(cases.get(cid).events[-1].data['basis'])}")
    print("  -> Same desk, same form. The clerk opened the envelope: missing page caught at upload.")

    # ---------- 3. the vault holds ----------
    banner("3. THE VAULT HOLDS — a service tries to bless the AI's reading")
    r = doc.confirm_reading(cid, cert["document_id"], actor="svc:documents")
    print(f"  svc:documents confirm -> ok={r['ok']}  rule={r.get('details', {}).get('rule')}")
    print(f"     {r.get('details', {}).get('violations', [{}])[0].get('message', '')}")
    print("  -> Staff can read. Staff cannot sign. The spine enforces it, not the agent.")

    # ---------- 4. Layal confirms ----------
    banner("4. LAYAL CONFIRMS — she corrects what the clerk read")
    r = doc.confirm_reading(cid, cert["document_id"], actor=owner,
                            accept={"grade": "82.0%", "holder_name": "Layal Haddad",
                                    "issuer": "Ministry of Education, Damascus", "issue_date": "2020-07-01"})
    d = next(x for x in r["case"].documents.items if x["document_id"] == cert["document_id"])
    print(f"  ok={r['ok']}  record.grade={d.get('grade')}  corrections={json.dumps(r['corrections'], ensure_ascii=False)}")
    print(f"  confirmed_by={d['reading']['confirmed_by']}  read_by={d['reading']['reader']}/"
          f"{d['reading']['model'] or 'stub'}  prompt={d['reading']['prompt_version']}")
    r2 = doc.confirm_reading(cid, cert["document_id"], actor=owner)
    print(f"  second confirmation -> ok={r2['ok']}  ({r2['error']})")
    print("  -> AI proposed 82.4%. Layal signed 82.0%. Both are in ink, forever.")

    # ---------- 5. re-scan ----------
    banner("5. RE-SCAN — Layal uploads both pages; hold resolved via full re-intake")
    fixed = {"name": "thanawiyya-full.pdf", "type": "DegreeCertificate", "language": "ar",
             "content": FILES[1]["content"] + " ... [page 2 of 2] — توقيع وختم"}
    out = doc.resolve_hold(cid, cert["document_id"], actor=owner, replacement=fixed)
    case = cases.get(cid)
    print(f"  ok={out['ok']}  holds now: {len(out['holds'])}  status: {case.status}")
    print("  documents: " + ", ".join(f"{d['type']}={d['status']}" for d in case.documents.items))
    print("  -> Old scan SUPERSEDED (never deleted). Case advanced only once the vault was really complete.")

    # ---------- 6. outage ----------
    banner("6. MODEL OUTAGE — garbage output mid-journey")
    cases = CaseStore(bus=EventBus())
    cid, owner = open_case(cases)
    harness_for(AGENT, reader=StubReader(default="I'm sorry, I cannot help with that request."))
    out = DocumentService(cases).ingest(cid, FILES)
    rd = out["reading"]
    print(f"  reader={rd['reader']}  fallback={rd['provenance'].get('fallback')}  reason='{rd['reason']}'")
    print(f"  status: {cases.get(cid).status}   missing: {out['checklist']['missing']}")
    print("  -> Degraded, flagged, not broken. The robot floor is exactly the pre-4.1 behaviour.")

    harness_for(AGENT, reader=NullReader())
    banner("HARNESS DEMO COMPLETE — eyes and a voice, no hands.")


if __name__ == "__main__":
    main()
