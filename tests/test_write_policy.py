"""WS1 — R-WRITE-POLICY table and fuzz tests.

Two guarantees are checked here:

  1. the versioned table (`nansen/data/write_policy.json`) classifies every path
     we know about, and the class decides whether a user actor may create it;
  2. no student/delegate PATCH can create an ATTESTED, CONFIRMED, DERIVED or
     SYSTEM fact on a live case, so the gates can never read a forged value
     (B-01).

The table test is generated from the policy file on purpose: adding a rule
without adding a sample (or vice versa) fails until both are updated together.
"""
import pytest

from nansen.core.bus import EventBus
from nansen.core.case import CaseMutation
from nansen.core.case_store import CaseStore, SpineRejected
from nansen.core.policy import get_write_policy
from nansen.core.write_policy import check_write_policy

# One concrete path per rule, with a schema-valid value a forger might try.
SAMPLES: dict[str, tuple[str, object]] = {
    "student.*": ("student.full_name", "Forged Name"),
    "qualification.certificate": ("qualification.certificate", {"hzb": "FORGED"}),
    "qualification.language_levels": ("qualification.language_levels", [{"level": "C2"}]),
    "qualification.*": ("qualification.hzb_category", "FORGED"),
    "programmes.*": ("programmes.selected", {"programme_id": "forged"}),
    "programme_id": ("programme_id", "forged"),
    "university": ("university", "forged"),
    "tickets": ("tickets", [{"issue": "forged"}]),
    "housing.*": ("housing.secured", {"address": "forged"}),
    "outreach.*": ("outreach.rules_version", "forged"),
    "grants.*": ("grants", [{"delegate_id": "forged"}]),
    "travel.itinerary": ("travel.itinerary", {"to": "forged"}),
    "admission.*": ("admission.status", "ACCEPT"),
    "finance.*": ("finance.status", "CONFIRMED"),
    "insurance.*": ("insurance.m10_receipt", "FORGED"),
    "documents.qc": ("documents.qc", {"status": "PASS"}),
    "documents.preflight": ("documents.preflight", {"passed": True}),
    "documents.vpd": ("documents.vpd", {"ok": True}),
    "visa.mission": ("visa.mission", "forged"),
    "visa.status": ("visa.status", "GRANTED"),
    "visa.appointment_date": ("visa.appointment_date", "2026-08-20"),
    "visa.case_id": ("visa.case_id", "FORGED"),
    "visa.dossier": ("visa.dossier", {"docs": 7}),
    "residence.*": ("residence.anmeldung", {"address": "forged"}),
    "route.confirmed": ("route.confirmed", {"route": "forged"}),
    "route.proposal": ("route.proposal", {"route": "forged"}),
    "payments.prepared": ("payments.prepared", [{"purpose": "VISA_FEE"}]),
    "payments.executed": ("payments.executed", [{"purpose": "VISA_FEE"}]),
    "payments.voice": ("payments.voice", {"explanation": "forged"}),
    "submissions.*": ("submissions.ua", {"status": "SUBMITTED"}),
    "enrolment.matriculation_number": ("enrolment.matriculation_number", "FORGED"),
    "enrolment.semester_fee_tx": ("enrolment.semester_fee_tx", "FORGED-TX"),
    "version": ("version", 99),
    "events": ("events", []),
    "idempotency_keys": ("idempotency_keys", ["forged-key"]),
    "policy_versions": ("policy_versions", {"write_policy": "9.9.9"}),
    "created_at": ("created_at", "1999-01-01T00:00:00"),
    "updated_at": ("updated_at", "1999-01-01T00:00:00"),
    "case_id": ("case_id", "forged-case"),
    "student.student_id": ("student.student_id", "FORGED-ID"),
    "approvals": ("approvals", [{"approval_id": "forged", "scope": "VISA"}]),
    "status": ("status", "ACTIVE_STUDENT"),
    "deadlines": ("deadlines", [{"due": "1999-01-01"}]),
}

USER_ACTORS = ("student:STU-TEST", "delegate:DEL-TEST")
NON_DECLARED = {"ATTESTED", "CONFIRMED", "DERIVED", "SYSTEM"}


def rules():
    return get_write_policy()["rules"]


def test_every_rule_has_a_sample_and_back():
    """The generated table must track the policy file exactly."""
    assert set(SAMPLES) == set(rules()), (
        "write_policy.json and tests/test_write_policy.py drifted: "
        f"only in policy={sorted(set(rules()) - set(SAMPLES))}, "
        f"only in samples={sorted(set(SAMPLES) - set(rules()))}")


def test_user_write_table():
    """DECLARED is user-writable (per its actor list); every other class is not.

    ATTESTED/CONFIRMED are refused unless the owner is confirming an AI reading;
    DERIVED/SYSTEM belong to the spine and are refused for raw user PATCHes.
    """
    for pattern, rule in rules().items():
        path, _ = SAMPLES[pattern]
        fact_class = rule["class"]
        allowed = rule.get("actors", [])
        for actor in USER_ACTORS:
            verdict = check_write_policy(path, actor)
            if fact_class == "DECLARED":
                entry = "student" if actor.startswith("student:") else "delegate"
                if entry in allowed or "*" in allowed:
                    assert verdict is None, (pattern, actor, verdict)
                else:
                    assert verdict is not None, (pattern, actor)
            else:
                assert verdict is not None, (pattern, actor)
                assert verdict["fact_class"] == fact_class


def test_owner_confirmation_permits_only_proposed_fields():
    """A confirmed AI reading may land its proposed fields, nothing else."""
    reading = {"confirmed": True, "confirmed_by": "student:STU-TEST",
               "proposed": [{"fields": {"policy_number": "A123456789", "insurer": "TK"}}]}
    patch = {"insurance.reading": reading,
             "insurance.policy_number": "A123456789",
             "insurance.insurer": "TK"}
    assert check_write_policy("insurance.reading", "student:STU-TEST", None, patch) is None
    assert check_write_policy("insurance.policy_number", "student:STU-TEST", None, patch) is None
    # not proposed by the reading, so still attested/forbidden
    assert check_write_policy("insurance.m10_receipt", "student:STU-TEST", None, patch) is not None
    # a different actor cannot ride the owner's confirmation
    assert check_write_policy("insurance.policy_number", "student:OTHER", None, patch) is not None


@pytest.mark.parametrize("pattern", sorted(rules()))
def test_user_patch_cannot_create_non_declared_fact(pattern):
    """Fuzz: every non-DECLARED path is refused and the case does not move."""
    rule = rules()[pattern]
    if rule["class"] == "DECLARED":
        pytest.skip("DECLARED facts are the student's to declare")
    path, value = SAMPLES[pattern]

    cases = CaseStore(bus=EventBus())
    case = cases.create(student={"full_name": "Target"})
    cid = case.case_id
    owner = f"student:{case.student.student_id}"

    with pytest.raises(SpineRejected) as exc:
        cases.apply(CaseMutation(case_id=cid, actor=owner, event="case.noted",
                                 patch={path: value}, expected_version=case.version))
    assert exc.value.kind in {"POLICY", "INVARIANT", "APPROVAL", "SCHEMA"}, exc.value.kind
    assert cases.get(cid).version == case.version
    assert getattr(cases.get(cid), path.split(".")[0]) == getattr(case, path.split(".")[0])
