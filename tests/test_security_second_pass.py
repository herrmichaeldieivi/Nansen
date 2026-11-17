"""Reproductions for identity lockout, client clocks and invented preflight facts."""
from datetime import date
from fastapi.testclient import TestClient
import pytest
import nansen.api.app as api
from nansen.core.case_store import CaseStore, SpineRejected
from nansen.services.documents import DocumentService

client=TestClient(api.app)

def make_case(student=None):
    r=client.post('/cases',json={'student':student or {'full_name':'Owner'}})
    assert r.status_code==200
    obj=r.json();return obj['case_id'],{'Authorization':f"Bearer {obj['owner_key']}"}


def test_delegate_cannot_change_owner_identity_and_owner_stays_usable():
    cid,owner=make_case()
    grant=client.post(f'/case/{cid}/delegates',headers=owner,json={'delegate_id':'helper'}).json()
    delegate={'Authorization':f"Bearer {grant['delegate_key']}"}
    original=client.get(f'/case/{cid}',headers=owner).json()
    version=original['version']
    for patch in ({'student.student_id':'HIJACKED'},
                  {'student':{**original['student'],'student_id':'HIJACKED'}}):
        r=client.post(f'/case/{cid}/mutate',headers=delegate,json={'patch':patch,'expected_version':version})
        # WS1: R-WRITE-POLICY stops the SYSTEM path before R-LEDGER sees it.
        assert r.status_code==409 and r.json()['details']['rule'] in {'R-LEDGER','R-WRITE-POLICY'}
    unchanged=client.get(f'/case/{cid}',headers=owner).json()
    assert unchanged['student']['student_id']==original['student']['student_id'] and unchanged['version']==version
    assert client.post(f'/case/{cid}/mutate',headers=owner,json={'patch':{'student.full_name':'Still owner'},'expected_version':version}).status_code==200
    assert client.post(f'/case/{cid}/delegates',headers=owner,json={'delegate_id':'another'}).status_code==200


def test_empty_student_identity_cannot_brick_case():
    created=client.post('/cases',json={'student':{'student_id':'','full_name':'Owner'}})
    # The server may reject this system-managed field, or replace it safely.
    if created.status_code==422:return
    assert created.status_code==200
    case=created.json();headers={'Authorization':f"Bearer {case['owner_key']}"}
    details=client.get(f"/case/{case['case_id']}",headers=headers).json()
    assert details['student']['student_id']
    assert client.post(f"/case/{case['case_id']}/mutate",headers=headers,json={'patch':{'student.full_name':'Updated'},'expected_version':1}).status_code==200


def test_preflight_does_not_invent_identity_or_language_facts():
    store=CaseStore();case=store.create({'full_name':'Student'})
    result=DocumentService(store).preflight(case.case_id,today='2026-01-01')
    failed={item['check'] for item in result['preflight']['failures']}
    assert {'dob_present','contact','language_ready'} <= failed
    assert result['ok'] is False and store.get(case.case_id).documents.preflight['passed'] is False


def test_api_clock_override_is_not_passed_to_autopilot(monkeypatch):
    cid,headers=make_case();seen=[]
    class Stub:
        def drive(self,*args,**kwargs):seen.append(kwargs.get('today'));return {'ok':True}
        def preview(self,*args,**kwargs):seen.append(kwargs.get('today'));return {'ok':True}
    monkeypatch.setattr(api,'_autopilot',lambda *args,**kwargs:Stub())
    for path in ('autopilot','autopilot/preview'):
        response=client.post(f'/case/{cid}/{path}',headers=headers,json={'today':'2000-01-01'})
        assert response.status_code==200
    assert seen==[date.today().isoformat()]*2


def test_ui_and_outreach_query_clock_override_is_ignored(monkeypatch):
    cid,headers=make_case();seen=[]
    class Outreach:
        def board(self,case_id,today=None):seen.append(today);return {'board':[]}
    monkeypatch.setattr(api,'_outreach',lambda:Outreach())
    response=client.get(f'/case/{cid}/ui?today=2000-01-01',headers=headers)
    assert response.status_code==200 and response.json()['today']==date.today().isoformat()
    response=client.get(f'/case/{cid}/outreach?today=2000-01-01',headers=headers)
    assert response.status_code==200 and seen==[date.today().isoformat()]


def test_standalone_preflight_cannot_backdate_deadline():
    from datetime import timedelta
    deadline=(date.today()-timedelta(days=1)).isoformat()
    response=client.post('/preflight',json={'today':'1900-01-01','final_deadline':deadline})
    assert response.status_code==200
    failures={f['check']:f['detail'] for f in response.json()['failures']}
    assert 'already passed' in failures['deadline_valid']


def test_explain_and_outreach_draft_use_server_clock(monkeypatch):
    from nansen.services.application import ApplicationService
    from nansen.services.platform import PlatformService
    cid,headers=make_case();seen=[]
    def tracking(self,case_id,question='',today=None,record=True):
        seen.append(('explain',today));return {}
    def whatif(self,case_id,event,payload,today=None,record=True):
        seen.append(('what-if',today));return {}
    class Outreach:
        def draft(self,case_id,contact_id,question,thread_id=None,attachments=None,today=None,programme=None):
            seen.append(('draft',today));return {}
    monkeypatch.setattr(ApplicationService,'tracking',tracking)
    monkeypatch.setattr(PlatformService,'explain_transition',whatif)
    monkeypatch.setattr(api,'_outreach',lambda:Outreach())
    for route,body in [('explain',{}),('what-if',{'event':'case.noted'}),('outreach/draft',{'contact_id':'c','question':'q'})]:
        assert client.post(f'/case/{cid}/{route}',headers=headers,json={**body,'today':'1900-01-01'}).status_code==200
    assert seen==[(name,date.today().isoformat()) for name in ('explain','what-if','draft')]


def test_owner_and_service_cannot_replace_student_identity():
    store=CaseStore();case=store.create({'full_name':'Owner'})
    for actor in (f'student:{case.student.student_id}','svc:test'):
        with pytest.raises(SpineRejected) as error:
            store.apply({'case_id':case.case_id,'actor':actor,'expected_version':1,'patch':{'student.student_id':'hijacked'}})
        # WS1: a student is stopped by R-WRITE-POLICY (SYSTEM path); a service
        # still reaches R-LEDGER. Either way the identity cannot change.
        assert error.value.details['rule'] in {'R-LEDGER','R-WRITE-POLICY'}
    assert store.get(case.case_id).student.student_id==case.student.student_id


def test_client_cannot_forge_preflight_pass_via_patch():
    cid,headers=make_case()
    response=client.post(f'/case/{cid}/mutate',headers=headers,json={
        'expected_version':1,'patch':{'documents.preflight':{'passed':True,'today':'1900-01-01'}}})
    assert response.status_code==409
    assert client.get(f'/case/{cid}',headers=headers).json()['documents']['preflight'].get('passed') is not True
