"""Pydantic data models — JSON schemas from report Section 5 + workflow entities."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


def _uid() -> str:
    return str(uuid.uuid4())


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------- enums ----------------
class HZBCategory(str, Enum):
    DIRECT_GENERAL = "DIRECT_GENERAL"          # direct general HZB
    SUBJECT_RESTRICTED = "SUBJECT_RESTRICTED"  # subject-restricted HZB
    STUDIENKOLLEG = "STUDIENKOLLEG"            # must attend Studienkolleg / Feststellungsprüfung
    UNKNOWN = "UNKNOWN"                        # needs human review


class RouteType(str, Enum):
    UNI_ASSIST = "UNI_ASSIST"
    HOCHSCHULSTART = "HOCHSCHULSTART"
    DIRECT = "DIRECT"
    STUDIENKOLLEG = "STUDIENKOLLEG"


class AppStatus(str, Enum):
    PROSPECT = "PROSPECT"
    QUALIFIED = "QUALIFIED"
    ROUTE_DECIDED = "ROUTE_DECIDED"
    DOCS_READY = "DOCS_READY"
    SUBMITTED = "SUBMITTED"
    UNDER_REVIEW = "UNDER_REVIEW"
    ADMISSION = "ADMISSION"
    FINANCING = "FINANCING"
    VISA_PROCESS = "VISA_PROCESS"
    ARRIVED = "ARRIVED"
    REGISTERED = "REGISTERED"
    ENROLLED = "ENROLLED"
    ACTIVE_STUDENT = "ACTIVE_STUDENT"
    BLOCKED = "BLOCKED"


class DocStatus(str, Enum):
    UPLOADED = "UPLOADED"
    TRANSLATION_PENDING = "TRANSLATION_PENDING"
    TRANSLATED = "TRANSLATED"
    VALIDATED = "VALIDATED"
    MISSING = "MISSING"
    REJECTED = "REJECTED"


class Decision(str, Enum):
    ACCEPT = "ACCEPT"
    CONDITIONAL = "CONDITIONAL"
    REJECT = "REJECT"
    PENDING = "PENDING"


# ---------------- entities (report §5) ----------------
class UserProfile(BaseModel):
    user_id: str = Field(default_factory=_uid)
    full_name: str = "Demo Student"
    nationality: str = "Syrian"
    residence_country: str = "Jordan"
    birthdate: str = "2002-05-01"
    email: str = "student@example.com"
    education_country: str = "Syria"
    school_leaving_year: int = 2020
    gpa_percent: float = 82.0
    subjects: list[str] = Field(default_factory=lambda: ["Maths", "Physics", "English"])
    german_level: str = "A2"      # CEFR or "none"
    english_level: str = "B2"
    english_test: Optional[str] = None   # e.g. "IELTS 6.5"
    german_test: Optional[str] = None    # e.g. "TestDaF 4x4"
    field_of_interest: str = "Computer Science"
    degree_level: str = "BACHELOR"


class CertificateInfo(BaseModel):
    country: str = "Syria"
    year: int = 2020
    title: str = "Al-Shahada Al-Thanawiyya (Baccalauréat)"
    gpa_percent: float = 82.0
    subjects: list[str] = Field(default_factory=lambda: ["Maths", "Physics"])


class HZBResult(BaseModel):
    category: HZBCategory = HZBCategory.UNKNOWN
    pathway: str = ""
    date_checked: str = Field(default_factory=_now)
    notes: str = ""
    aps_required: bool = False  # China/India/Vietnam APS rule


class ProgrammeRecord(BaseModel):
    programme_id: str = Field(default_factory=_uid)
    university: str = ""
    faculty: str = ""
    degree: str = "BACHELOR"
    field_of_study: str = ""
    language: str = "GERMAN"  # GERMAN | ENGLISH | BILINGUAL
    hzb_requirement: str = "DIRECT_GENERAL"
    grade_requirement: float = 0.0
    subject_requirements: list[str] = Field(default_factory=list)
    language_cert_required: list[str] = Field(default_factory=list)
    application_route: str = "UNI_ASSIST"
    deadline: str = "2026-07-15"
    international_deadline: str = "2026-07-15"
    tuition_fee: float = 0.0
    semester_fee: float = 300.0
    nc_required: bool = False
    special_tests: list[str] = Field(default_factory=list)
    city: str = ""


class Application(BaseModel):
    application_id: str = Field(default_factory=_uid)
    user_id: str = ""
    programme_id: str = ""
    status: AppStatus = AppStatus.PROSPECT
    route: Optional[RouteType] = None
    created_at: str = Field(default_factory=_now)
    updated_at: str = Field(default_factory=_now)
    admission_decision: Decision = Decision.PENDING
    conditions: list[str] = Field(default_factory=list)
    notes: str = ""


class Document(BaseModel):
    document_id: str = Field(default_factory=_uid)
    application_id: str = ""
    type: str = "Passport"  # Passport, DegreeCertificate, Transcript, ...
    original_language: str = "en"
    translation_language: Optional[str] = None
    file_url: str = ""
    certified: bool = False
    issued_by: str = ""
    issue_date: str = ""
    expiry_date: str = ""
    status: DocStatus = DocStatus.UPLOADED
    verification_notes: str = ""


class Deadline(BaseModel):
    deadline_id: str = Field(default_factory=_uid)
    application_id: str = ""
    type: str = "APPLICATION"  # APPLICATION, DOCUMENT_SUBMISSION, VISA_APPT, ...
    due_date: str = ""
    completed: bool = False
    alert_sent: bool = False
    dependencies: list[str] = Field(default_factory=list)
    notes: str = ""


class VisaCase(BaseModel):
    visa_case_id: str = Field(default_factory=_uid)
    application_id: str = ""
    mission: str = ""  # e.g. "German Embassy Amman"
    status: str = "NOT_STARTED"  # APPOINTMENT_SCHEDULED, SUBMITTED, GRANTED, REJECTED
    appointment_date: str = ""
    documents_submitted: list[str] = Field(default_factory=list)
    submitted_at: str = ""
    decision_date: str = ""
    notes: str = ""


class FinanceCase(BaseModel):
    finance_case_id: str = Field(default_factory=_uid)
    application_id: str = ""
    type: str = "BLOCKED_ACCOUNT"  # BLOCKED_ACCOUNT, SPONSOR, SCHOLARSHIP
    amount_required: float = 11904.0  # €992/mo × 12 (report §1/§4)
    amount_provided: float = 0.0
    currency: str = "EUR"
    status: str = "PENDING"  # PENDING, CONFIRMED, INSUFFICIENT
    proof_docs: list[str] = Field(default_factory=list)
    expiry: str = ""


class HousingCase(BaseModel):
    housing_case_id: str = Field(default_factory=_uid)
    user_id: str = ""
    city: str = ""
    type: str = "DORM"  # DORM, WG, APT
    status: str = "SEARCHING"  # SEARCHING, APPLIED, SECURED
    provider: str = ""
    contract_start: str = ""
    contract_end: str = ""
    notes: str = ""


class AdmissionDecision(BaseModel):
    decision_id: str = Field(default_factory=_uid)
    application_id: str = ""
    status: Decision = Decision.PENDING
    conditions: list[str] = Field(default_factory=list)
    decision_date: str = Field(default_factory=_now)
    expiry_date: str = ""
    notes: str = ""


class PaymentRecord(BaseModel):
    transaction_id: str = Field(default_factory=_uid)
    application_id: str = ""
    purpose: str = "UNI_ASSIST_FEE"  # UNI_ASSIST_FEE, VISA_FEE, SEMESTER_FEE
    amount: float = 0.0
    currency: str = "EUR"
    status: str = "PENDING"  # PENDING, CONFIRMED, REJECTED
    receipt: str = ""
    date: str = Field(default_factory=_now)


class ConsentRecord(BaseModel):
    user_id: str = ""
    categories: dict[str, bool] = Field(default_factory=dict)
    updated_at: str = Field(default_factory=_now)
    retention_until: str = ""
