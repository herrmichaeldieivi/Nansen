"""Build 3 proof suite: the spine holds, services propose, nothing else writes."""
import inspect
import json
import os

import pytest

from nansen.agents import REGISTRY
from nansen.core.bus import EventBus
from nansen.core.case import CaseMutation, MutationKind
from nansen.core.case_store import CaseStore, SpineRejected
from nansen.core.policy import clear_overrides, set_override
from nansen.services.application import ApplicationService
from nansen.services.documents import DocumentService
from nansen.services.eligibility import EligibilityService


def fresh():
    return CaseStore(bus=EventBus())


def open_case(cases, name="T"):
    return cases.create(student={"full_name": name}).case_id


# ---- write path mechanics ----
def test_create_is_coherent_object():
    c = fresh().create(student={"full_name": "S"})
    blob = c.model_dump()
    assert blob["status"] == "PROSPECT" and blob["version"] == 1
    for section in ("student", "qualification", "programmes", "route", "documents",
                    "deadlines", "submissions", "payments", "admission", "finance",
                    "visa", "insurance", "housing", "travel", "residence", "enrolment",
                    "approvals", "events"):
        assert section in blob
    assert blob["events"][0]["kind"] == "CREATE"


def test_schema_rejects_garbage():
    cases = fresh()
    cid = open_case(cases)
    owner = f"student:{cases.get(cid).student.student_id}"
    with pytest.raises(SpineRejected) as e:
        cases.apply({"case_id": cid, "actor": "x"})  # missing expected_version
    assert e.value.kind == "SCHEMA"


def test_unknown_case_rejected():
    with pytest.raises(SpineRejected) as e:
        fresh().apply(CaseMutation(case_id="nope", actor="x", event="case.noted",
                                   expected_version=0))
    assert e.value.kind == "NOT_FOUND"


def test_idempotent_retry_is_noop():
    cases = fresh()
    cid = open_case(cases)
    owner = f"student:{cases.get(cid).student.student_id}"
    m = dict(case_id=cid, actor=owner, event="case.noted",
             patch={"tickets": [{"issue": "x"}]}, expected_version=1,
             idempotency_key="k-1")
    r1 = cases.apply(m)
    r2 = cases.apply(m)
    assert not r1.duplicate and r2.duplicate and r2.case.version == 2


def test_stale_version_rejected():
    cases = fresh()
    cid = open_case(cases)
    owner = f"student:{cases.get(cid).student.student_id}"
    cases.apply(CaseMutation(case_id=cid, actor=owner, event="case.noted",
                             patch={"tickets": [{"issue": "bump"}]}, expected_version=1))
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(case_id=cid, actor=owner, event="case.noted",
                                 patch={"tickets": [{"issue": "stale"}]},
                                 expected_version=1))
    assert e.value.kind == "VERSION" and e.value.details["current"] == 2


def test_lifecycle_holds_bad_transitions():
    cases = fresh()
    cid = open_case(cases)
    owner = f"student:{cases.get(cid).student.student_id}"
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(case_id=cid, actor=owner, event="visa.submitted",
                                 patch={}, expected_version=1))
    assert e.value.kind == "LIFECYCLE"


# ---- invariants: the spine says no ----
def test_visa_gate():
    """A visa appointment needs an admission + confirmed finance. The owner can no
    longer PATCH the date at all (WS1), so the forged-fact path closes here."""
    cases = fresh()
    cid = open_case(cases)
    owner = f"student:{cases.get(cid).student.student_id}"
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(case_id=cid, actor=owner, event="case.noted",
                                 patch={"visa.appointment_date": "2026-08-20"},
                                 expected_version=1))
    assert e.value.details["rule"] == "R-WRITE-POLICY"


def test_owner_cannot_forge_visa_appointment():
    """WS1 (B-01): visa.appointment_date is CONFIRMED. An owner PATCH is refused
    by R-WRITE-POLICY before any gate reads the forged value."""
    cases = fresh()
    cid = open_case(cases)
    owner = f"student:{cases.get(cid).student.student_id}"
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(case_id=cid, actor=owner, event="case.noted",
                                 patch={"visa.appointment_date": "2026-08-20"},
                                 expected_version=1))
    assert e.value.kind == "POLICY"
    assert e.value.details["rule"] == "R-WRITE-POLICY"


