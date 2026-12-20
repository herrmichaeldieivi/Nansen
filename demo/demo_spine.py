"""Nansen spine demo — the flagship proof (Build 3).

One canonical ApplicationCase. Five proposing services. Every change through
CaseStore.apply(): schema -> lifecycle -> invariants -> approvals.
Includes DELIBERATE violation attempts to prove the write path holds:
  * visa before admission+finance      -> INVARIANT reject
  * enrolment claim without M10        -> INVARIANT reject
  * stale-version write                -> VERSION reject
  * approval executed after fact drift -> APPROVAL reject + invalidation + delta
  * approval executed after policy change -> ditto (data update, not deploy)

Run:  python -m demo.demo_spine        (from /home/user/nansen)
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from nansen.core.bus import EventBus
from nansen.core.case import CaseMutation, MutationKind
from nansen.core.case_store import CaseStore, SpineRejected
from nansen.core.policy import clear_overrides, set_override
from nansen.services import auto_approver
from nansen.services.application import ApplicationService
from nansen.services.documents import DocumentService
from nansen.services.eligibility import EligibilityService
from nansen.services.enrolment import EnrolmentService
from nansen.services.platform import PlatformService
from nansen.services.postadmission import PostAdmissionService


def run_saga(cases: CaseStore | None = None, verbose: bool = True):
    bus = EventBus()
    cases = cases or CaseStore(bus=bus)
    el, doc = EligibilityService(cases, bus), DocumentService(cases, bus)
    app = ApplicationService(cases, bus)
    post, enr = PostAdmissionService(cases, bus), EnrolmentService(cases, bus)
    plat = PlatformService(cases, bus)

    def show(step: str, r: dict):
        if not verbose:
            return
        mark = "✓" if r.get("ok") else "✗"
        status = r.get("case").status if r.get("case") is not None else "?"
        ver = r.get("case").version if r.get("case") is not None else "?"
        print(f"  [{mark}] {step:34s} -> {status:24s} (v{ver})"
              + ("" if r.get("ok") else f"  ERR: {r.get('error', '')[:100]}"))
        assert r.get("ok"), f"saga step failed: {step}: {r.get('error')}"

    if verbose:
        print("=" * 78)
        print("NANSEN SPINE — one case, five services, zero shadow state")
        print("=" * 78)

    # ---- open the one case ------------------------------------------------
    case = cases.create(student={
        "full_name": "Layla Haddad", "nationality": "Syrian",
        "residence_country": "Jordan", "birthdate": "2002-05-01",
        "email": "layla@example.com", "education_country": "Syria",
        "gpa_percent": 82.0}, programme_id="tu-berlin-bsc-cs")
    cid = case.case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    approve = auto_approver(owner)
    if verbose:
        print(f"\n  case {cid} opened at v{case.version} [{case.status}]")
    show("consent", plat.grant_consent(cid, {"admissions": True, "visa": True,
                                             "finance": True, "housing": True}))

    # ---- eligibility & route ----------------------------------------------
    show("assess qualification", el.assess(cid, {"country": "Syria", "year": 2020,
         "title": "Al-Shahada Al-Thanawiyya", "gpa_percent": 82.0,
         "subjects": ["Maths", "Physics"]}))
    show("discover programmes", el.discover(cid, field="Computer Science"))
    show("select TU Berlin", el.select(cid, "tu-berlin-bsc-cs"))
    show("language profile", el.record_language_profile(cid, german_level="B2",
                                                        english_level="B2",
                                                        german_test="TestDaF 4x4"))
    show("language check", el.check_language(cid))
    show("classify route (proposal)", el.classify(cid))
    show("confirm route (APPROVED)", el.confirm_route(cid, approve))
    assert cases.get(cid).route.confirmed["route"] == "UNI_ASSIST"

    # ---- documents ----------------------------------------------------------
    files = [{"type": t, "language": ("ar" if t in ("DegreeCertificate", "Transcript",
                                                   "School recognition evidence") else "en"),
              "certified": t == "Passport", "content": f"scan-{t}"}
             for t in ["Passport", "DegreeCertificate", "Transcript",
                       "LanguageCertificate", "CV", "School recognition evidence"]]
    show("ingest vault", doc.ingest(cid, files))
    show("validate originals", doc.validate(cid))
    show("translate", doc.translate(cid))
    show("validate final", doc.validate(cid))

    # ---- application ---------------------------------------------------------
    show("cascade upstream", app.cascade(cid, "2026-07-15", "application"))
    prep = app.prepare_payment(cid, "UNI_ASSIST_FEE")["prep"]
    show("execute uni-assist fee (APPROVED)", app.execute_payment(cid, prep["prep_id"], approve))
    show("preflight", doc.preflight(cid, today="2026-04-01"))
    show("request VPD", doc.vpd_request(cid))
    show("submit uni-assist (APPROVED)", app.submit_uniassist(cid, approve))
    show("review started", app.review_started(cid))
    show("uni-assist: VPD issued", app.record_ua_decision(cid, "VPD_ISSUED"))
    show("preflight (university gate)", doc.preflight(cid, today="2026-05-01",
                                                      for_university=True))
    show("submit TU Berlin portal (APPROVED)", app.submit_portal(cid, approve))
    show("admission: CONDITIONAL", app.record_portal_decision(
        cid, "CONDITIONAL", ["Enrolment in person by 30 Sept"]))

    # ---- post-admission -------------------------------------------------------
    show("cascade downstream", app.cascade(cid, "2026-08-01", "post_admission"))
    show("blocked account E11,904", post.record_finance(cid, 11904))
    show("insurance + M10", post.record_insurance(cid, "TK", "TK-123456"))
    show("consular routing", post.route_consular(cid))
    show("visa appointment (APPROVED)", post.visa_book(cid, "2026-08-20", approve))
    vprep = app.prepare_payment(cid, "VISA_FEE")["prep"]
    show("execute visa fee (APPROVED)", app.execute_payment(cid, vprep["prep_id"], approve))
    show("visa file submit (APPROVED)", post.visa_submit(
        cid, ["Passport", "AdmissionLetter", "BlockedAccountProof", "HealthInsurance",
              "BiometricPhotos", "VisaForms", "CV_Motivation"], approve))
    show("visa GRANTED", post.visa_poll(cid, "GRANTED"))
    show("housing search", post.housing_search(cid, 500))
    opts = cases.get(cid).housing.options
    show("housing secured", post.housing_secure(
        cid, (opts[0].get("id", "DORM-1") if opts else "DORM-1"), "DORM",
        "Studierendenwerk Berlin", "2026-09-15"))
    show("travel planned", post.travel_plan(cid, "AMM", "BER", "2026-10-01"))
    show("arrival", post.arrival(cid))

    # ---- enrolment --------------------------------------------------------------
    show("anmeldung", enr.anmeldung(cid, "2026-09-20"))
    show("permit applied", enr.permit_apply(cid))
    show("permit issued", enr.permit_issue(cid))
    spre = app.prepare_payment(cid, "SEMESTER_FEE")["prep"]  # no explicit amount: must come from sourced money_facts
    assert spre["amount"] == {"amount_minor": 35800, "currency": "EUR"}, f"sourced semester fee broke: {spre['amount']}"
    show("execute semester fee (APPROVED)", app.execute_payment(cid, spre["prep_id"], approve))
    show("CONFIRM ENROLMENT (APPROVED)", enr.confirm_enrolment(cid, approve))
    assert cases.get(cid).enrolment.matriculation_number, "admission is not enrolment"
    show("course registration", enr.register_courses(cid))
    show("orientation", enr.orientation(cid))
    show("student services", enr.link_services(cid))
    show("first day", enr.first_day(cid))
    show("ACTIVE STUDENT", enr.activate(cid))
    show("monitoring sweep", plat.check_monitoring([cid]))

    final = cases.get(cid)
    if verbose:
        print(f"\n  FINAL: {final.status} at v{final.version}, "
              f"{len(final.events)} spine events, "
              f"{len([a for a in final.approvals if a.status.value == 'EXECUTED'])} approvals executed")

    # ---- deliberate violations --------------------------------------------------
    if verbose:
        print("\n— deliberate violations (the spine must say no) —")

    def expect_reject(label: str, fn, want: str):
        try:
            fn()
        except SpineRejected as e:
            assert e.kind == want, f"{label}: wanted {want}, got {e.kind}"
            if verbose:
                print(f"  [✓] {label:34s} rejected [{e.kind}] {str(e)[:100]}")
            return e
        raise AssertionError(f"{label}: expected {want} rejection, write went through!")

    rogue = cases.create(student={"full_name": "Rogue"}).case_id
    rogue_owner = f"student:{cases.get(rogue).student.student_id}"
    rv = cases.get(rogue).version
    expect_reject("visa before admission+finance",
                  lambda: cases.apply(CaseMutation(
                      case_id=rogue, actor=rogue_owner, event="case.noted",
                      patch={"visa.appointment_date": "2026-08-20"},
                      expected_version=cases.get(rogue).version)), "POLICY")
    expect_reject("enrolment claim without M10",
                  lambda: cases.apply(CaseMutation(
                      case_id=rogue, actor=rogue_owner, event="case.noted",
                      patch={"enrolment.matriculation_number": "123456"},
                      expected_version=cases.get(rogue).version)), "POLICY")
    cases.apply(CaseMutation(case_id=rogue, actor=rogue_owner, event="case.noted",
                             patch={"tickets": [{"issue": "bump"}]},
                             expected_version=rv))
    expect_reject("stale-version write",
                  lambda: cases.apply(CaseMutation(
                      case_id=rogue, actor=rogue_owner, event="case.noted",
                      patch={"tickets": [{"issue": "stale"}]}, expected_version=rv)), "VERSION")

    expect_reject("rogue actor without identity",
                  lambda: cases.apply(CaseMutation(
                      case_id=rogue, actor="rogue", event="case.noted",
                      patch={"tickets": [{"issue": "spoof"}]},
                      expected_version=cases.get(rogue).version)), "APPROVAL")

    # approval drift: sign, change the facts, try to execute
    drift = cases.create(student={"full_name": "Drifty"}).case_id
    drift_owner = f"student:{cases.get(drift).student.student_id}"
    p1 = app.prepare_payment(drift, "VISA_FEE")["prep"]
    ap = cases.request_approval(drift, "PAYMENT", "payment.execute", "pay visa fee",
                                {"payments.prepared": cases.get(drift).payments.prepared},
                                "svc:application")
    cases.approve(drift, ap.approval_id, by=drift_owner)
    app.prepare_payment(drift, "UNI_ASSIST_FEE")  # facts change under the signature
    e = expect_reject("execute after fact drift",
                      lambda: cases.apply(CaseMutation(
                          case_id=drift, actor="svc:application", kind=MutationKind.EXECUTE,
                          op="payment.execute", event="payment.confirmed",
                          patch={"payments.executed": [{"purpose": "VISA_FEE",
                                                        "amount": {"amount_minor": 7500, "currency": "EUR"}}]},
                          transient={"transaction_id": "TX-DRIFT"},
                          approval_id=ap.approval_id,
                          expected_version=cases.get(drift).version)), "APPROVAL")
    if verbose:
        print(f"      delta shown to student: {json.dumps(e.details['delta'])[:160]}...")
        bad = next(a for a in cases.get(drift).approvals if a.approval_id == ap.approval_id)
        print(f"      approval is now {bad.status.value}: {bad.invalidated_reason}")

    # policy drift: the government changed a number on a Tuesday
    pol = cases.create(student={"full_name": "Policy"}).case_id
    pol_owner = f"student:{cases.get(pol).student.student_id}"
    p2 = app.prepare_payment(pol, "VISA_FEE")["prep"]
    ap2 = cases.request_approval(pol, "PAYMENT", "payment.execute", "pay visa fee",
                                 {"payments.prepared": cases.get(pol).payments.prepared},
                                 "svc:application")
    cases.approve(pol, ap2.approval_id, by=pol_owner)
    set_override("money_facts", {"version": "2026.10.0", "facts": [
        {"purpose": "BLOCKED_ACCOUNT_STUDY", "amount": 13092.0, "monthly": 1091.0,
         "currency": "EUR", "effective": "2026-10-01",
         "source": "Make it in Germany (autumn update)",
         "note": "Simulated increase. No code deploy needed."}]})
    e2 = expect_reject("execute after policy change",
                       lambda: cases.apply(CaseMutation(
                           case_id=pol, actor="svc:application", kind=MutationKind.EXECUTE,
                           op="payment.execute", event="payment.confirmed",
                           patch={"payments.executed": [{"purpose": "VISA_FEE",
                                                         "amount": {"amount_minor": 7500, "currency": "EUR"}}]},
                           transient={"transaction_id": "TX-POL"},
                           approval_id=ap2.approval_id,
                           expected_version=cases.get(pol).version)), "APPROVAL")
    if verbose:
        print(f"      policy delta: {json.dumps(e2.details['delta'])[:160]}...")
    clear_overrides()

    scan = cases.consistency_scan()
    if verbose:
        print(f"\n  consistency scan: {scan['cases']} cases, clean={scan['clean']}")
        assert scan["clean"], scan["violations"]
    out_path = os.path.join(os.path.dirname(__file__), "spine_case_sample.json")
    with open(out_path, "w") as f:
        json.dump(final.model_dump(), f, indent=2)
    if verbose:
        keys = [k for k in final.model_dump() if k not in ("events",)]
        print(f"  coherent object -> {out_path}")
        print(f"  top-level sections: {', '.join(keys)}")
        print(f"  THE single status: {final.status}")
        print("\n" + "=" * 78)
        print("SPINE demo complete — propose, validate, approve. Nothing else writes.")
        print("=" * 78)
    return {"case_id": cid, "status": final.status, "version": final.version,
            "events": len(final.events), "scan": scan}


if __name__ == "__main__":
    run_saga()
