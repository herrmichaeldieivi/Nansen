"""Build 3.1 proof suite: R-COVER + R-LEDGER — authorization lives in the data.

Every attack here went THROUGH before the hardening (verified empirically)
and must now be rejected, while the legitimate flows keep working:

  R-COVER   commitment-shaped state needs a covering EXECUTED approval
            (creation of commitments is authorized)
  R-LEDGER  existing commitment records are append-only / forward-only /
            write-once (history cannot be rewritten)
"""
import os

import pytest

from nansen.core.bus import EventBus
from nansen.core.case import (ApplicationCase, Approval, ApprovalStatus,
                              CaseMutation, MutationKind)
from nansen.core.case_store import CaseStore, SpineRejected
from nansen.core.invariants import check_all
from nansen.services.application import ApplicationService
from nansen.services.documents import DocumentService
from nansen.services.eligibility import EligibilityService


def fresh():
    return CaseStore(bus=EventBus())


def ver(cases, cid):
    return cases.get(cid).version


def attempt(cases, cid, patch, kind=MutationKind.PATCH, **kw):
    return cases.apply(CaseMutation(
        case_id=cid, actor=kw.get("actor") or f"student:{cases.get(cid).student.student_id}", kind=kind,
        event=kw.get("event", "case.noted"), patch=patch,
        transient=kw.get("transient") or {}, op=kw.get("op", ""),
        approval_id=kw.get("approval_id", ""), expected_version=ver(cases, cid)))


def rules_of(exc_info):
    return [v["rule"] for v in exc_info.value.details.get("violations", [])]


def blocked_by(exc_info, *rules):
    """True when the write was refused by any of `rules`.

    WS1 added R-WRITE-POLICY in front of the gate rules, so a forged attested
    fact is now stopped earlier. Either rejection is a pass: the point of these
    tests is that the bypass does not commit.
    """
    if exc_info.value.details.get("rule") in rules:
        return True
    return any(r in rules for r in rules_of(exc_info))


def seed(cases, **fields):
    """White-box setup: insert a coherent case directly (the ASSERTIONS all
    go through apply()). Used to build covered states without full sagas."""
    case = ApplicationCase(case_id=f"CASE-SEED-{len(cases.cases)}",
                           student={"full_name": "Seed", "student_id": "SEED-1"}, **fields)
    assert not check_all(case), check_all(case)
    cases.cases[case.case_id] = case
    return case.case_id


def exec_approval(op):
    return Approval(approval_id=f"APR-SEED-{op}-{id(op)}", op=op,
                    status=ApprovalStatus.EXECUTED, requested_by="svc:seed",
                    approved_by="student:SEED-1")


# ---- R-COVER: the five bypasses, now blocked ----
def test_cover_route_bypass_blocked():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    with pytest.raises(SpineRejected) as e:
        attempt(cases, cid, {"qualification.hzb_category": "SUBJECT_RESTRICTED",
                             "route.confirmed": {"route": "UNI_ASSIST"}})
    assert blocked_by(e, "R-COVER", "R-WRITE-POLICY")


def test_cover_payment_bypass_blocked():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    prep = ApplicationService(cases).prepare_payment(cid, "VISA_FEE")["prep"]
    with pytest.raises(SpineRejected) as e:
        attempt(cases, cid, {"payments.executed": [
            {"purpose": "VISA_FEE", "amount": prep["amount"],
             "status": "CONFIRMED", "transaction_id": "TX-FORGED"}]})
    assert blocked_by(e, "R-COVER", "R-WRITE-POLICY")


def test_cover_submission_bypass_blocked():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    with pytest.raises(SpineRejected) as e:
        attempt(cases, cid, {
            "qualification.hzb_category": "SUBJECT_RESTRICTED",
            "programmes.selected": {"programme_id": "tu-berlin-bsc-cs"},
            "documents.qc": {"status": "PASS"},
            "documents.preflight": {"passed": True},
            "submissions.ua": {"status": "SUBMITTED", "uni_assist_id": "UA-1"}})
    assert blocked_by(e, "R-COVER", "R-WRITE-POLICY")
    # WS1 now refuses the forged submissions.ua / documents.qc write first, so the
    # downstream gate rules no longer run. Reaching them would be the regression.
    if e.value.details.get("rule") != "R-WRITE-POLICY":
        assert rules_of(e) == ["R-SUBMIT-GATE", "R-COVER"]  # both fire; cover is last


