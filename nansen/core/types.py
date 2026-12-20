"""Typed primitives for the case aggregate (WS4 / S9).

Nothing in a case section is a bare ``dict`` once its section is migrated: money
is integer minor units, statuses are enums, and facts that are immutable once
written are frozen models.

Legacy tolerance (floats, ``{"amount": 75.0}``, ``qc_status``) lives in
``nansen.core.migrations`` and in ``mode="before"`` validators here, never in
the readers. Readers use attributes.
"""
from __future__ import annotations

import logging
import warnings
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import (BaseModel, BeforeValidator, ConfigDict, Field,
                      PlainSerializer, field_validator, model_validator)

log = logging.getLogger("nansen.types")

EUR = "EUR"


def _to_minor(value: Any) -> int:
    """Convert a legacy major-unit number to integer minor units (half-even)."""
    if isinstance(value, bool):
        raise ValueError("money cannot be a bool")
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"not a money amount: {value!r}") from exc
    if d.as_tuple().exponent < -2:
        log.warning("money value %r has more than two decimals; rounding half-even", value)
    return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_EVEN))


class Money(BaseModel):
    """Amount in integer minor units plus ISO-4217 currency. Never a float."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    amount_minor: int
    currency: Literal["EUR"] = EUR   # beta is EUR-only; widen deliberately

    @classmethod
    def from_major(cls, value: Any, currency: str = EUR) -> "Money":
        return cls(amount_minor=_to_minor(value), currency=currency)  # type: ignore[arg-type]

    @property
    def amount(self) -> Decimal:
        """Major units, for display only."""
        return (Decimal(self.amount_minor) / 100).quantize(Decimal("0.01"))

    def format(self, symbol: str = "€") -> str:
        return f"{symbol}{self.amount:,.2f}"

    def __str__(self) -> str:
        return self.format()


def _coerce_money(value: Any) -> Any:
    """Accept a Money, a model dump, or a legacy major-unit float."""
    if isinstance(value, Money):
        return value
    if isinstance(value, dict):
        if "amount_minor" in value:
            return value
        if "amount" in value:
            return {"amount_minor": _to_minor(value["amount"]),
                    "currency": value.get("currency", EUR)}
        raise ValueError(f"unrecognised money object: {sorted(value)}")
    if value is None:
        raise ValueError("money is required")
    return {"amount_minor": _to_minor(value), "currency": EUR}


MoneyField = Annotated[Money, BeforeValidator(_coerce_money)]


def _coerce_dt(value: Any) -> Any:
    """Reject naive datetimes at the boundary; keep stored values as aware UTC."""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError("naive datetime rejected; supply a timezone")
        return value
    # ISO strings are parsed by pydantic; ensure they carry an offset.
    if isinstance(value, str) and "T" in value and not value.endswith("Z") \
            and "+" not in value[10:]:
        raise ValueError(f"naive datetime string rejected: {value!r}")
    return value


AwareDatetime = Annotated[
    datetime,
    BeforeValidator(_coerce_dt),
    # A datetime stays typed inside the model but dumps as ISO everywhere, so
    # `json.dumps(case.model_dump())`, snapshots and event hashes never see an
    # unserialisable object.
    PlainSerializer(lambda v: v.isoformat() if v else None, return_type=str,
                    when_used="always"),
]


# ---------------- payments ----------------
class PaymentPurpose(str, Enum):
    UNI_ASSIST_FEE = "UNI_ASSIST_FEE"
    VPD_FEE = "VPD_FEE"
    VISA_FEE = "VISA_FEE"
    SEMESTER_FEE = "SEMESTER_FEE"


class PreparedStatus(str, Enum):
    PREPARED = "PREPARED"
    EXECUTED = "EXECUTED"
    CANCELLED = "CANCELLED"


class ExecutedStatus(str, Enum):
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"


class PreparedPayment(BaseModel):
    """An approved-to-pay intent. Not a payment; nothing has moved yet."""

    model_config = ConfigDict(extra="forbid")

    prep_id: str
    purpose: str
    amount: MoneyField
    status: PreparedStatus = PreparedStatus.PREPARED
    prepared_at: AwareDatetime | None = None


class ExecutedPayment(BaseModel):
    """A gateway-confirmed payment. Append-only: R-LEDGER counts these."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    transaction_id: str = ""
    prepared_id: str = ""   # the intent this execution settles (one-to-one, R-PAYMENT-MATCH)
    application_id: str = ""
    purpose: str = ""
    amount: MoneyField
    status: ExecutedStatus = ExecutedStatus.CONFIRMED
    receipt: str = ""
    date: AwareDatetime | None = None
    reason: str = ""