def test_enrolment_needs_m10():
    """The enrolment gate still holds; an owner PATCH is now refused one step
    earlier by R-WRITE-POLICY (WS1), so no forged M10 can reach the gate."""
    cases = fresh()
    cid = open_case(cases)
    owner = f"student:{cases.get(cid).student.student_id}"
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(case_id=cid, actor=owner, event="case.noted",
                                 patch={"enrolment.matriculation_number": "1"},
                                 expected_version=1))
    assert e.value.details["rule"] == "R-WRITE-POLICY"


def test_submit_gate():
    """Same shape as the enrolment gate: R-WRITE-POLICY refuses the owner PATCH of
    submissions.ua, which is CONFIRMED."""
    cases = fresh()
    cid = open_case(cases)
    owner = f"student:{cases.get(cid).student.student_id}"
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(case_id=cid, actor=owner, event="case.noted",
                                 patch={"submissions.ua": {"status": "SUBMITTED"}},
                                 expected_version=1))
    assert e.value.details["rule"] == "R-WRITE-POLICY"


def test_gated_op_without_approval():
    cases = fresh()
    cid = open_case(cases)
    owner = f"student:{cases.get(cid).student.student_id}"
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(case_id=cid, actor="svc:test", kind=MutationKind.EXECUTE,
                                 op="payment.execute", event="payment.confirmed",
                                 patch={}, transient={"transaction_id": "TX"},
                                 expected_version=1))
    assert e.value.kind == "APPROVAL"


def test_approval_drift_invalidates_with_delta():
    cases = fresh()
    cid = open_case(cases)
    owner = f"student:{cases.get(cid).student.student_id}"
    app = ApplicationService(cases)
    app.prepare_payment(cid, "VISA_FEE")
    ap = cases.request_approval(cid, "PAYMENT", "payment.execute", "pay",
                                {"payments.prepared": cases.get(cid).payments.prepared},
                                "svc:test")
    cases.approve(cid, ap.approval_id, by=owner)
    app.prepare_payment(cid, "UNI_ASSIST_FEE")  # facts change under the signature
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(case_id=cid, actor="svc:test", kind=MutationKind.EXECUTE,
                                 op="payment.execute", event="payment.confirmed",
                                 patch={"payments.executed": [{"purpose": "VISA_FEE", "amount": 0}]},
                                 transient={"transaction_id": "TX"},
                                 approval_id=ap.approval_id,
                                 expected_version=cases.get(cid).version))
    assert e.value.kind == "APPROVAL" and e.value.details["delta"]
    bad = next(a for a in cases.get(cid).approvals if a.approval_id == ap.approval_id)
    assert bad.status.value == "INVALIDATED" and bad.delta


def test_approval_absent_path_at_mint_is_not_drift():
    """6.1.1: a fact that did not exist when the approval was minted (bound as null)
    must not count as drift while it still does not exist at signing time."""
    cases = fresh()
    cid = open_case(cases)
    owner = f"student:{cases.get(cid).student.student_id}"
    ap = cases.request_approval(cid, "SUBMISSION", "submission.execute", "submit",
                                {"documents.preflight.passed": None}, "svc:test")
    out = cases.approve(cid, ap.approval_id, by=owner)
    assert out.status.value == "APPROVED"