def test_cover_visa_bypass_blocked():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    with pytest.raises(SpineRejected) as e:
        attempt(cases, cid, {"admission.status": "ACCEPT", "admission.letter": True,
                             "finance.status": "CONFIRMED", "finance.amount": 11904,
                             "visa.appointment_date": "2026-08-20",
                             "visa.status": "SUBMITTED"})
    assert blocked_by(e, "R-COVER", "R-WRITE-POLICY")


def test_cover_enrolment_bypass_blocked():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    with pytest.raises(SpineRejected) as e:
        attempt(cases, cid, {"enrolment.matriculation_number": "123456",
                             "admission.letter": True,
                             "enrolment.semester_fee_tx": "TX-FORGED",
                             "insurance.m10_receipt": "M10-FORGED"})
    assert blocked_by(e, "R-COVER", "R-WRITE-POLICY")


def test_cover_counts_visa_units():
    c = ApplicationCase(case_id="CASE-UNIT-V", student={"full_name": "V", "student_id": "SEED-1"}, visa={"appointment_date": "2026-08-20",
                                                          "status": "SUBMITTED"})
    assert "R-COVER" in [v["rule"] for v in check_all(c)]
    c.approvals = [exec_approval("visa.execute")]
    assert "R-COVER" in [v["rule"] for v in check_all(c)]  # book + submit = 2 units
    c.approvals = [exec_approval("visa.execute"), exec_approval("visa.execute")]
    assert "R-COVER" not in [v["rule"] for v in check_all(c)]


def test_cover_counts_payment_units():
    c = ApplicationCase(case_id="CASE-UNIT-P", student={"full_name": "P"},
                        payments={"executed": [{"purpose": "A", "amount": 0},
                                               {"purpose": "B", "amount": 0}]},
                        approvals=[exec_approval("payment.execute")])
    assert "R-COVER" in [v["rule"] for v in check_all(c)]


def test_approved_unexecuted_covers_nothing():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    app = ApplicationService(cases)
    prep = app.prepare_payment(cid, "VISA_FEE")["prep"]
    ap = cases.request_approval(cid, "PAYMENT", "payment.execute", "pay",
                                {"payments.prepared": cases.get(cid).payments.prepared},
                                "svc:test")
    cases.approve(cid, ap.approval_id, by=owner)  # approved, never executed
    with pytest.raises(SpineRejected) as e:
        attempt(cases, cid, {"payments.executed": [
            {"purpose": "VISA_FEE", "amount": prep["amount"], "status": "CONFIRMED"}]})
    assert blocked_by(e, "R-COVER", "R-WRITE-POLICY")


def test_execute_cannot_smuggle_other_commitments():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    app = ApplicationService(cases)
    prep = app.prepare_payment(cid, "VISA_FEE")["prep"]
    ap = cases.request_approval(cid, "PAYMENT", "payment.execute", "pay",
                                {"payments.prepared": cases.get(cid).payments.prepared},
                                "svc:test")
    cases.approve(cid, ap.approval_id, by=owner)
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(
            case_id=cid, actor="svc:test", kind=MutationKind.EXECUTE, op="payment.execute",
            event="payment.confirmed",
            patch={"payments.executed": [{"purpose": "VISA_FEE", "amount": prep["amount"],
                                          "status": "CONFIRMED", "transaction_id": "TX"}],
                   "enrolment.matriculation_number": "SMUGGLED"},
            transient={"transaction_id": "TX"}, approval_id=ap.approval_id,
            expected_version=ver(cases, cid)))
    assert e.value.kind == "INVARIANT" and "R-COVER" in rules_of(e)


