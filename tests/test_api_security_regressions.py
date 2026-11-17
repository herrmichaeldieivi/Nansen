"""Regression tests for case takeover, forged lifecycle inputs and lost writes."""
import concurrent.futures
import threading
import time

import pytest
from fastapi.testclient import TestClient

from nansen.api.app import app
from nansen.core.case_store import CaseStore, SpineRejected


def test_case_id_is_server_generated_and_cannot_overwrite_victim():
    client=TestClient(app)
    victim=client.post('/cases',json={'student':{'full_name':'Victim'}}).json()
    cid,key=victim['case_id'],victim['owner_key']
    headers={'Authorization':f'Bearer {key}'}
    changed=client.post(f'/case/{cid}/mutate',headers=headers,json={
        'patch':{'student.full_name':'Still Victim'},'expected_version':1})
    assert changed.status_code==200
    attack=client.post('/cases',json={'case_id':cid,'student':{'full_name':'Attacker'}})
    assert attack.status_code==422
    result=client.get(f'/case/{cid}',headers=headers).json()
    assert result['version']==2 and result['student']['full_name']=='Still Victim'


def test_store_duplicate_id_creation_is_atomic():
    store=CaseStore();barrier=threading.Barrier(8)
    def create(i):
        barrier.wait(timeout=10)
        try:return store.create({'full_name':str(i)},case_id='same-id').student.full_name
        except SpineRejected as e:return e.kind
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(create,range(8)))
    assert results.count('DUPLICATE_CASE')==7
    assert store.get('same-id').student.full_name==next(x for x in results if x!='DUPLICATE_CASE')


def test_api_rejects_transient_event_and_other_mutation_control_fields():
    client=TestClient(app)
    created=client.post('/cases',json={}).json();cid=created['case_id']
    headers={'Authorization':f"Bearer {created['owner_key']}"}
    for extra in ({'event':'profile.created'}, {'transient':{'full_name':'Fake','nationality':'SY','residence_country':'SY'}},
                  {'actor':'admin'}, {'kind':'EXECUTE'}, {'basis':{}}, {'idempotency_key':'attacker'}):
        r=client.post(f'/case/{cid}/mutate',headers=headers,json={'patch':{},'expected_version':1,**extra})
        assert r.status_code==422, (extra,r.text)
    case=client.get(f'/case/{cid}',headers=headers).json()
    assert case['version']==1 and case['status']=='PROSPECT'


def test_concurrent_writes_only_one_succeeds(monkeypatch):
    import nansen.core.case_store as module
    store=CaseStore();case=store.create({'full_name':'Owner'});barrier=threading.Barrier(8)
    real=module.check_all
    def slow_check(candidate):
        time.sleep(.03)  # Widens the old read/check/commit race.
        return real(candidate)
    monkeypatch.setattr(module,'check_all',slow_check)
    def write(i):
        barrier.wait(timeout=10)
        try:
            return store.apply({'case_id':case.case_id,'actor':f'student:{case.student.student_id}',
                                'expected_version':1,'patch':{'student.full_name':f'Writer {i}'}}).case.version
        except SpineRejected as e:return e.kind
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(write,range(8)))
    assert results.count(2)==1 and results.count('VERSION')==7
    updated=store.get(case.case_id)
    assert updated.version==2 and len(updated.events)==2


def test_concurrent_api_writes_report_version_conflicts(monkeypatch):
    import nansen.core.case_store as module
    client=TestClient(app)
    created=client.post('/cases',json={'student':{'full_name':'Before'}}).json()
    cid=created['case_id'];headers={'Authorization':f"Bearer {created['owner_key']}"}
    barrier=threading.Barrier(8);real=module.check_all
    def slow_check(candidate):
        time.sleep(.03)
        return real(candidate)
    monkeypatch.setattr(module,'check_all',slow_check)
    def write(i):
        barrier.wait(timeout=10)
        return client.post(f'/case/{cid}/mutate',headers=headers,json={
            'expected_version':1,'patch':{'student.full_name':f'Writer {i}'}})
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(write,range(8)))
    assert [r.status_code for r in results].count(200)==1
    assert [r.status_code for r in results].count(409)==7
    assert all(r.json()['rejected']=='VERSION' for r in results if r.status_code==409)
    case=client.get(f'/case/{cid}',headers=headers).json()
    assert case['version']==2 and len(case['events'])==2


def test_different_cases_do_not_share_the_write_lock(monkeypatch):
    import nansen.core.case_store as module
    store=CaseStore();first=store.create({'full_name':'One'});second=store.create({'full_name':'Two'})
    gate=threading.Barrier(2);real=module.check_all
    def synchronized(candidate):
        gate.wait(timeout=4)
        return real(candidate)
    monkeypatch.setattr(module,'check_all',synchronized)
    def write(case):
        return store.apply({'case_id':case.case_id,'actor':f'student:{case.student.student_id}',
                            'expected_version':1,'patch':{'student.full_name':'Changed'}}).case.version
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(write,(first,second)))==[2,2]
