"""Bounded Playwright execution harness for the SYNTHETIC portal only.

No network outside a literal loopback origin, no real documents, no credentials,
no spine mutation, no persistent queue, no production worker trust boundary.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import secrets
from enum import Enum
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError


class Op(str, Enum):
    LOGIN = 'LOGIN'
    RECOVER_SESSION = 'RECOVER_SESSION'
    EXPIRE_SESSION = 'EXPIRE_SESSION'  # test fixture only
    INSPECT_ACCOUNT = 'INSPECT_ACCOUNT'
    FIND_COURSES = 'FIND_COURSES'
    SELECT_COURSE = 'SELECT_COURSE'
    FILL_FORM = 'FILL_FORM'
    INSPECT_FORM = 'INSPECT_FORM'
    UPLOAD_DOCUMENT = 'UPLOAD_DOCUMENT'
    INSPECT_DOCUMENTS = 'INSPECT_DOCUMENTS'
    CHECKOUT = 'CHECKOUT'
    STUDENT_FINALISE = 'STUDENT_FINALISE'  # simulated human input on synthetic portal only
    VERIFY_SUBMISSION = 'VERIFY_SUBMISSION'
    CLOSE_SESSION = 'CLOSE_SESSION'


WRITES = {Op.SELECT_COURSE, Op.FILL_FORM, Op.UPLOAD_DOCUMENT, Op.STUDENT_FINALISE}


class Command(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    action_id: str = Field(pattern=r'^[A-Za-z0-9_-]{1,64}$')
    operation: Op
    course_ref: Literal['MOCK-CS-01', 'MOCK-CS-02'] | None = None
    interrupt_after_effect: bool = False  # deterministic synthetic failure injection

    @model_validator(mode='after')
    def validate_shape(self):
        if (self.operation == Op.SELECT_COURSE) != (self.course_ref is not None):
            raise ValueError('course_ref required only for SELECT_COURSE')
        if self.interrupt_after_effect and self.operation not in WRITES:
            raise ValueError('interruption injection requires a mock write')
        return self


class Observation(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    origin: Literal['MOCK'] = 'MOCK'
    page_key: str
    signals: tuple[str, ...] = ()


class Result(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True)
    action_id: str
    operation: Op
    state: Literal['SUCCEEDED', 'FAILED_SAFE', 'OUTCOME_UNKNOWN', 'AWAITING_STUDENT']
    code: str
    observation: Observation | None = None
    worker_id: str
    session_id: str
    sequence: int = Field(ge=1)
    command_digest: str = Field(pattern=r'^[a-f0-9]{64}$')
    digest: str = Field(pattern=r'^[a-f0-9]{64}$')
    signature: str = Field(pattern=r'^[a-f0-9]{64}$')


class SafeStop(Exception):
    def __init__(self, code: str):
        self.code = code


def _canonical(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()


class MockWorker:
    """Single-process harness; self-contained test provenance is NOT production identity.

    Fixed fixtures deliberately prevent using this as an application automation tool.
    A result signature proves only that this test worker signed these mock bytes.
    """
    def __init__(self, base_url: str):
        u = urlsplit(base_url)
        if u.scheme != 'http' or u.hostname != '127.0.0.1' or not u.port or u.username or u.password or u.path not in ('', '/') or u.query or u.fragment:
            raise ValueError('mock worker requires a literal 127.0.0.1 HTTP origin with explicit port')
        self.base = f'http://127.0.0.1:{u.port}'
        self.worker_id = 'mock-worker-' + secrets.token_hex(8)
        self.session_id = 'mock-session-' + secrets.token_hex(8)
        self._key = secrets.token_bytes(32)
        self._seq = 0
        self._cache: dict[str, tuple[bytes, Result]] = {}
        self._lock = asyncio.Lock()
        self._uncertain: set[Op] = set()
        self._closed = False
        self._authenticated = False

    async def __aenter__(self):
        self._pw = await async_playwright().start()
        self._browser = await self._pw.chromium.launch(headless=True)
        self._context = await self._browser.new_context(accept_downloads=False, service_workers='block')
        async def restrict(route):
            u = urlsplit(route.request.url)
            if f'{u.scheme}://{u.netloc}' != self.base:
                await route.abort()
            else:
                await route.continue_()
        await self._context.route('**/*', restrict)
        self._page = await self._context.new_page()
        self._page.set_default_timeout(2000)
        return self

    async def resume_mock_fixture_session(self, cookies: list[dict]):
        """Test-only in-memory transfer of a synthetic cookie to a fresh context.

        Never use with real browser state. This fixture does not implement a
        session vault, login, authorisation, or a production takeover gateway.
        """
        if len(cookies) != 1 or cookies[0].get('name') != 'nansen_mock_session' or cookies[0].get('domain') != '127.0.0.1':
            raise ValueError('only the synthetic loopback session cookie is accepted')
        await self._context.add_cookies(cookies)
        await self._go('/', 'Mock applicant dashboard')
        await self._mock_marker()
        self._authenticated = True

    async def __aexit__(self, *_):
        self._closed = True
        if hasattr(self, '_context'):
            await self._context.close()
        if hasattr(self, '_browser'):
            await self._browser.close()
        if hasattr(self, '_pw'):
            await self._pw.stop()

    def verify(self, result: Result, *, expected_action_id: str, expected_session_id: str) -> bool:
        """Verify test provenance and expected context; caller separately handles replay.

        Production must replace this in-process key and verifier with authenticated
        workers, scoped job leases, evidence validation, expiry and replay storage.
        """
        if result.action_id != expected_action_id or result.session_id != expected_session_id or result.worker_id != self.worker_id:
            return False
        body = result.model_dump(mode='json', exclude={'digest', 'signature'})
        digest = hashlib.sha256(_canonical(body)).hexdigest()
        signature = hmac.new(self._key, digest.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(digest, result.digest) and hmac.compare_digest(signature, result.signature)

    def new_test_verifier(self):
        return TestProvenanceVerifier(self.worker_id, self.session_id, self._key)

    def _result(self, cmd: Command, state: str, code: str, obs: Observation | None = None) -> Result:
        self._seq += 1
        body = {'action_id': cmd.action_id, 'operation': cmd.operation.value, 'state': state,
                'code': code, 'observation': obs.model_dump(mode='json') if obs else None,
                'worker_id': self.worker_id, 'session_id': self.session_id, 'sequence': self._seq,
                'command_digest': hashlib.sha256(_canonical(cmd.model_dump(mode='json'))).hexdigest()}
        digest = hashlib.sha256(_canonical(body)).hexdigest()
        sig = hmac.new(self._key, digest.encode(), hashlib.sha256).hexdigest()
        return Result(**body, digest=digest, signature=sig)

    async def run(self, raw: Command | dict) -> Result:
        cmd = raw if isinstance(raw, Command) else Command.model_validate(raw)
        payload = _canonical(cmd.model_dump(mode='json'))
        async with self._lock:
            old = self._cache.get(cmd.action_id)
            if old:
                if old[0] != payload:
                    raise ValueError('action ID reused with different command')
                return old[1]  # exact replay returns same result, never repeats a click
            if self._closed:
                result = self._result(cmd, 'FAILED_SAFE', 'SESSION_CLOSED')
            elif cmd.operation in self._uncertain:
                result = self._result(cmd, 'FAILED_SAFE', 'RECONCILIATION_REQUIRED')
            else:
                self._effect_started = False
                try:
                    state, code, obs = await self._execute(cmd)
                    result = self._result(cmd, state, code, obs)
                except asyncio.CancelledError:
                    if self._effect_started:
                        self._uncertain.add(cmd.operation)
                    raise
                except SafeStop as e:
                    if self._effect_started:
                        self._uncertain.add(cmd.operation)
                        result = self._result(cmd, 'OUTCOME_UNKNOWN', 'EFFECT_UNVERIFIED_RECONCILE')
                    else:
                        result = self._result(cmd, 'FAILED_SAFE', e.code)
                except Exception:
                    # Once a click may have happened, never claim a safe failure.
                    if self._effect_started:
                        self._uncertain.add(cmd.operation)
                        result = self._result(cmd, 'OUTCOME_UNKNOWN', 'BROWSER_FAILURE_RECONCILE')
                    else:
                        result = self._result(cmd, 'FAILED_SAFE', 'BROWSER_OR_PORTAL_FAILURE')
            self._cache[cmd.action_id] = (payload, result)
            return result

    async def _go(self, path: str, heading: str):
        response = await self._page.goto(self.base + path, wait_until='domcontentloaded')
        if not response or response.status == 401:
            self._authenticated = False
            raise SafeStop('NEEDS_REAUTH')
        if response.status != 200:
            raise SafeStop('PORTAL_RESPONSE_UNRECOGNISED')
        await self._one(self._page.get_by_role('heading', name=heading, exact=True))

    async def _one(self, locator):
        try:
            await locator.first.wait_for(state='visible', timeout=2000)
        except PlaywrightTimeoutError:
            raise SafeStop('PORTAL_LAYOUT_UNRECOGNISED')
        if await locator.count() != 1:
            raise SafeStop('PORTAL_LAYOUT_UNRECOGNISED')
        return locator

    async def _mock_marker(self):
        await self._one(self._page.get_by_text('TEST PORTAL ONLY — NOT UNI-ASSIST. Synthetic data only.', exact=True))

    async def _execute(self, c: Command):
        op = c.operation
        p = self._page
        if op == Op.CLOSE_SESSION:
            try:
                await p.request.post(self.base + '/logout', timeout=1000)
            except Exception:
                pass  # close the local context even when the mock portal is unavailable
            await self._context.close()
            self._closed = True
            return 'SUCCEEDED', 'SESSION_DESTROYED', Observation(page_key='mock.session.closed')
        if op in (Op.LOGIN, Op.RECOVER_SESSION):
            response = await p.goto(self.base + '/', wait_until='domcontentloaded')
            if not response or response.status != 200:
                raise SafeStop('MOCK_PORTAL_UNAVAILABLE')
            await self._mock_marker()
            await self._one(p.get_by_role('heading', name='Mock sign in', exact=True))
            await (await self._one(p.get_by_role('button', name='Start synthetic session', exact=True))).click()
            await self._mock_marker()
            await self._one(p.get_by_role('heading', name='Mock applicant dashboard', exact=True))
            self._authenticated = True
            return 'SUCCEEDED', 'MOCK_SESSION_READY', Observation(page_key='mock.account.dashboard')
        if not self._authenticated:
            raise SafeStop('NEEDS_REAUTH')
        if op == Op.EXPIRE_SESSION:
            # Fixture-only control, absent from all other scenarios.
            response = await p.request.post(self.base + '/test/expire')
            if response.status != 200:
                raise SafeStop('SCENARIO_NOT_AVAILABLE')
            return 'SUCCEEDED', 'SYNTHETIC_SESSION_EXPIRED', Observation(page_key='mock.test.expiry')
        if op == Op.INSPECT_ACCOUNT:
            await self._go('/', 'Mock applicant dashboard'); await self._mock_marker()
            text = await p.locator('body').inner_text()
            match = re.search(r'Selected course: (MOCK-CS-\d\d|None)', text)
            if not match:
                raise SafeStop('PORTAL_LAYOUT_UNRECOGNISED')
            self._uncertain.discard(Op.SELECT_COURSE)
            return 'SUCCEEDED', 'ACCOUNT_OBSERVED', Observation(page_key='mock.account.dashboard', signals=(match.group(1),))
        if op in (Op.FIND_COURSES, Op.SELECT_COURSE):
            if op == Op.SELECT_COURSE:
                await self._go('/', 'Mock applicant dashboard'); await self._mock_marker()
                text = await p.locator('body').inner_text()
                existing = re.search(r'Selected course: (MOCK-CS-\d\d|None)', text)
                if not existing:
                    raise SafeStop('PORTAL_LAYOUT_UNRECOGNISED')
                if existing.group(1) == c.course_ref:
                    return 'SUCCEEDED', 'ALREADY_SELECTED', Observation(page_key='mock.account.dashboard', signals=(c.course_ref,))
                if existing.group(1) != 'None':
                    raise SafeStop('COURSE_CONFLICT')
            await self._go('/courses', 'Mock course search')
            buttons = p.get_by_role('button', name=re.compile(r'^Select MOCK-CS-\d\d$'))
            labels = await buttons.all_text_contents()
            if len(labels) != len(set(labels)):
                raise SafeStop('AMBIGUOUS_CONTROL')
            if op == Op.FIND_COURSES:
                return 'SUCCEEDED', 'COURSES_OBSERVED', Observation(page_key='mock.course.search', signals=tuple(x.removeprefix('Select ') for x in labels))
            button = await self._one(p.get_by_role('button', name=f'Select {c.course_ref}', exact=True))
            self._effect_started = True
            await button.click()
            await self._go('/', 'Mock applicant dashboard'); await self._mock_marker()
            observed = p.get_by_text(f'Selected course: {c.course_ref}', exact=True)
            await self._one(observed)
            return self._effect(c, 'COURSE_SELECTED', Observation(page_key='mock.account.dashboard', signals=(c.course_ref,)))
        if op in (Op.FILL_FORM, Op.INSPECT_FORM):
            await self._go('/form', 'Mock application form')
            fields = await p.locator('form input, form select, form textarea').evaluate_all(
                "elements => elements.map(e => [e.tagName, e.getAttribute('name'), e.getAttribute('type')])")
            if fields != [['INPUT', 'full_name', None]]:
                raise SafeStop('UNKNOWN_FORM_FIELD')
            name = await self._one(p.get_by_label('Full name', exact=True))
            if op == Op.FILL_FORM:
                current = await name.input_value()
                if current == 'Test Student':
                    return 'SUCCEEDED', 'FORM_ALREADY_PRESENT', Observation(page_key='mock.application.form', signals=('synthetic-name-present',))
                if current:
                    raise SafeStop('FORM_CONFLICT')
                await name.fill('Test Student')
                button = await self._one(p.get_by_role('button', name='Save draft', exact=True))
                self._effect_started = True
                await button.click()
                await self._go('/form', 'Mock application form')
                name = await self._one(p.get_by_label('Full name', exact=True))
                if await name.input_value() != 'Test Student':
                    raise SafeStop('FORM_READBACK_MISMATCH')
                return self._effect(c, 'FORM_VERIFIED', Observation(page_key='mock.application.form', signals=('synthetic-name-present',)))
            value = await name.input_value()
            if value not in ('', 'Test Student'):
                raise SafeStop('UNKNOWN_FORM_VALUE')
            self._uncertain.discard(Op.FILL_FORM)
            return 'SUCCEEDED', 'FORM_OBSERVED', Observation(page_key='mock.application.form', signals=('synthetic-name-present' if value else 'name-empty',))
        if op in (Op.UPLOAD_DOCUMENT, Op.INSPECT_DOCUMENTS):
            await self._go('/documents', 'Mock shared documents')
            item = p.get_by_role('listitem').filter(has_text='certificate.pdf — certificate')
            count = await item.count()
            if count > 1:
                raise SafeStop('AMBIGUOUS_DOCUMENT')
            if op == Op.INSPECT_DOCUMENTS:
                self._uncertain.discard(Op.UPLOAD_DOCUMENT)
                return 'SUCCEEDED', 'DOCUMENTS_OBSERVED', Observation(page_key='mock.documents.inventory', signals=('certificate-present' if count else 'certificate-absent',))
            if count == 1:
                return 'SUCCEEDED', 'ALREADY_PRESENT', Observation(page_key='mock.documents.inventory', signals=('certificate-present',))
            await (await self._one(p.get_by_label('Category', exact=True))).fill('certificate')
            await (await self._one(p.get_by_label('PDF document', exact=True))).set_input_files({'name': 'certificate.pdf', 'mimeType': 'application/pdf', 'buffer': b'%PDF-1.4\n% synthetic fixture only\n'})
            button = await self._one(p.get_by_role('button', name='Upload', exact=True))
            self._effect_started = True
            async with p.expect_response(lambda r: r.request.method == 'POST' and r.url == self.base + '/documents') as pending:
                await button.click()
            response = await pending.value
            if response.status != 303:
                self._uncertain.add(op)
                return 'OUTCOME_UNKNOWN', 'UPLOAD_OUTCOME_UNKNOWN', None
            await self._go('/documents', 'Mock shared documents')
            await self._one(p.get_by_role('listitem').filter(has_text='certificate.pdf — certificate'))
            return self._effect(c, 'UPLOAD_VERIFIED', Observation(page_key='mock.documents.inventory', signals=('certificate-present',)))
        if op == Op.CHECKOUT:
            await self._go('/checkout', 'Mock checkout — no real payment')
            await self._one(p.get_by_text('Test fee: EUR 75.00', exact=True))
            await self._one(p.get_by_text('Test payment and submission occur together.', exact=True))
            text = await p.locator('body').inner_text()
            course = re.search(r'Example University — Computer Science — (BSc|MSc) — (Winter 2027/28)', text)
            if not course:
                raise SafeStop('CHECKOUT_COURSE_UNRECOGNISED')
            return 'AWAITING_STUDENT', 'MOCK_CHECKOUT_READY', Observation(page_key='mock.checkout', signals=('EUR 75.00', 'simulated-combined-finalisation', course.group(1), course.group(2)))
        if op == Op.STUDENT_FINALISE:
            await self._go('/checkout', 'Mock checkout — no real payment')
            button = await self._one(p.get_by_role('button', name='Simulate student finalisation', exact=True))
            self._effect_started = True
            async with p.expect_response(lambda r: r.request.method == 'POST' and r.url == self.base + '/checkout/submit') as pending:
                await button.click()
            response = await pending.value
            # Even a successful response is not proof: independent status inspection required.
            self._uncertain.add(op)
            return 'OUTCOME_UNKNOWN', 'FINALISATION_REQUIRES_RECONCILIATION', None
        if op == Op.VERIFY_SUBMISSION:
            await self._go('/status', 'Mock submission confirmation')
            await self._one(p.get_by_text('SUBMITTED', exact=True))
            await self._one(p.get_by_text('Receipt: MOCK-RECEIPT-0001', exact=True))
            text = await p.locator('body').inner_text()
            match = re.search(r'(MOCK-CS-\d\d) — Computer Science — (Winter 2027/28)', text)
            if not match:
                raise SafeStop('RECEIPT_COURSE_UNRECOGNISED')
            self._uncertain.discard(Op.STUDENT_FINALISE)
            # Separate flag: even after success, do not ever finalise twice in this session.
            self._uncertain.add(Op.STUDENT_FINALISE)
            return 'SUCCEEDED', 'MOCK_RECEIPT_OBSERVED', Observation(page_key='mock.submission.confirmation', signals=('MOCK-RECEIPT-0001', match.group(1), match.group(2)))
        raise SafeStop('UNSUPPORTED_OPERATION')

    def _effect(self, c: Command, code: str, obs: Observation):
        if c.interrupt_after_effect:
            self._uncertain.add(c.operation)
            return 'OUTCOME_UNKNOWN', 'SYNTHETIC_INTERRUPTION_RECONCILE', None
        return 'SUCCEEDED', code, obs


class TestProvenanceVerifier:
    """Independent test receiver: scoped signatures and in-memory replay protection.

    Not a production security boundary: shared in-process key, no persistent
    replay store, no lease, no hardware identity, and no authenticated transport.
    """
    __test__ = False

    def __init__(self, worker_id: str, session_id: str, key: bytes):
        self.worker_id, self.session_id, self._key = worker_id, session_id, key
        self._accepted: set[str] = set()
        self._last_sequence = 0

    def accept(self, result: Result, expected: Command) -> bool:
        if (result.worker_id != self.worker_id or result.session_id != self.session_id
                or result.action_id != expected.action_id or result.operation != expected.operation
                or result.action_id in self._accepted or result.sequence <= self._last_sequence
                or result.command_digest != hashlib.sha256(_canonical(expected.model_dump(mode='json'))).hexdigest()):
            return False
        body = result.model_dump(mode='json', exclude={'digest', 'signature'})
        digest = hashlib.sha256(_canonical(body)).hexdigest()
        signature = hmac.new(self._key, digest.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(digest, result.digest) or not hmac.compare_digest(signature, result.signature):
            return False
        if result.observation is not None and result.observation.origin != 'MOCK':
            return False
        self._accepted.add(result.action_id)
        self._last_sequence = result.sequence
        return True