class NarrationProvenance(BaseModel):
    """Harness provenance attached to a voice. WS6 owns the final shape."""

    model_config = ConfigDict(extra="allow")   # harness metadata evolves; WS6 tightens

    reader: str = "none"
    model: str = ""
    prompt_version: str = ""
    latency_ms: float = 0.0
    floor_findings: int = 0
    ai_findings: int = 0
    fallback: bool = False


class Narration(BaseModel):
    """The advisory voice attached to a receipt. Never a decision, never confirmed
    except by the owner (R-AI-ADVISORY)."""

    model_config = ConfigDict(extra="forbid")

    mode: str = ""
    receipt_id: str = ""
    engine: str = ""
    explanation: str = ""
    explanation_status: str = "none"
    explanation_cites: list[str] = Field(default_factory=list)
    notes: list[dict[str, Any]] = Field(default_factory=list)
    reader: str = "none"
    confidence: float = Field(0.0, ge=0.0, le=1.0)
    needs_human: bool = False
    reason: str = ""
    uncited: list[str] = Field(default_factory=list)
    provenance: NarrationProvenance = Field(default_factory=NarrationProvenance)
    prompt_version: str = ""
    advisory: bool = True
    confirmed: bool = False
    confirmed_by: str = ""
    confirmed_at: str = ""
    transaction_id: str = ""

    @field_validator("*", mode="before")
    @classmethod
    def _none_is_empty(cls, v: Any, info) -> Any:
        # Agent code writes None for "no receipt id"; keep the model strict.
        field = cls.model_fields.get(info.field_name)
        if v is None and field is not None and field.annotation is str:
            return ""
        return v

    @property
    def is_confirmed(self) -> bool:
        return self.confirmed and bool(self.confirmed_by)


def _coerce_prepared(value: Any) -> Any:
    if isinstance(value, PreparedPayment):
        return value
    if not isinstance(value, dict):
        raise ValueError(f"prepared payment must be an object, got {type(value).__name__}")
    out = dict(value)
    out.setdefault("prep_id", "")
    if "executed_at" in out and "prepared_at" not in out:   # defensive alias
        out["prepared_at"] = out.pop("executed_at")
    return out


def _coerce_executed(value: Any) -> Any:
    if isinstance(value, ExecutedPayment):
        return value
    if not isinstance(value, dict):
        raise ValueError(f"executed payment must be an object, got {type(value).__name__}")
    out = dict(value)
    out.setdefault("transaction_id", "")
    return out


PreparedPaymentField = Annotated[PreparedPayment, BeforeValidator(_coerce_prepared)]
ExecutedPaymentField = Annotated[ExecutedPayment, BeforeValidator(_coerce_executed)]


class PaymentState(BaseModel):
    """`prepared` is approved-to-pay; `executed` is gateway-confirmed and frozen.
    `voice` is the latest payment's narration (history stays in the ledger)."""

    model_config = ConfigDict(extra="forbid")

    prepared: list[PreparedPaymentField] = Field(default_factory=list)
    executed: list[ExecutedPaymentField] = Field(default_factory=list)
    voice: Narration | None = None


def money(value: Any) -> Money:
    """Public helper for writers that hold a major-unit number."""
    return Money.from_major(value)


# ---------------- submissions ----------------

