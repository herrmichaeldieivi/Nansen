"""Build 3.3 proof suite: R-ACTOR — who may speak, and on which channel.

v1 authority model:
  - classified actors only: student:{id} | delegate:{id} | svc:{name} | admin
  - the owning student may PATCH records and is the ONLY approver
    (approval is non-transferable in v1)
  - granted, unrevoked delegates may PATCH records (never grants/approve/execute)
  - services may PATCH, request approvals, and EXECUTE approved work
    (separation of duties: services propose, students dispose)
  - admin is policy-plane only: POLICY-kind, event-only, never case state
"""
import pytest

from nansen.core.bus import EventBus
from nansen.core.case import ApplicationCase, Approval, ApprovalStatus, CaseMutation, MutationKind
from nansen.core.case_store import CaseStore, SpineRejected
from nansen.core.invariants import check_all
from nansen.services.application import ApplicationService


def fresh():
    return CaseStore(bus=EventBus())


def open_case(cases, name="A"):
    return cases.create(student={"full_name": name}).case_id


def owner(cases, cid):
    return f"student:{cases.get(cid).student.student_id}"


def ver(cases, cid):
    return cases.get(cid).version


def note(cases, cid, actor, patch=None):
    return cases.apply(CaseMutation(
        case_id=cid, actor=actor, event="case.noted",
        patch=patch if patch is not None else {"tickets": [{"issue": "hi"}]},
        expected_version=ver(cases, cid)))


def rule_of(exc_info):
    return exc_info.value.details.get("rule")


def test_malformed_actors_rejected():
    cases = fresh()
    cid = open_case(cases)
    for bad_actor in ["rogue", "x", "", "student:", "delegate:", "svc:",
                      "admin:root", "bot:1", "human", "demo-human"]:
        with pytest.raises(SpineRejected) as e:
            note(cases, cid, bad_actor)
        assert e.value.kind == "APPROVAL" and rule_of(e) == "R-ACTOR", bad_actor


def test_reserved_actors_rejected_on_raw_mutations():
    cases = fresh()
    cid = open_case(cases)
    for reserved in ["spine", "system", "migration"]:
        with pytest.raises(SpineRejected) as e:
            note(cases, cid, reserved)
        assert rule_of(e) == "R-ACTOR", reserved


def test_owner_writes_own_case_only():
    cases = fresh()
    a, b = open_case(cases, "A"), open_case(cases, "B")
    assert note(cases, a, owner(cases, a)).case.version == 2
    with pytest.raises(SpineRejected) as e:
        note(cases, a, owner(cases, b))
    assert rule_of(e) == "R-ACTOR"


def test_delegate_lifecycle_grant_act_revoke():
    cases = fresh()
    cid = open_case(cases)
    me = owner(cases, cid)
    grant = {"delegate_id": "mom", "granted_at": "2026-01-01",
             "granted_by": me, "revoked": False}
    with pytest.raises(SpineRejected) as e:  # ungranted delegate: no
        note(cases, cid, "delegate:mom")
    assert rule_of(e) == "R-ACTOR"
    with pytest.raises(SpineRejected) as e:  # non-owner cannot grant
        note(cases, cid, "svc:x", {"grants": [grant]})
    assert rule_of(e) == "R-ACTOR"
    note(cases, cid, me, {"grants": [grant]})  # owner grants: yes
    assert note(cases, cid, "delegate:mom").case.version == 3  # delegate acts: yes
    with pytest.raises(SpineRejected) as e:  # delegate cannot manage grants
        note(cases, cid, "delegate:mom",
             {"grants": [grant, {**grant, "delegate_id": "dad"}]})
    assert rule_of(e) == "R-ACTOR"
    note(cases, cid, me, {"grants": [{**grant, "revoked": True}]})  # owner revokes
    with pytest.raises(SpineRejected) as e:  # revoked delegate: no
        note(cases, cid, "delegate:mom")
    assert rule_of(e) == "R-ACTOR"


def test_grants_shape_protected():
    cases = fresh()
    cid = open_case(cases)
    me = owner(cases, cid)
    with pytest.raises(SpineRejected) as e:  # non-dict: schema rejects first
        note(cases, cid, me, {"grants": ["mom"]})
    assert e.value.kind == "SCHEMA"
    with pytest.raises(SpineRejected) as e:
        note(cases, cid, me, {"grants": [{"revoked": False}]})
    assert rule_of(e) == "R-ACTOR"
    grant = {"delegate_id": "mom", "granted_at": "t", "granted_by": me,
             "revoked": False}
    note(cases, cid, me, {"grants": [grant]})
    with pytest.raises(SpineRejected) as e:  # deletion, not revocation
        note(cases, cid, me, {"grants": []})
    assert rule_of(e) == "R-ACTOR"
    with pytest.raises(SpineRejected) as e:  # non-revocation edit
        note(cases, cid, me, {"grants": [{**grant, "granted_at": "forged"}]})
    assert rule_of(e) == "R-ACTOR"
    note(cases, cid, me, {"grants": [{**grant, "revoked": True}]})
    with pytest.raises(SpineRejected) as e:  # un-revoke
        note(cases, cid, me, {"grants": [grant]})
    assert rule_of(e) == "R-ACTOR"


