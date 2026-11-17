"""Provider-independent boundaries for a future My assist execution adapter.

Contracts alone do not authorise actions or mutate cases. Mock evidence is NEVER
proof of a real-world event; services must validate origin and evidence separately.
"""
from __future__ import annotations

from enum import Enum
from typing import Protocol, TypeVar, runtime_checkable
from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ObservationOrigin(str, Enum):
    MOCK = "MOCK"
    PORTAL = "PORTAL"


class ActionState(str, Enum):
    PREPARED = "PREPARED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    AWAITING_STUDENT = "AWAITING_STUDENT"
    VERIFYING = "VERIFYING"
    SUCCEEDED = "SUCCEEDED"
    FAILED_SAFE = "FAILED_SAFE"
    OUTCOME_UNKNOWN = "OUTCOME_UNKNOWN"
    CANCELLED = "CANCELLED"


class Course(StrictModel):
    remote_ref: str
    university: str
    programme: str
    degree: str
    semester: str


class PortalDocument(StrictModel):
    document_ref: str
    filename: str
    category: str


class Checkout(StrictModel):
    course: Course
    amount: str = Field(pattern=r"^\d+\.\d{2}$")
    currency: str = "EUR"
    payment_route: str
    submits_on_payment: bool


class EvidenceRef(StrictModel):
    kind: str
    reference: str
    sha256: str | None = None


class Observation(StrictModel):
    """A reported observation, not by itself a trusted or authorised result."""
    origin: ObservationOrigin
    page_key: str
    state: str
    course: Course | None = None
    documents: tuple[PortalDocument, ...] = ()
    checkout: Checkout | None = None
    application_ref: str | None = None
    evidence: tuple[EvidenceRef, ...] = ()


class MyAssistAdapter(Protocol):
    """Stable *proposed* operations. Implementations must not mutate CaseStore.

    Application services remain responsible for authorisation, locking, approvals,
    validation of observations, and writing to the spine. No live implementation
    or worker is supplied by this package yet.
    """
    async def inspect_account(self, session_id: str) -> Observation: ...
    async def inspect_documents(self, session_id: str) -> Observation: ...
    async def find_courses(self, session_id: str, query: str) -> tuple[Course, ...]: ...
    async def inspect_checkout(self, session_id: str) -> Observation: ...
    async def verify_submission(self, session_id: str) -> Observation: ...


RequestT = TypeVar('RequestT', contravariant=True)
ResponseT = TypeVar('ResponseT', covariant=True)


@runtime_checkable
class ExecutionAdapter(Protocol[RequestT, ResponseT]):
    """Narrow execution seam; concrete command/result models are validated by the adapter.

    This is not an authorisation boundary. The supervisor/service must validate
    the response and its provenance before applying any domain mutation.
    """
    async def run(self, command: RequestT) -> ResponseT: ...
