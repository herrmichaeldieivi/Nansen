"""The mock is a synthetic environment, not an official portal or live integration."""
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from nansen.integrations.contracts import Course, Observation, ObservationOrigin
from nansen.integrations.myassist_mock.app import create_app


def client(scenario="normal"):
    return TestClient(create_app(scenario), follow_redirects=False)


def login(c):
    assert c.post('/login').status_code == 303


def ready(c):
    assert c.post('/courses/select', data={'remote_ref': 'MOCK-CS-01'}).status_code == 303
    assert c.post('/form', data={'full_name': 'Test Student'}).status_code == 303
    assert c.post('/documents', data={'category': 'certificate'},
                  files={'file': ('certificate.pdf', b'%PDF-1.4 mock', 'application/pdf')}).status_code == 303


def test_normal_journey_and_confirmation_are_explicitly_mock():
    c = client()
    assert 'TEST PORTAL ONLY' in c.get('/').text
    assert c.get('/courses').status_code == 401
    login(c)
    assert 'MOCK-CS-01' in c.get('/courses').text
    ready(c)
    assert 'certificate.pdf' in c.get('/documents').text
    assert 'no real payment' in c.get('/checkout').text
    assert c.post('/checkout/submit').status_code == 303
    status = c.get('/status').text
    assert 'Mock submission confirmation' in status
    assert 'MOCK-RECEIPT-0001' in status and 'Simulated submissions: 1' in status
    assert c.post('/checkout/submit').status_code == 409


def test_lost_confirmation_does_not_permit_duplicate_submission():
    c = client('lost_confirmation'); login(c); ready(c)
    assert c.post('/checkout/submit').status_code == 503
    assert 'MOCK-RECEIPT-0001' in c.get('/status').text
    assert c.post('/checkout/submit').status_code == 409
    assert 'Simulated submissions: 1' in c.get('/status').text


def test_isolated_sessions_and_logout():
    app = create_app()
    a = TestClient(app, follow_redirects=False)
    b = TestClient(app, follow_redirects=False)
    login(a); login(b); ready(a)
    assert 'certificate.pdf' in a.get('/documents').text
    assert 'certificate.pdf' not in b.get('/documents').text
    assert b.get('/checkout').status_code == 409
    assert a.post('/logout').status_code == 303
    assert a.get('/status').status_code == 401
    assert b.get('/status').status_code == 200


def test_ambiguity_and_unknown_question_are_visible():
    c = client('ambiguous_courses'); login(c)
    html = c.get('/courses').text
    assert 'MOCK-CS-01' in html and 'MOCK-CS-02' in html
    assert c.post('/courses/select', data={'remote_ref': 'INVALID'}).status_code == 404
    d = client('unknown_question'); login(d)
    assert 'New unknown question' in d.get('/form').text


def test_expiry_and_failed_upload_do_not_produce_false_presence():
    c = client('session_expired'); login(c)
    assert c.get('/documents').status_code == 401
    d = client('upload_failure'); login(d)
    assert d.post('/documents', data={'category': 'certificate'},
                  files={'file': ('certificate.pdf', b'test', 'application/pdf')}).status_code == 503
    assert 'certificate.pdf' not in d.get('/documents').text


def test_preexisting_document_and_duplicate_upload():
    c = client('existing_document'); login(c)
    assert 'certificate.pdf' in c.get('/documents').text
    assert c.post('/documents', data={'category': 'certificate'},
                  files={'file': ('certificate.pdf', b'test', 'application/pdf')}).status_code == 409


def test_html_escapes_user_supplied_text():
    c = client(); login(c)
    c.post('/form', data={'full_name': '"><script>alert(1)</script>'})
    assert '<script>alert(1)</script>' not in c.get('/form').text
    c.post('/documents', data={'category': '<script>bad</script>'},
           files={'file': ('test.pdf', b'test', 'application/pdf')})
    assert '<script>bad</script>' not in c.get('/documents').text


def test_contract_requires_explicit_origin_and_rejects_extra_fields():
    with pytest.raises(ValidationError):
        Observation(page_key='submission.confirmation', state='SUBMITTED')
    obs = Observation(origin=ObservationOrigin.MOCK, page_key='mock.status', state='SUBMITTED', application_ref='MOCK-1')
    assert obs.origin is ObservationOrigin.MOCK
    with pytest.raises(ValidationError):
        Course(remote_ref='x', university='x', programme='x', degree='x', semester='x', surprise=True)


def test_unknown_scenario_is_rejected():
    with pytest.raises(ValueError):
        create_app('bogus')