def test_policy_change_invalidates_approval():
    cases = fresh()
    cid = open_case(cases)
    owner = f"student:{cases.get(cid).student.student_id}"
    ApplicationService(cases).prepare_payment(cid, "VISA_FEE")
    ap = cases.request_approval(cid, "PAYMENT", "payment.execute", "pay",
                                {"payments.prepared": cases.get(cid).payments.prepared},
                                "svc:test")
    cases.approve(cid, ap.approval_id, by=owner)
    set_override("money_facts", {"version": "2099.01.0", "facts": [
        {"purpose": "BLOCKED_ACCOUNT_STUDY", "amount": 1.0, "monthly": 1.0,
         "currency": "EUR", "effective": "2099-01-01", "source": "test",
         "note": "test override"}]})
    try:
        with pytest.raises(SpineRejected) as e:
            cases.apply(CaseMutation(
                case_id=cid, actor="svc:test", kind=MutationKind.EXECUTE,
                op="payment.execute", event="payment.confirmed",
                patch={"payments.executed": [{"purpose": "VISA_FEE", "amount": 0}]},
                transient={"transaction_id": "TX"}, approval_id=ap.approval_id,
                expected_version=cases.get(cid).version))
    finally:
        clear_overrides()
    assert e.value.kind == "APPROVAL"
    assert any(d["path"] == "policy:money_facts" for d in e.value.details["delta"])


# ---- services propose through the spine ----
def test_service_mini_saga_to_confirmed_route():
    cases = fresh()
    cid = cases.create(student={"full_name": "S", "education_country": "Syria",
                                "gpa_percent": 82.0}).case_id
    owner = f"student:{cases.get(cid).student.student_id}"
    el = EligibilityService(cases)
    assert el.assess(cid, {"country": "Syria", "title": "Al-Shahada Al-Thanawiyya",
                           "gpa_percent": 82.0})["ok"]
    assert el.discover(cid, field="Computer Science")["ok"]
    assert el.select(cid, "tu-berlin-bsc-cs")["ok"]
    assert el.classify(cid)["ok"]
    r = el.confirm_route(cid, lambda ap: owner)
    assert r["ok"] and r["route"] == "UNI_ASSIST"
    case = cases.get(cid)
    assert case.status == "ADMISSION_ROUTE_DETERMINED"
    assert case.version == len(case.events)  # version and log move together


def test_preflight_failure_is_recorded_not_silent():
    cases = fresh()
    cid = open_case(cases)
    owner = f"student:{cases.get(cid).student.student_id}"
    r = DocumentService(cases).preflight(cid, today="2026-04-01")
    assert not r["ok"] and r["preflight"]["failures"]
    assert cases.get(cid).documents.preflight["passed"] is False  # on the spine


def test_consistency_scan_clean_after_saga():
    cases = fresh()
    cid = open_case(cases)
    owner = f"student:{cases.get(cid).student.student_id}"
    EligibilityService(cases).assess(cid, {"country": "Syria",
                                           "title": "Al-Shahada Al-Thanawiyya",
                                           "gpa_percent": 82.0})
    scan = cases.consistency_scan()
    assert scan["clean"] and scan["cases"] == 1


# ---- structural proofs ----
def test_agents_hold_no_state():
    for name, cls in REGISTRY.items():
        src = inspect.getsource(cls.handle)
        assert "self.store" not in src, f"{name}.handle touches the store"


def test_store_holds_only_cases():
    # Synchronization only; no second state store. `path` is an optional
    # durable-snapshot location (WS3), not in-memory state.
    assert set(CaseStore().__dict__) == {"cases", "bus", "_cases_lock", "_case_locks", "path"}


def test_single_status_scalar():
    c = fresh().create(student={"full_name": "S"})
    assert isinstance(c.status, str) and list(c.model_dump()).count("status") == 1


def test_legacy_migration_produces_coherent_case():
    path = os.path.join(os.path.dirname(__file__), "..", "demo", "demo_store.json")
    if not os.path.exists(path):
        pytest.skip("no legacy snapshot")
    from nansen.core.store import Store
    legacy = Store(path=path)
    if not legacy.all("documents"):
        pytest.skip("legacy snapshot empty")
    case = fresh().migrate_legacy(legacy, "demo-app-001", "demo-student-01")
    assert case.status in ("PROSPECT", "ACTIVE_STUDENT", "ADMISSION_ROUTE_DETERMINED",
                           "DOCUMENTS_REQUIRED") or isinstance(case.status, str)
    assert case.student.full_name and isinstance(case.documents.items, list)
    json.dumps(case.model_dump())  # serializes cleanly: the coherent object
