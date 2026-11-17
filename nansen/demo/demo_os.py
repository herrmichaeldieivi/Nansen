"""Nansen OS demo — the 4 build pieces, focused.

1. AdmissionRouteEngine (explainable verdicts)   2. DeadlineCascade
3. Preflight + failure tree                      4. Canonical spine + lifecycle gates

Run:  python -m demo.demo_os        (from /home/user/nansen)
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.agents import REGISTRY
from nansen.core.base import AgentContext
from nansen.core.bus import EventBus
from nansen.core.cascade import build_cascade
from nansen.core.failures import MISSING_DOC_PROTOCOL, advise, classify_rejection
from nansen.core.preflight import run_preflight
from nansen.core.route_engine import decide
from nansen.core.case import CaseMutation
from nansen.core.case_store import CaseStore, SpineRejected


def section(t: str) -> None:
    print(f"\n{'— ' + t + ' ':-<78}")


def main() -> None:
    print("=" * 78)
    print("NANSEN OS — spine + route engine + cascade + post-admission workflow")
    print("=" * 78)

    section("1. AdmissionRouteEngine retrieves rules — 3 profiles")
    cases = [
        ("Syria/Thanawiyya 82%", dict(country="Syria", qualification="Al-Shahada Al-Thanawiyya",
                                      graduation_year=2020, gpa_percent=82.0)),
        ("India/CBSE + no APS yet", dict(country="India", qualification="Senior Secondary (CBSE)",
                                         graduation_year=2024, gpa_percent=88.0)),
        ("Nigeria/SSCE + 2yrs relevant study", dict(country="Nigeria", qualification="SSCE (WAEC)",
                                                    graduation_year=2022, gpa_percent=70.0,
                                                    previous_university_study={"semesters": 4, "relevant": True})),
    ]
    for label, kw in cases:
        d = decide(**kw)
        print(f"  • {label:36s} → {d.verdict.value} [{d.confidence}] via {d.application_route}")
        print(f"    reason: {d.reason[:120]}")
        print(f"    source: {d.source} ({d.source_date}) rule={d.rule_id}")

    section("2. DeadlineCascade — upstream 15 Jul 2026 + downstream from admission")
    for n in build_cascade("2026-07-15", "upstream", route="UNI_ASSIST"):
        print(f"  {n.due_date}  {n.kind:11s} {n.type:24s} ← {','.join(n.depends_on) or 'anchor'}")
    print("  ...")
    for n in build_cascade("2026-08-01", "downstream")[:4]:
        print(f"  {n.due_date}  {n.kind:11s} {n.type:24s} ← {','.join(n.depends_on) or 'anchor'}")

    section("3. Preflight catches a bad file before Submit")
    bundle = {"profile": {"full_name": "Layla Haddad", "birthdate": "2002-05-01", "email": "x@y.z"},
              "hzb_category": "SUBJECT_RESTRICTED",
              "programme": {"programme_id": "tu-berlin-bsc-cs", "university": "TU Berlin",
                            "application_route": "UNI_ASSIST", "vpd_required": True,
                            "certification": {"translation": "certified"}},
              "route": "UNI_ASSIST",
              "documents": [{"type": "Passport", "holder_name": "Someone Else",
                             "file_url": "vault://x", "checksum": "ab12"}],
              "translations": [], "fee_paid": False, "vpd_id": None,
              "final_deadline": "2026-07-15",
              "language": {"status": "PREPARATION_NEEDED"}, "today": "2026-04-01"}
    pf = run_preflight(bundle)
    print(f"  passed={pf['passed']} checked={pf['checked']}")
    for f in pf["failures"][:5]:
        print(f"  ✗ [{f['section']}] {f['check']}: {f['detail']}")
    print(f"  recovery playbook B: {' → '.join(MISSING_DOC_PROTOCOL[:4])} …")
    print(f"  classify 'NC ranking below cutoff': {classify_rejection('NC ranking below cutoff')}")
    print(f"  playbook E escalates: {advise('E')['escalate']}")

    section("4. One spine: single write path + invariant gates")
    cases = CaseStore(bus=EventBus())
    case = cases.create(student={"full_name": "Layla Haddad"},
                        programme_id="tu-berlin-bsc-cs")
    owner = f"student:{case.student.student_id}"
    out = cases.apply(CaseMutation(case_id=case.case_id, actor=owner, event="case.noted",
                                   patch={"tickets": [{"issue": "demo note"}]},
                                   expected_version=1))
    print(f"  case {out.case.case_id}: v{out.case.version} [{out.case.status}], "
          f"{len(out.case.events)} spine events, one status enum")
    try:
        cases.apply(CaseMutation(case_id=case.case_id, actor=owner, event="case.noted",
                                 patch={"enrolment.matriculation_number": "123456"},
                                 expected_version=out.case.version))
        print("  enrol w/o M10: THROUGH (bug!)")
    except SpineRejected as e:
        print(f"  enrol w/o M10: rejected [{e.kind}] rule "
              f"{e.details['violations'][0]['rule']}")
    try:
        cases.apply(CaseMutation(case_id=case.case_id, actor="rogue", event="case.noted",
                                 patch={"tickets": [{"issue": "spoof"}]},
                                 expected_version=out.case.version))
        print("  rogue actor: THROUGH (bug!)")
    except SpineRejected as e:
        print(f"  rogue actor: rejected [{e.kind}] rule {e.details.get('rule')}")
    print(f"  consistency scan: {cases.consistency_scan()}")
    print("\n" + "=" * 78)
    print("OS demo complete — one spine, five services, nothing else writes.")
    print("=" * 78)


if __name__ == "__main__":
    main()