class UaStatus(str, Enum):
    """uni-assist's answer about the file. Forward-only: a formal rejection is
    terminal until a counsellor re-submits under a fresh approved execution."""

    SUBMITTED = "SUBMITTED"
    UNDER_REVIEW = "UNDER_REVIEW"
    FORWARDED = "FORWARDED"
    VPD_ISSUED = "VPD_ISSUED"
    REJECTED_FORMAL = "REJECTED_FORMAL"


class PortalStatus(str, Enum):
    """The university portal's answer about a direct application."""

    SUBMITTED = "SUBMITTED"
    UNDER_REVIEW = "UNDER_REVIEW"
    ADMITTED = "ADMITTED"
    CONDITIONAL = "CONDITIONAL"
    REJECTED = "REJECTED"


class UaSubmission(BaseModel):
    """One uni-assist submission record.

    Creation needs an approved EXECUTE; the status then evolves forward via
    recorded outcomes (R-LEDGER); every other field is write-once.
    ``status = None`` means never submitted (the pre-WS4 shape was `{}`).
    """

    model_config = ConfigDict(extra="forbid")

    uni_assist_id: str = ""
    status: UaStatus | None = None
    submitted_at: str = ""
    approval_id: str = ""


class PortalSubmission(BaseModel):
    """One direct-portal submission record. Same rules as UaSubmission."""

    model_config = ConfigDict(extra="forbid")

    submission_id: str = ""
    status: PortalStatus | None = None
    vpd_used: str = ""
    approval_id: str = ""


# ---------------- documents ----------------
class DocumentStatus(str, Enum):
    UPLOADED = "UPLOADED"
    HOLD = "HOLD"
    VALIDATED = "VALIDATED"
    TRANSLATED = "TRANSLATED"
    REJECTED = "REJECTED"
    SUPERSEDED = "SUPERSEDED"


class TranslationStatus(str, Enum):
    CERTIFIED = "CERTIFIED"
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"


class QcStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"


class VpdStatus(str, Enum):
    SUBMITTED = "SUBMITTED"
    ISSUED = "ISSUED"


class FindingSeverity(str, Enum):
    """Mirrors harness.kernel.Severity; kept local so core never imports harness."""

    INFO = "INFO"
    WARN = "WARN"
    BLOCK = "BLOCK"


class DocumentFinding(BaseModel):
    """A harness finding raised against one document (or one translation)."""

    model_config = ConfigDict(extra="forbid")

    code: str = ""
    severity: FindingSeverity = FindingSeverity.WARN
    document_ref: str = ""
    message: str = ""
    evidence: str = ""
    confidence: float = Field(0.0, ge=0.0, le=1.0)


class DocumentReading(BaseModel):
    """The AI's proposal for one document. Never fact until the owner confirms."""

    model_config = ConfigDict(extra="forbid")

    proposed: dict[str, Any] = Field(default_factory=dict)
    confidence: float = Field(0.0, ge=0.0, le=1.0)
    reader: str = "none"
    prompt_version: str = ""
    model: str = ""
    at: str = ""
    confirmed: bool = False
    confirmed_by: str = ""
    confirmed_at: str = ""
    label_mismatch: bool = False
    accepted: dict[str, Any] = Field(default_factory=dict)
    corrections: dict[str, Any] = Field(default_factory=dict)

    @property
    def is_confirmed(self) -> bool:
        return self.confirmed and bool(self.confirmed_by)


class DocumentItem(BaseModel):
    """One file in the vault. Metadata is fact; `reading` is advisory."""

    model_config = ConfigDict(extra="forbid")

    document_id: str = ""
    application_id: str = ""
    type: str = "Other"
    original_language: str = "en"
    file_url: str = ""
    checksum: str = ""
    certified: bool = False
    status: DocumentStatus = DocumentStatus.UPLOADED
    needs_translation: bool = False
    upload_date: str = ""
    client_ref: str = ""
    content: str = ""
    translation_id: str = ""
    verification_notes: str = ""
    superseded_at: str = ""
    # values the owner has confirmed (or declared) on the document
    holder_name: str = ""
    issuer: str = ""
    issue_date: str = ""
    expiry_date: str = ""
    grade: str = ""
    pages_seen: int | None = None
    pages_expected: int | None = None
    pages_missing: bool = False
    has_official_stamp: bool = False
    has_signature: bool = False
    # advisory harness output
    reading: DocumentReading | None = None
    findings: list[DocumentFinding] = Field(default_factory=list)
    qc_findings: list[DocumentFinding] = Field(default_factory=list)

    @field_validator("*", mode="before")
    @classmethod
    def _none_is_empty(cls, v: Any, info) -> Any:
        # Agents write None for "no document id"; keep the model strict.
        field = cls.model_fields.get(info.field_name)
        if v is None and field is not None and field.annotation is str:
            return ""
        return v


