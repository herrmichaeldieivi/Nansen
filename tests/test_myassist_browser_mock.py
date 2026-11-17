"""Real Chromium against loopback-only synthetic pages; no external portal access."""
import asyncio
import socket
import threading
import time
from contextlib import contextmanager

import pytest
import uvicorn
pytest.importorskip('playwright.async_api', reason='install requirements-browser.txt for browser tests')
from pydantic import ValidationError
from nansen.integrations.myassist_mock.app import create_app
from nansen.integrations.myassist_mock.execution import Command, MockWorker, Op, Result


@contextmanager
def portal(scenario='normal'):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(('127.0.0.1', 0)); sock.listen(128)
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(scenario), log_level='error'))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.01)
    if not server.started:
        server.should_exit = True; thread.join(timeout=5); sock.close()
        raise RuntimeError('synthetic test server did not start')
    try:
        yield f'http://127.0.0.1:{port}'
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
        assert not thread.is_alive()


def run(coro):
    return asyncio.run(coro)


def cmd(name, operation, **kwargs):
    return Command(action_id=name, operation=operation, **kwargs)


async def prepare(w):
    for item in [cmd('login', Op.LOGIN), cmd('select', Op.SELECT_COURSE, course_ref='MOCK-CS-01'),
                 cmd('form', Op.FILL_FORM), cmd('upload', Op.UPLOAD_DOCUMENT)]:
        r = await w.run(item)
        assert r.state == 'SUCCEEDED', r


def test_real_browser_journey_reconciles_receipt_and_prevents_duplicate():
    async def flow(url):
        async with MockWorker(url) as w:
            await prepare(w)
            checkout = await w.run(cmd('checkout', Op.CHECKOUT))
            assert checkout.state == 'AWAITING_STUDENT'
            assert 'EUR 75.00' in checkout.observation.signals
            final = cmd('final', Op.STUDENT_FINALISE)
            r = await w.run(final)
            assert r.state == 'OUTCOME_UNKNOWN'
            assert await w.run(final) == r  # idempotent repeat is not another click
            assert (await w.run(cmd('again', Op.STUDENT_FINALISE))).code == 'RECONCILIATION_REQUIRED'
            receipt = await w.run(cmd('verify', Op.VERIFY_SUBMISSION))
            assert receipt.code == 'MOCK_RECEIPT_OBSERVED'
            assert receipt.observation.signals == ('MOCK-RECEIPT-0001', 'MOCK-CS-01', 'Winter 2027/28')
            assert (await w.run(cmd('again2', Op.STUDENT_FINALISE))).code == 'RECONCILIATION_REQUIRED'
            assert (await w.run(cmd('close', Op.CLOSE_SESSION))).code == 'SESSION_DESTROYED'
            assert (await w.run(cmd('closed', Op.INSPECT_ACCOUNT))).code == 'SESSION_CLOSED'
    with portal() as url: run(flow(url))


def test_lost_confirmation_is_unknown_then_independently_observed():
    async def flow(url):
        async with MockWorker(url) as w:
            await prepare(w)
            r = await w.run(cmd('final', Op.STUDENT_FINALISE))
            assert r.state == 'OUTCOME_UNKNOWN'
            assert (await w.run(cmd('final2', Op.STUDENT_FINALISE))).code == 'RECONCILIATION_REQUIRED'
            confirmed = await w.run(cmd('verify', Op.VERIFY_SUBMISSION))
            assert confirmed.state == 'SUCCEEDED'
            assert confirmed.observation.origin == 'MOCK'
    with portal('lost_confirmation') as url: run(flow(url))


def test_session_expiry_and_explicit_relogin_preserve_mock_inventory():
    async def flow(url):
        async with MockWorker(url) as w:
            await prepare(w)
            assert (await w.run(cmd('expire', Op.EXPIRE_SESSION))).state == 'SUCCEEDED'
            assert (await w.run(cmd('inspect-expired', Op.INSPECT_DOCUMENTS))).code == 'NEEDS_REAUTH'
            assert (await w.run(cmd('reauth', Op.RECOVER_SESSION))).state == 'SUCCEEDED'
            result = await w.run(cmd('inspect-again', Op.INSPECT_DOCUMENTS))
            assert result.observation.signals == ('certificate-present',)
    with portal('recoverable_expiry') as url: run(flow(url))