def test_only_owner_approves():
    cases = fresh()
    cid = open_case(cases)
    ap = cases.request_approval(cid, "PAYMENT", "payment.execute", "pay", {}, "svc:t")
    for impostor in ["delegate:mom", "svc:t", "admin", "", "student:OTHER"]:
        with pytest.raises(SpineRejected) as e:
            cases.approve(cid, ap.approval_id, by=impostor)
        assert rule_of(e) == "R-ACTOR", impostor
    assert cases.approve(cid, ap.approval_id,
                         by=owner(cases, cid)).status == ApprovalStatus.APPROVED


def test_only_services_request():
    cases = fresh()
    cid = open_case(cases)
    with pytest.raises(SpineRejected) as e:
        cases.request_approval(cid, "PAYMENT", "payment.execute", "pay", {},
                               owner(cases, cid))
    assert rule_of(e) == "R-ACTOR"
    with pytest.raises(SpineRejected) as e:
        cases.request_approval(cid, "PAYMENT", "payment.execute", "pay", {}, "admin")
    assert rule_of(e) == "R-ACTOR"


def test_only_services_execute():
    cases = fresh()
    cid = open_case(cases)
    app = ApplicationService(cases)
    prep = app.prepare_payment(cid, "VISA_FEE")["prep"]
    ap = cases.request_approval(cid, "PAYMENT", "payment.execute", "pay",
                                {"payments.prepared": cases.get(cid).payments.prepared},
                                "svc:t")
    cases.approve(cid, ap.approval_id, by=owner(cases, cid))
    with pytest.raises(SpineRejected) as e:  # even the owner cannot execute directly
        cases.apply(CaseMutation(
            case_id=cid, actor=owner(cases, cid), kind=MutationKind.EXECUTE,
            op="payment.execute", event="payment.confirmed",
            patch={"payments.executed": [{"purpose": "VISA_FEE",
                                          "amount": prep["amount"],
                                          "status": "CONFIRMED"}]},
            transient={"transaction_id": "T"}, approval_id=ap.approval_id,
            expected_version=ver(cases, cid)))
    assert rule_of(e) == "R-ACTOR"


def test_admin_policy_plane_only():
    cases = fresh()
    cid = open_case(cases)
    with pytest.raises(SpineRejected) as e:
        note(cases, cid, "admin")
    assert rule_of(e) == "R-ACTOR"
    with pytest.raises(SpineRejected) as e:
        cases.apply(CaseMutation(case_id=cid, actor="admin", kind=MutationKind.POLICY,
                                 event="policy.updated", patch={"tickets": []},
                                 expected_version=ver(cases, cid)))
    assert rule_of(e) == "R-ACTOR"
    out = cases.apply(CaseMutation(case_id=cid, actor="admin", kind=MutationKind.POLICY,
                                   event="policy.updated", patch={},
                                   expected_version=ver(cases, cid)))
    assert out.case.version == 2  # event-only policy note: the one allowed admin write


def test_services_act_within_records():
    cases = fresh()
    cid = open_case(cases)
    assert note(cases, cid, "svc:x").case.version == 2
    ap = cases.request_approval(cid, "PAYMENT", "payment.execute", "pay", {}, "svc:x")
    assert ap.status == ApprovalStatus.PENDING


def test_cover_requires_owner_signature():
    bad = ApplicationCase(case_id="CASE-SIG", student={"full_name": "S",
                                                       "student_id": "S1"},
                          route={"confirmed": {"route": "U"}},
                          approvals=[Approval(approval_id="A1", op="route.confirm",
                                              status=ApprovalStatus.EXECUTED,
                                              approved_by="student:OTHER")])
    assert "R-COVER" in [v["rule"] for v in check_all(bad)]
    good = ApplicationCase(case_id="CASE-SIG2", student={"full_name": "S",
                                                         "student_id": "S1"},
                           route={"confirmed": {"route": "U"}},
                           approvals=[Approval(approval_id="A1", op="route.confirm",
                                               status=ApprovalStatus.EXECUTED,
                                               approved_by="student:S1")])
    assert "R-COVER" not in [v["rule"] for v in check_all(good)]