def test_full_flow_submission_bypass_blocked():
    """Attacker drives the real flow to APPLICATION_READY, then skips the
    gated submit_uniassist and PATCHes the outcome directly."""
    cases = fresh()
    cid = cases.create(student={"full_name": "S", "education_country": "Syria",
                                "gpa_percent": 82.0}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    el, doc = EligibilityService(cases), DocumentService(cases)
    app = ApplicationService(cases)
    el.assess(cid, {"country": "Syria", "title": "Al-Shahada Al-Thanawiyya",
                    "gpa_percent": 82.0})
    el.discover(cid, field="Computer Science")
    el.select(cid, "tu-berlin-bsc-cs")
    el.record_language_profile(cid, german_level="B2", english_level="B2",
                               german_test="TestDaF 4x4")
    el.check_language(cid)
    el.classify(cid)
    el.confirm_route(cid, lambda ap: owner)
    files = [{"type": t, "language": ("ar" if t in ("DegreeCertificate", "Transcript",
                                                   "School recognition evidence") else "en"),
              "certified": t == "Passport", "content": f"scan-{t}"}
             for t in ["Passport", "DegreeCertificate", "Transcript",
                       "LanguageCertificate", "CV", "School recognition evidence"]]
    doc.ingest(cid, files)
    assert doc.validate(cid)["ok"]
    assert doc.translate(cid)["ok"]
    assert doc.validate(cid)["ok"]
    assert cases.get(cid).status == "APPLICATION_READY"
    with pytest.raises(SpineRejected) as e:
        attempt(cases, cid, {"submissions.ua": {"status": "SUBMITTED"}})
    assert blocked_by(e, "R-COVER", "R-WRITE-POLICY")


# ---- R-LEDGER: history cannot be rewritten ----
def test_ledger_rewrite_executed_blocked():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    app = ApplicationService(cases)
    prep = app.prepare_payment(cid, "VISA_FEE")["prep"]
    out = app.execute_payment(cid, prep["prep_id"], lambda ap: owner)
    forged_ex = [{**out["case"].payments.executed[0].model_dump(), "amount": 7.5}]
    forged_prep = [{**p.model_dump(), "amount": 7.5} for p in out["case"].payments.prepared]
    with pytest.raises(SpineRejected) as e:
        attempt(cases, cid, {"payments.executed": forged_ex,
                             "payments.prepared": forged_prep}, actor="svc:test")
    assert e.value.kind == "APPROVAL" and e.value.details["rule"] == "R-LEDGER"


def test_ledger_delete_executed_blocked():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    app = ApplicationService(cases)
    prep = app.prepare_payment(cid, "VISA_FEE")["prep"]
    app.execute_payment(cid, prep["prep_id"], lambda ap: owner)
    with pytest.raises(SpineRejected) as e:
        attempt(cases, cid, {"payments.executed": []}, actor="svc:test")
    assert e.value.kind == "APPROVAL" and e.value.details["rule"] == "R-LEDGER"


def test_ledger_submission_evolution_rules():
    cases = fresh()
    cid = seed(cases, qualification={"hzb_category": "X"},
               route={"confirmed": {"route": "UNI_ASSIST"}},
               programmes={"selected": {"programme_id": "p"}},
               documents={"qc": {"status": "PASS"}, "preflight": {"passed": True}},
               payments={"prepared": [{"purpose": "UNI_ASSIST_FEE", "amount": 75.0}],
                           "executed": [{"purpose": "UNI_ASSIST_FEE", "amount": 75.0,
                                            "status": "CONFIRMED"}]},
               submissions={"ua": {"status": "SUBMITTED", "uni_assist_id": "U1"}},
               approvals=[exec_approval("route.confirm"),
                          exec_approval("payment.execute"),
                          exec_approval("submission.execute")])
    owner = f"student:{cases.get(cid).student.student_id}"
    out = attempt(cases, cid, {"submissions.ua": {
        "status": "UNDER_REVIEW", "uni_assist_id": "U1"}}, actor="svc:test")  # legit outcome: passes
    assert out.case.submissions.ua.status == "UNDER_REVIEW"
    with pytest.raises(SpineRejected) as e:  # ref rewrite: blocked
        attempt(cases, cid, {"submissions.ua": {
            "status": "UNDER_REVIEW", "uni_assist_id": "U-FORGED"}}, actor="svc:test")
    assert e.value.details["rule"] == "R-LEDGER"
    with pytest.raises(SpineRejected) as e:  # backwards move: blocked
        attempt(cases, cid, {"submissions.ua": {
            "status": "SUBMITTED", "uni_assist_id": "U1"}}, actor="svc:test")
    assert e.value.details["rule"] == "R-LEDGER"


def test_ledger_visa_outcome_recordable_booking_protected():
    cases = fresh()
    cid = seed(cases, admission={"status": "ACCEPT"}, finance={"status": "CONFIRMED"},
               visa={"appointment_date": "2026-08-20", "status": "SUBMITTED",
                     "case_id": "V1"},
               approvals=[exec_approval("visa.execute"),
                          exec_approval("visa.execute")])
    owner = f"student:{cases.get(cid).student.student_id}"
    out = attempt(cases, cid, {"visa.status": "GRANTED"}, actor="svc:test")  # legit outcome: passes
    assert out.case.visa.status == "GRANTED"
    with pytest.raises(SpineRejected) as e:  # re-date without approval: blocked
        attempt(cases, cid, {"visa.appointment_date": "2026-09-20"}, actor="svc:test")
    assert e.value.details["rule"] == "R-LEDGER"


def test_ledger_matriculation_write_once():
    cases = fresh()
    cid = seed(cases, admission={"letter": True},
               insurance={"m10_receipt": "M10-1"},
               enrolment={"matriculation_number": "123456",
                          "semester_fee_tx": "TX-1"},
               approvals=[exec_approval("enrolment.execute")])
    owner = f"student:{cases.get(cid).student.student_id}"
    with pytest.raises(SpineRejected) as e:
        attempt(cases, cid, {"enrolment.matriculation_number": "999"}, actor="svc:test")
    assert e.value.details["rule"] == "R-LEDGER"
    with pytest.raises(SpineRejected) as e:
        attempt(cases, cid, {"enrolment.semester_fee_tx": "TX-2"}, actor="svc:test")
    assert e.value.details["rule"] == "R-LEDGER"


def test_ledger_route_change_needs_execution():
    cases = fresh()
    cid = seed(cases, qualification={"hzb_category": "X"},
               route={"confirmed": {"route": "UNI_ASSIST"}},
               approvals=[exec_approval("route.confirm")])
    owner = f"student:{cases.get(cid).student.student_id}"
    with pytest.raises(SpineRejected) as e:
        attempt(cases, cid, {"route.confirmed": {"route": "DIRECT"}}, actor="svc:test")
    assert e.value.details["rule"] == "R-LEDGER"


# ---- migration: provenance, not exemption ----
def test_migration_mints_provenance_not_exemption():
    path = os.path.join(os.path.dirname(__file__), "..", "demo", "demo_store.json")
    if not os.path.exists(path):
        pytest.skip("no legacy snapshot")
    from nansen.core.store import Store
    legacy = Store(path=path)
    if not legacy.all("documents"):
        pytest.skip("legacy snapshot empty")
    case = fresh().migrate_legacy(legacy, "demo-app-001", "demo-student-01")
    assert "R-COVER" not in [v["rule"] for v in check_all(case)]
    legacy_aps = [a for a in case.approvals if a.origin == "legacy-migration"]
    ops = sorted(a.op for a in legacy_aps)
    assert ops == ["enrolment.execute", "payment.execute", "payment.execute",
                   "payment.execute", "route.confirm", "visa.execute"]
    assert all(a.status == ApprovalStatus.EXECUTED for a in legacy_aps)
    gaps = [t for t in case.tickets if t.get("origin") == "legacy-migration"]
    assert {g["issue"].split("[")[1].split("]")[0] for g in gaps} == {
        "R-VISA-GATE", "R-ENROL-M10", "R-PAYMENT-MATCH"}  # pre-existing mapping debt


# ---- ordering contract: _check_gated must precede check_all ----
def test_ordering_gated_marking_precedes_invariant_check():
    """Contract: _check_gated marks the approval EXECUTED on the candidate
    BEFORE check_all runs, so R-COVER sees the cover. If anyone reverses that
    order, every legitimate EXECUTE would fail with R-COVER — this test fails
    first, with a clear message, instead of a confusing saga break."""
    import nansen.core.case_store as cs_mod
    cases = fresh()
    cid = cases.create(student={"full_name": "O"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    app = ApplicationService(cases)
    prep = app.prepare_payment(cid, "VISA_FEE")["prep"]
    seen: dict[str, list[str]] = {}
    real = cs_mod.check_all

    def spy(candidate):
        for a in candidate.approvals:
            seen.setdefault(a.op, []).append(a.status.value)
        return real(candidate)

    cs_mod.check_all = spy
    try:
        app.execute_payment(cid, prep["prep_id"], lambda ap: owner)
    finally:
        cs_mod.check_all = real
    assert seen.get("payment.execute", [])[-1] == "EXECUTED", (
        "check_all observed the in-flight approval as non-EXECUTED: "
        "_check_gated must run before check_all in apply()")


# ---- approvals section: cannot be spoken into existence ----
def test_approvals_section_patch_rejected():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    fake = Approval(approval_id="APR-FORGED", op="payment.execute",
                    status=ApprovalStatus.APPROVED,
                    bound_paths={}, bound_policy={}).model_dump()
    with pytest.raises(SpineRejected) as e:
        attempt(cases, cid, {"approvals": [fake]}, actor="svc:test")
    assert e.value.kind == "APPROVAL" and e.value.details["rule"] == "R-LEDGER"


def test_forged_cover_plus_commitment_rejected():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    prep = ApplicationService(cases).prepare_payment(cid, "VISA_FEE")["prep"]
    fake = Approval(approval_id="APR-FORGED", op="payment.execute",
                    status=ApprovalStatus.EXECUTED,
                    bound_paths={}, bound_policy={}).model_dump()
    with pytest.raises(SpineRejected) as e:
        attempt(cases, cid, {
            "approvals": [fake],
            "payments.executed": [{"purpose": "VISA_FEE", "amount": prep["amount"],
                                   "status": "CONFIRMED"}]})
    # the forged cover is ignored (no valid signer), so uncovered-commitment
    # fires first; the approvals-touch would separately violate R-LEDGER
    assert blocked_by(e, "R-COVER", "R-WRITE-POLICY")


def test_forged_pending_cannot_be_signed():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    forged_pending = Approval(approval_id="APR-FORGED", op="payment.execute",
                              status=ApprovalStatus.PENDING,
                              bound_paths={}, bound_policy={}).model_dump()
    with pytest.raises(SpineRejected) as e:  # the chain dies at step 1
        attempt(cases, cid, {"approvals": [forged_pending]}, actor="svc:test")
    assert e.value.details["rule"] == "R-LEDGER"


def test_raw_approve_kind_rejected():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(case_id=cid, actor=owner, kind=MutationKind.APPROVE,
                                 event="approval.decided", patch={"approvals": []},
                                 expected_version=ver(cases, cid)))
    assert e.value.kind == "APPROVAL" and "internal" in str(e.value)


# ---- system-managed fields cannot be patched ----
def test_system_fields_immutable():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    for path, value in [("events", []), ("version", 999),
                        ("idempotency_keys", ["x"]), ("case_id", "CASE-X"),
                        ("created_at", "yesterday"),
                        ("policy_versions", {"money_facts": "1900.01"})]:
        with pytest.raises(SpineRejected) as e:
            attempt(cases, cid, {path: value}, actor="svc:test")
        assert e.value.details["rule"] == "R-LEDGER", path


# ---- novel attacks, pinned ----
def test_two_units_one_approval_blocked():
    cases = fresh()
    cid = seed(cases, qualification={"hzb_category": "X"},
               route={"confirmed": {"route": "U"}},
               programmes={"selected": {"programme_id": "p"}},
               documents={"qc": {"status": "PASS"}, "preflight": {"passed": True}},
               approvals=[exec_approval("route.confirm")])
    owner = f"student:{cases.get(cid).student.student_id}"
    ap = cases.request_approval(cid, "SUBMISSION", "submission.execute", "submit",
                                {"programmes.selected.programme_id": "p"}, "svc:test")
    cases.approve(cid, ap.approval_id, by=owner)
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(
            case_id=cid, actor="svc:test", kind=MutationKind.EXECUTE,
            op="submission.execute", event="case.noted",
            patch={"submissions.ua": {"status": "SUBMITTED"},
                   "submissions.portal": {"status": "SUBMITTED"}},
            transient={}, approval_id=ap.approval_id,
            expected_version=ver(cases, cid)))
    assert e.value.kind == "INVARIANT" and rules_of(e) == ["R-COVER"]


def test_cross_op_approval_rejected():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    ap = cases.request_approval(cid, "PAYMENT", "payment.execute", "pay", {}, "svc:test")
    cases.approve(cid, ap.approval_id, by=owner)
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(
            case_id=cid, actor="svc:test", kind=MutationKind.EXECUTE,
            op="submission.execute", event="case.noted", patch={},
            transient={}, approval_id=ap.approval_id,
            expected_version=ver(cases, cid)))
    assert e.value.kind == "APPROVAL" and "not 'submission.execute'" in str(e.value)