def test_upload_interrupted_and_reconciled_before_retry():
    async def flow(url):
        async with MockWorker(url) as w:
            assert (await w.run(cmd('login', Op.LOGIN))).state == 'SUCCEEDED'
            r = await w.run(cmd('upload1', Op.UPLOAD_DOCUMENT, interrupt_after_effect=True))
            assert r.state == 'OUTCOME_UNKNOWN'
            assert (await w.run(cmd('upload2', Op.UPLOAD_DOCUMENT))).code == 'RECONCILIATION_REQUIRED'
            assert (await w.run(cmd('inventory', Op.INSPECT_DOCUMENTS))).observation.signals == ('certificate-present',)
            assert (await w.run(cmd('upload3', Op.UPLOAD_DOCUMENT))).code == 'ALREADY_PRESENT'
    with portal() as url: run(flow(url))


def test_known_upload_failure_never_claims_success():
    async def flow(url):
        async with MockWorker(url) as w:
            await w.run(cmd('login', Op.LOGIN))
            r = await w.run(cmd('upload', Op.UPLOAD_DOCUMENT))
            assert r.state == 'OUTCOME_UNKNOWN'
            inventory = await w.run(cmd('inspect', Op.INSPECT_DOCUMENTS))
            assert inventory.observation.signals == ('certificate-absent',)
    with portal('upload_failure') as url: run(flow(url))


@pytest.mark.parametrize('scenario,op,expected', [
    ('layout_drift', Op.FIND_COURSES, 'PORTAL_LAYOUT_UNRECOGNISED'),
    ('ambiguous_control', Op.FIND_COURSES, 'AMBIGUOUS_CONTROL'),
    ('unknown_question', Op.FILL_FORM, 'UNKNOWN_FORM_FIELD'),
    ('session_expired', Op.LOGIN, 'PORTAL_LAYOUT_UNRECOGNISED'),
])
def test_unknown_pages_controls_fields_and_expiry_fail_closed(scenario, op, expected):
    async def flow(url):
        async with MockWorker(url) as w:
            if op != Op.LOGIN:
                assert (await w.run(cmd('login', Op.LOGIN))).state == 'SUCCEEDED'
            r = await w.run(cmd('test', op))
            assert r.state == 'FAILED_SAFE' and r.code == expected
    with portal(scenario) as url: run(flow(url))


def test_ambiguity_does_not_choose_and_session_accounts_are_isolated():
    async def flow(url):
        async with MockWorker(url) as a, MockWorker(url) as b:
            await a.run(cmd('login-a', Op.LOGIN)); await b.run(cmd('login-b', Op.LOGIN))
            candidates = await a.run(cmd('find', Op.FIND_COURSES))
            assert candidates.observation.signals == ('MOCK-CS-01', 'MOCK-CS-02')
            assert (await a.run(cmd('account', Op.INSPECT_ACCOUNT))).observation.signals == ('None',)
            assert (await a.run(cmd('upload', Op.UPLOAD_DOCUMENT))).code == 'UPLOAD_VERIFIED'
            assert (await b.run(cmd('docs-b', Op.INSPECT_DOCUMENTS))).observation.signals == ('certificate-absent',)
    with portal('ambiguous_courses') as url: run(flow(url))


def test_provenance_signature_binding_tamper_replay_and_validation():
    async def flow(url):
        async with MockWorker(url) as w:
            request = cmd('login', Op.LOGIN)
            r = await w.run(request)
            verifier = w.new_test_verifier()
            altered = r.model_copy(update={'code': 'FAKE'})
            assert not verifier.accept(altered, request)
            assert not verifier.accept(r, cmd('wrong', Op.LOGIN))
            assert verifier.accept(r, request)
            assert not verifier.accept(r, request)
            assert await w.run(request) == r
            with pytest.raises(ValueError):
                await w.run(cmd('login', Op.INSPECT_ACCOUNT))
            with pytest.raises(ValidationError):
                await w.run({'action_id': 'bad', 'operation': 'UPLOAD_DOCUMENT', 'filename': '/etc/passwd'})
    with portal() as url: run(flow(url))


