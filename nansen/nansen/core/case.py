"""ApplicationCase — the ONE canonical aggregate (manifesto Part IV).

One per-student, per-institution record holding every entity that matters.
This is not a dashboard aggregation — it is the actual source of truth,
read and written through directly. Domain services propose mutations;
only CaseStore.apply() can change this object, and only after schema,
lifecycle, invariant and approval checks.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator

from .lifecycle import STATES as LIFECYCLE_STATES


def _uid(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:8].upper()}" if prefix else uuid.uuid4().hex[:8]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Record(BaseModel):
    """Base for section records — tolerant at the edges, strict at the core."""

    model_config = {"extra": "allow"}


# ---------------- sections (manifesto entity list, verbatim) ----------------
class Student(Record):
    student_id: str = ""
    full_name: str = ""
    nationality: str = ""
    residence_country: str = ""
    birthdate: str = ""
    email: str = ""
    education_country: str = ""
    gpa_percent: float = 0.0


class Qualification(Record):
    certificate: dict = Field(default_factory=dict)
    hzb_category: str = ""
    pathway: str = ""
    aps_required: bool = False
    date_checked: str = ""
    notes: str = ""
    source: str = ""


class ProgrammeSet(Record):
    shortlist: list = Field(default_factory=list)
    selected: dict = Field(default_factory=dict)


class LanguageState(Record):
    status: str = ""
    required: list = Field(default_factory=list)
    plan: list = Field(default_factory=list)


class RouteState(Record):
    proposal: dict | None = None   # engine verdict (advisory, unapproved)
    confirmed: dict | None = None  # human-approved route (authoritative)
    route: str = ""                # convenience mirror of confirmed.route


class DocumentSet(Record):
    items: list = Field(default_factory=list)
    checklist: dict = Field(default_factory=dict)
    translations: list = Field(default_factory=list)
    qc: dict = Field(default_factory=dict)
    preflight: dict = Field(default_factory=dict)
    vpd: dict = Field(default_factory=dict)


class SubmissionState(Record):
    ua: dict = Field(default_factory=dict)
    portal: dict = Field(default_factory=dict)


class PaymentState(Record):
    prepared: list[dict] = Field(default_factory=list)  # approved-to-pay, not yet executed
    executed: list[dict] = Field(default_factory=list)  # gateway-confirmed, append-only


class AdmissionState(Record):
    status: str = "PENDING"  # PENDING | ACCEPT | CONDITIONAL | REJECT
    conditions: list = Field(default_factory=list)
    letter: bool = False
    decided_at: str = ""
    rejection_class: str = ""


class FinanceState(Record):
    case_id: str = ""
    type: str = "BLOCKED_ACCOUNT"
    status: str = "PENDING"  # PENDING | CONFIRMED | INSUFFICIENT
    amount_required: float = 0.0
    amount_provided: float = 0.0
    fact: dict = Field(default_factory=dict)


class VisaState(Record):
    case_id: str = ""
    mission: str = ""
    status: str = "NOT_STARTED"
    appointment_date: str = ""
    checklist_version: str = ""
    refusal_class: str = ""
    expiry: str = ""          # F-17: visa validity end (ISO), set on visa.granted; read by permit_review


class InsuranceState(Record):
    provider: str = ""
    policy_start: str = ""
    m10_receipt: str = ""


class HousingState(Record):
    options: list = Field(default_factory=list)
    secured: dict = Field(default_factory=dict)


class TravelState(Record):
    itinerary: dict = Field(default_factory=dict)
    arrival_date: str = ""    # F-18: planned/confirmed arrival (ISO), set by travel_plan / arrival; read by insurance + Anmeldung


class ResidenceState(Record):
    anmeldung: dict = Field(default_factory=dict)
    permit: dict = Field(default_factory=dict)


class OutreachState(Record):
    """Build 5.0 — the student's own CRM: who was contacted about which programme, what was asked, what came back.
    contacts: [{contact_id, name, email, kind, role, university, language, source_url, confirmed, added_at}]
    threads:  [{thread_id, contact_id, university, programme_id, question, touches:[{sent_at, subject, words, draft_status}],
                replies:[{received_at, class, summary, text_hash, confirmed_by}], status}]
    proposals: unconfirmed model output (contacts from research, reply classes) — never a record until confirmed."""
    contacts: list = Field(default_factory=list)
    threads: list = Field(default_factory=list)
    proposals: dict = Field(default_factory=dict)
    rules_version: str = ""


class EnrolmentState(Record):
    matriculation_number: str = ""
    semester: str = ""
    semester_fee_tx: str = ""
    courses: list = Field(default_factory=list)
    orientation: list = Field(default_factory=list)
    services: list = Field(default_factory=list)


# ---------------- approvals: a contract, not a checkbox ----------------
class ApprovalStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    INVALIDATED = "INVALIDATED"
    EXECUTED = "EXECUTED"


class Approval(BaseModel):
    approval_id: str = ""
    case_id: str = ""
    scope: str = ""          # ROUTE | PAYMENT | SUBMISSION | VISA | ENROLMENT
    op: str = ""             # gated op this approval covers, e.g. payment.execute
    summary: str = ""
    bound_paths: dict[str, Any] = Field(default_factory=dict)   # exact facts approved under
    bound_policy: dict[str, str] = Field(default_factory=dict)  # rule versions approved under
    facts_hash: str = ""
    status: ApprovalStatus = ApprovalStatus.PENDING
    requested_by: str = ""
    requested_at: str = ""
    approved_by: str = ""
    approved_at: str = ""
    executed_at: str = ""
    invalidated_reason: str = ""
    delta: list = Field(default_factory=list)
    origin: str = ""  # "": live approval | "legacy-migration": grandfathered by provenance

    model_config = {"extra": "allow"}


def approval_hash(bound_paths: dict, bound_policy: dict) -> str:
    blob = json.dumps({"p": bound_paths, "v": bound_policy}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


class CaseEvent(BaseModel):
    seq: int = 0
    ts: str = ""
    actor: str = ""
    kind: str = ""       # mutation kind
    event: str = ""      # lifecycle event
    summary: str = ""
    data: dict = Field(default_factory=dict)
    mutation_id: str = ""
    version: int = 0

    model_config = {"extra": "allow"}


# ---------------- the aggregate ----------------
class ApplicationCase(BaseModel):
    case_id: str
    student: Student = Field(default_factory=Student)
    university: str = ""
    programme_id: str = ""
    status: str = "PROSPECT"   # THE single status enum. Nothing else holds state.
    version: int = 0
    qualification: Qualification = Field(default_factory=Qualification)
    programmes: ProgrammeSet = Field(default_factory=ProgrammeSet)
    language: LanguageState = Field(default_factory=LanguageState)
    route: RouteState = Field(default_factory=RouteState)
    documents: DocumentSet = Field(default_factory=DocumentSet)
    deadlines: list = Field(default_factory=list)
    submissions: SubmissionState = Field(default_factory=SubmissionState)
    payments: PaymentState = Field(default_factory=PaymentState)
    admission: AdmissionState = Field(default_factory=AdmissionState)
    finance: FinanceState = Field(default_factory=FinanceState)
    visa: VisaState = Field(default_factory=VisaState)
    insurance: InsuranceState = Field(default_factory=InsuranceState)
    housing: HousingState = Field(default_factory=HousingState)
    travel: TravelState = Field(default_factory=TravelState)
    residence: ResidenceState = Field(default_factory=ResidenceState)
    enrolment: EnrolmentState = Field(default_factory=EnrolmentState)
    outreach: OutreachState = Field(default_factory=OutreachState)
    consents: dict = Field(default_factory=dict)
    tickets: list = Field(default_factory=list)
    grants: list[dict] = Field(default_factory=list)  # delegate grants {delegate_id, granted_at, granted_by, revoked}
    approvals: list[Approval] = Field(default_factory=list)
    events: list[CaseEvent] = Field(default_factory=list)
    policy_versions: dict[str, str] = Field(default_factory=dict)
    idempotency_keys: list[str] = Field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""

    model_config = {"extra": "forbid"}

    @field_validator("status")
    @classmethod
    def _valid_status(cls, v: str) -> str:
        if v not in LIFECYCLE_STATES:
            raise ValueError(f"unknown lifecycle status '{v}'")
        return v


# ---------------- mutations: the schema boundary ----------------
class MutationKind(str, Enum):
    PATCH = "PATCH"      # record a proposal outcome / advance lifecycle (ungated)
    APPROVE = "APPROVE"  # human decision on an approval (marks APPROVED/INVALIDATED)
    EXECUTE = "EXECUTE"  # perform a gated op (requires valid approval)
    POLICY = "POLICY"    # admin policy-data refresh (actor must be admin)


GATED_OPS = {"route.confirm", "payment.execute", "submission.execute",
             "visa.execute", "enrolment.execute"}


class CaseMutation(BaseModel):
    """Typed proposal. Nothing — human or AI — reaches the spine unvalidated."""

    mutation_id: str = Field(default_factory=_uid)
    case_id: str
    actor: str                                    # service / human / admin
    kind: MutationKind = MutationKind.PATCH
    op: str = ""                                  # EXECUTE only: gated op name
    event: str = ""                               # lifecycle event (may be record-only)
    patch: dict[str, Any] = Field(default_factory=dict)  # dotted-path -> value
    transient: dict[str, Any] = Field(default_factory=dict)  # agent outputs for gating, not stored
    approval_id: str = ""
    expected_version: int  # required: no silent optimistic-concurrency opt-out
    idempotency_key: str = ""
    basis: dict[str, Any] = Field(default_factory=dict)  # why: proposal refs, rule ids
    created_at: str = Field(default_factory=_now)

    model_config = {"extra": "forbid"}