class TranslationItem(BaseModel):
    """A translation pair: original document ↔ certified DE/EN text."""

    model_config = ConfigDict(extra="forbid")

    translation_id: str = ""
    document_id: str = ""
    type: str = ""
    source_lang: str = ""
    target_lang: str = ""
    translator: str = ""
    status: TranslationStatus = TranslationStatus.CERTIFIED
    certified: bool = False
    completed_at: str = ""
    checked_at: str = ""
    client_ref: str = ""
    findings: list[DocumentFinding] = Field(default_factory=list)

    @field_validator("*", mode="before")
    @classmethod
    def _none_is_empty(cls, v: Any, info) -> Any:
        # `_dispatch` writes document_id=None when the source is not a dict.
        field = cls.model_fields.get(info.field_name)
        if v is None and field is not None and field.annotation is str:
            return ""
        return v


class Checklist(BaseModel):
    """What the route + country demand, and what the vault currently holds."""

    model_config = ConfigDict(extra="forbid")

    required: list[str] = Field(default_factory=list)
    have: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    advisory: list[str] = Field(default_factory=list)
    held: list[str] = Field(default_factory=list)


class QcResult(BaseModel):
    """The QC gate's verdict. `status` is the single spelling (v1 wrote
    `qc_status`; the before-validator accepts it and migrations rewrite it)."""

    model_config = ConfigDict(extra="forbid")

    status: QcStatus = QcStatus.FAIL
    issues: list[str] = Field(default_factory=list)
    checked: int = 0
    failure_code: str = ""
    reader: str = "none"
    needs_human: bool = False

    @model_validator(mode="before")
    @classmethod
    def _accept_qc_status(cls, v: Any) -> Any:
        # v1 spelled the verdict `qc_status`; one spelling now (`status`).
        if isinstance(v, dict) and "qc_status" in v:
            v = dict(v)
            v["status"] = v.pop("qc_status")
        return v

    @field_validator("status", mode="before")
    @classmethod
    def _accept_type(cls, v: Any) -> Any:
        return QcStatus(v) if v in ("PASS", "FAIL") else v


class PreflightFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section: str = ""
    check: str = ""
    detail: str = ""


class PreflightResult(BaseModel):
    """One preflight run: which gate it was for, and what it found."""

    model_config = ConfigDict(extra="forbid")

    # None = never run (v1 stored `{}`); False = ran and failed.
    # Collapsing those two would turn "not checked" into "checked and bad".
    passed: bool | None = None
    failures: list[PreflightFinding] = Field(default_factory=list)
    warnings: list[PreflightFinding] = Field(default_factory=list)
    checked: int = 0
    for_university: bool = False
    today: str = ""


class VpdState(BaseModel):
    """The uni-assist preliminary review (VPD), if the route needs one."""

    model_config = ConfigDict(extra="forbid")

    vpd_id: str = ""
    status: VpdStatus | None = None
    expiry: str = ""
    submitted_at: str = ""
    note: str = ""


class DocumentSetModel(BaseModel):
    """`documents` — the vault, the checklist, and every gate result."""

    model_config = ConfigDict(extra="forbid")

    items: list[DocumentItem] = Field(default_factory=list)
    checklist: Checklist = Field(default_factory=Checklist)
    translations: list[TranslationItem] = Field(default_factory=list)
    qc: QcResult = Field(default_factory=QcResult)
    preflight: PreflightResult = Field(default_factory=PreflightResult)
    vpd: VpdState = Field(default_factory=VpdState)