@pytest.mark.parametrize('url', ['https://my.uni-assist.de', 'http://localhost:8010', 'http://127.0.0.1:8010/path', 'http://127.0.0.1:8010@evil.test'])
def test_worker_rejects_non_mock_origin(url):
    with pytest.raises(ValueError): MockWorker(url)


def test_interrupted_selection_and_form_require_reinspection_before_retry():
    async def flow(url):
        async with MockWorker(url) as w:
            await w.run(cmd('login', Op.LOGIN))
            select = await w.run(cmd('select', Op.SELECT_COURSE, course_ref='MOCK-CS-01', interrupt_after_effect=True))
            assert select.state == 'OUTCOME_UNKNOWN'
            assert (await w.run(cmd('select-again', Op.SELECT_COURSE, course_ref='MOCK-CS-01'))).code == 'RECONCILIATION_REQUIRED'
            assert (await w.run(cmd('account', Op.INSPECT_ACCOUNT))).observation.signals == ('MOCK-CS-01',)
            assert (await w.run(cmd('select-reconciled', Op.SELECT_COURSE, course_ref='MOCK-CS-01'))).code == 'ALREADY_SELECTED'
            form = await w.run(cmd('form', Op.FILL_FORM, interrupt_after_effect=True))
            assert form.state == 'OUTCOME_UNKNOWN'
            assert (await w.run(cmd('form-again', Op.FILL_FORM))).code == 'RECONCILIATION_REQUIRED'
            assert (await w.run(cmd('read-form', Op.INSPECT_FORM))).observation.signals == ('synthetic-name-present',)
            assert (await w.run(cmd('form-reconciled', Op.FILL_FORM))).code == 'FORM_ALREADY_PRESENT'
    with portal() as url: run(flow(url))


def test_provenance_binds_all_command_parameters_and_concurrent_replay():
    async def flow(url):
        async with MockWorker(url) as w:
            await w.run(cmd('login', Op.LOGIN))
            request = cmd('select', Op.SELECT_COURSE, course_ref='MOCK-CS-01')
            one, two = await asyncio.gather(w.run(request), w.run(request))
            assert one == two and one.state == 'SUCCEEDED'
            v = w.new_test_verifier()
            assert not v.accept(one, cmd('select', Op.SELECT_COURSE, course_ref='MOCK-CS-02'))
            assert v.accept(one, request)
    with portal('ambiguous_courses') as url: run(flow(url))


def test_cancellation_after_effect_begins_blocks_retry_until_observation():
    async def flow(url):
        async with MockWorker(url) as w:
            await w.run(cmd('login', Op.LOGIN))
            original = w._execute
            entered = asyncio.Event()
            async def interrupted(command):
                if command.operation == Op.UPLOAD_DOCUMENT:
                    w._effect_started = True
                    entered.set()
                    await asyncio.Event().wait()
                return await original(command)
            w._execute = interrupted
            task = asyncio.create_task(w.run(cmd('upload-cancel', Op.UPLOAD_DOCUMENT)))
            await entered.wait(); task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            w._execute = original
            assert (await w.run(cmd('upload-blocked', Op.UPLOAD_DOCUMENT))).code == 'RECONCILIATION_REQUIRED'
            assert (await w.run(cmd('inspect', Op.INSPECT_DOCUMENTS))).observation.signals == ('certificate-absent',)
            assert (await w.run(cmd('upload-new', Op.UPLOAD_DOCUMENT))).code == 'UPLOAD_VERIFIED'
    with portal() as url: run(flow(url))


def test_status_without_receipt_is_not_submission():
    async def flow(url):
        async with MockWorker(url) as w:
            await w.run(cmd('login', Op.LOGIN))
            r = await w.run(cmd('verify', Op.VERIFY_SUBMISSION))
            assert r.state == 'FAILED_SAFE' and r.observation is None
    with portal() as url: run(flow(url))