def test_approval_replay_rejected():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    app = ApplicationService(cases)
    prep = app.prepare_payment(cid, "VISA_FEE")["prep"]
    ap = cases.request_approval(cid, "PAYMENT", "payment.execute", "pay",
                                {"payments.prepared": cases.get(cid).payments.prepared},
                                "svc:test")
    cases.approve(cid, ap.approval_id, by=owner)
    base = dict(case_id=cid, actor="svc:test", kind=MutationKind.EXECUTE,
                op="payment.execute", event="payment.confirmed", transient={"t": "1"},
                approval_id=ap.approval_id)
    cases.apply(CaseMutation(
        **base, patch={"payments.executed": [{"purpose": "VISA_FEE",
                                              "amount": prep["amount"],
                                              "status": "CONFIRMED",
                                              "transaction_id": "T1"}]},
        expected_version=ver(cases, cid)))
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(
            **base, patch={"payments.executed": [
                *cases.get(cid).payments.executed,
                {"purpose": "VISA_FEE", "amount": prep["amount"],
                 "status": "CONFIRMED", "transaction_id": "T2"}]},
            expected_version=ver(cases, cid)))
    assert e.value.kind == "APPROVAL" and "EXECUTED, not APPROVED" in str(e.value)


def test_admin_policy_cannot_write_commitments():
    cases = fresh()
    cid = cases.create(student={"full_name": "R"}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    with pytest.raises(SpineRejected) as e:  # non-admin: POLICY gate
        cases.apply(CaseMutation(case_id=cid, actor="rogue", kind=MutationKind.POLICY,
                                 event="case.noted", patch={},
                                 expected_version=ver(cases, cid)))
    assert e.value.kind == "POLICY"
    with pytest.raises(SpineRejected) as e:  # admin: may not write case state
        cases.apply(CaseMutation(case_id=cid, actor="admin", kind=MutationKind.POLICY,
                                 event="case.noted",
                                 patch={"enrolment.matriculation_number": "X",
                                        "admission.letter": True,
                                        "enrolment.semester_fee_tx": "T",
                                        "insurance.m10_receipt": "M"},
                                 expected_version=ver(cases, cid)))
    assert e.value.kind == "APPROVAL" and e.value.details["rule"] == "R-ACTOR"


def test_grant_requires_submit_cover():
    """Deliberate strictness: GRANTED implies a submission happened, so the
    record claims two visa units (book + submit). A booking approval alone
    does not cover it. Walk-in/in-person submissions need a future
    record-external-submission flow with its own approval (F-3), not a PATCH."""
    cases = fresh()
    cid = seed(cases, admission={"status": "ACCEPT"}, finance={"status": "CONFIRMED"},
               visa={"appointment_date": "2026-08-20",
                     "status": "APPOINTMENT_SCHEDULED", "case_id": "V1"},
               approvals=[exec_approval("visa.execute")])
    owner = f"student:{cases.get(cid).student.student_id}"
    with pytest.raises(SpineRejected) as e:
        attempt(cases, cid, {"visa.status": "GRANTED"}, actor="svc:test")
    assert e.value.kind == "INVARIANT" and rules_of(e) == ["R-COVER"]
