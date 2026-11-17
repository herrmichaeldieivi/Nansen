"""Test-only durable execution contracts; no domain mutation authority."""
from __future__ import annotations
import hashlib
import json
from enum import Enum
from typing import Literal, Protocol
from pydantic import BaseModel, ConfigDict, Field, model_validator
from ..myassist_mock.execution import Command, Op

POLICY_VERSION = 'mock-policy-1'
SCHEMA_VERSION = 'mock-command-1'

class OperationClass(str, Enum):
    READ_ONLY = 'READ_ONLY'
    RETRY_SAFE_WRITE = 'RETRY_SAFE_WRITE'
    NON_IDEMPOTENT_WRITE = 'NON_IDEMPOTENT_WRITE'

# Explicit read-only reconciler per write.
RECONCILIATION = {Op.SELECT_COURSE: Op.INSPECT_ACCOUNT, Op.FILL_FORM: Op.INSPECT_FORM,
                  Op.UPLOAD_DOCUMENT: Op.INSPECT_DOCUMENTS, Op.STUDENT_FINALISE: Op.VERIFY_SUBMISSION}

# Conservative: no portal write is asserted retry-safe.
POLICIES = {
    Op.INSPECT_ACCOUNT: OperationClass.READ_ONLY, Op.FIND_COURSES: OperationClass.READ_ONLY,
    Op.INSPECT_FORM: OperationClass.READ_ONLY, Op.INSPECT_DOCUMENTS: OperationClass.READ_ONLY,
    Op.CHECKOUT: OperationClass.READ_ONLY, Op.VERIFY_SUBMISSION: OperationClass.READ_ONLY,
    Op.SELECT_COURSE: OperationClass.NON_IDEMPOTENT_WRITE,
    Op.FILL_FORM: OperationClass.NON_IDEMPOTENT_WRITE,
    Op.UPLOAD_DOCUMENT: OperationClass.NON_IDEMPOTENT_WRITE,
    Op.STUDENT_FINALISE: OperationClass.NON_IDEMPOTENT_WRITE,
}

class ExecutionRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    tenant_id: str = Field(pattern=r'^mock-[a-zA-Z0-9_-]{1,50}$')
    provider: Literal['MOCK_MY_ASSIST'] = 'MOCK_MY_ASSIST'
    account_id: str = Field(pattern=r'^mock-[a-zA-Z0-9_-]{1,50}$')
    resource_id: Literal['MOCK-CS-01', 'MOCK-CS-02']
    command: Command
    parent_action_id: str | None = None
    amount: Literal['75.00'] | None = None  # fixture only, not a live fee
    currency: Literal['EUR'] | None = None
    document_ref: Literal['mock-certificate'] | None = None
    document_sha256: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    @model_validator(mode='after')
    def registered(self):
        if self.command.operation not in POLICIES:
            raise ValueError('unknown or unsupported coordinator operation')
        if self.command.operation == Op.SELECT_COURSE and self.command.course_ref != self.resource_id:
            raise ValueError('resource and course mismatch')
        if self.parent_action_id and self.command.operation not in RECONCILIATION.values():
            raise ValueError('reconciliation must use a registered read operation')
        has_fee = self.command.operation == Op.STUDENT_FINALISE
        has_document = self.command.operation in (Op.UPLOAD_DOCUMENT, Op.STUDENT_FINALISE)
        if has_fee != (self.amount is not None and self.currency is not None):
            raise ValueError('synthetic fee and currency are required only for finalisation')
        if not has_fee and (self.amount is not None or self.currency is not None):
            raise ValueError('unexpected fee binding')
        fixture_hash = hashlib.sha256(b'%PDF-1.4\n% synthetic fixture only\n').hexdigest()
        if has_document != (self.document_ref == 'mock-certificate' and self.document_sha256 == fixture_hash):
            raise ValueError('exact synthetic document reference and hash required for this operation')
        if not has_document and (self.document_ref is not None or self.document_sha256 is not None):
            raise ValueError('unexpected document binding')
        return self

    def digest(self):
        return hashlib.sha256(canonical(self.model_dump(mode='json'))).hexdigest()

def canonical(obj: dict) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()

class SignedMessage(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    worker_id: str
    action_id: str
    lease_id: str
    fencing_token: int
    sequence: int = Field(ge=1)
    kind: Literal['START', 'HEARTBEAT', 'RESULT', 'CANCEL']
    command_digest: str
    payload: dict = Field(default_factory=dict)
    signature: str

class WorkerAuthenticator(Protocol):
    def verify(self, message: SignedMessage) -> bool: ...

class EvidenceVerifier(Protocol):
    def verify(self, action: dict, message: SignedMessage) -> bool: ...

class ApprovalValidator(Protocol):
    def validate(self, conn, action: dict, reference: str | None) -> bool: ...

class Claim(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    worker_id: str
    action_id: str
    nonce: str = Field(pattern=r'^[a-f0-9]{32,64}$')
    signature: str
