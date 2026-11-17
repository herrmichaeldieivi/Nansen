"""PostgreSQL integration tests; never touch the Nansen case store or real portal."""
import multiprocessing
import os
import hashlib
import secrets
import uuid
import pytest
pytest.importorskip('psycopg')
pytest.importorskip('playwright.async_api')
import psycopg
from psycopg import sql
from nansen.integrations.coordinator.contracts import ExecutionRequest
from nansen.integrations.coordinator.store import Coordinator, Rejected
from nansen.integrations.coordinator.trust import MockAuthenticator
from nansen.integrations.coordinator.bridge import message
from nansen.integrations.myassist_mock.execution import Command, Op
from tests.test_restricted_lifecycle_312 import env

DSN=os.getenv('NANSEN_TEST_POSTGRES_DSN')
pytestmark=pytest.mark.skipif(not DSN, reason='set NANSEN_TEST_POSTGRES_DSN for PostgreSQL release-gate tests')
KEYS={'mock-worker-a':b'a'*32,'mock-worker-b':b'b'*32}

def coordinator(schema, ttl=60): return Coordinator(DSN, MockAuthenticator(KEYS), schema=schema, lease_seconds=ttl)

@pytest.fixture
def co():
    schema='test_exec_'+uuid.uuid4().hex
    c=coordinator(schema); c.migrate()
    yield c
    with psycopg.connect(DSN,autocommit=True) as db:
        db.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))

def req(id='action-1', op=Op.STUDENT_FINALISE, *, account='mock-account', resource='MOCK-CS-01', parent=None):
    kw={'course_ref':resource} if op==Op.SELECT_COURSE else {}
    facts = {}
    if op in (Op.UPLOAD_DOCUMENT, Op.STUDENT_FINALISE):
        facts.update(document_ref='mock-certificate', document_sha256=hashlib.sha256(b'%PDF-1.4\n% synthetic fixture only\n').hexdigest())
    if op == Op.STUDENT_FINALISE: facts.update(amount='75.00', currency='EUR')
    return ExecutionRequest(tenant_id='mock-tenant',account_id=account,resource_id=resource,command=Command(action_id=id,operation=op,**kw),parent_action_id=parent,**facts)

def claim(c,id,worker='mock-worker-a'):
    return c.claim(c.auth.sign_claim(worker,id,secrets.token_hex(16)))

def expire(c,a):
    with c._connection() as db:
        db.execute("UPDATE leases SET expires_at=clock_timestamp()-interval '1 second' WHERE lease_id=%s",(a['lease_id'],))
        db.execute("UPDATE account_locks SET expires_at=clock_timestamp()-interval '1 second' WHERE lease_id=%s",(a['lease_id'],))

def payload(a,state='SUCCEEDED',obs=None):
    import hashlib
    from nansen.integrations.coordinator.contracts import canonical
    return {'origin':'MOCK','state':state,'code':'MOCK', 'browser_action_id':a['action_id'],
            'browser_operation':a['operation'],'browser_command_digest':hashlib.sha256(canonical(a['command_json'])).hexdigest(), 'observation':obs}

def msg(c,a,kind,seq,p=None,worker=None): return message(c.auth,a,worker or a['worker_id'],kind,seq,p)

def prepare(c,r=None):
    r=r or req(); c.create(r); ref=c.issue_test_approval(r.command.action_id); a=claim(c,r.command.action_id)
    return r,ref,a

def test_persistence_restart_idempotency_and_approval(env):
    schema,roles,dsn,co,worker,approver=env
    r=req();assert co.create(r)=='APPROVAL_REQUIRED';ref=approver.approve(r.command.action_id)
    a=worker.claim(r.command.action_id)
    again=Coordinator(dsn['coord'],schema=schema,expected_role=roles['coord']);again.startup()
    assert again.get(r.command.action_id)['lease_id']==a['lease_id']
    assert again.create(r)=='LEASED' and again.get(r.command.action_id)['approval_ref']==ref
    assert [e['new_status'] for e in again.events(r.command.action_id)]==['CREATED','VALIDATED','APPROVAL_REQUIRED','APPROVED','LEASED']
    with pytest.raises(psycopg.errors.RaiseException,match='IDEMPOTENCY_CONFLICT'): again.create(req(resource='MOCK-CS-02'))



def test_expired_before_start_reassigns_and_fences_stale(co):
    r,ref,a=prepare(co); expire(co,a); assert co.recover()==[r.command.action_id]
    b=claim(co,r.command.action_id,'mock-worker-b'); assert b['fencing_token']>a['fencing_token']
    with pytest.raises(Rejected,match='STALE_LEASE_OR_FENCE'): co.start(msg(co,a,'START',1))
    assert co.start(msg(co,b,'START',1))['status']=='EXECUTING'


def test_expired_after_effect_is_durable_unknown_and_blocks_mutation(co):
    r,ref,a=prepare(co);co.start(msg(co,a,'START',1));expire(co,a)
    other=coordinator(co.schema);other.recover()
    assert other.get(r.command.action_id)['status']=='OUTCOME_UNKNOWN'
    other.create(req('duplicate'));other.issue_test_approval('duplicate')
    with pytest.raises(Rejected,match='UNRESOLVED_OR_DUPLICATE_EFFECT'): claim(other,'duplicate')


def test_unverified_result_missing_receipt_and_wrong_receipt_fail_closed(co):
    r,_,a=prepare(co); co.start(msg(co,a,'START',1))
    p=payload(a,'SUCCEEDED');p['origin']='PORTAL'
    with pytest.raises(Rejected,match='EVIDENCE_INVALID'): co.complete(msg(co,a,'RESULT',2,p))
    co.complete(msg(co,a,'RESULT',2,payload(a,'OUTCOME_UNKNOWN')))
    co.create(req('reconcile',Op.VERIFY_SUBMISSION,parent=r.command.action_id)); rr=claim(co,'reconcile','mock-worker-b');co.start(msg(co,rr,'START',1))
    wrong={'origin':'MOCK','page_key':'mock.submission.confirmation','signals':['MOCK-RECEIPT-0001','MOCK-CS-02','Winter 2027/28']}
    co.complete(msg(co,rr,'RESULT',2,payload(rr,'SUCCEEDED',wrong)))
    assert co.get(r.command.action_id)['status']=='HUMAN_REVIEW'
    co.create(req('duplicate'));co.issue_test_approval('duplicate')
    with pytest.raises(Rejected,match='UNRESOLVED_OR_DUPLICATE_EFFECT'): claim(co,'duplicate')


def test_valid_receipt_confirms_only_after_separate_read_and_prevents_repeat(co):
    r,_,a=prepare(co);co.start(msg(co,a,'START',1));co.complete(msg(co,a,'RESULT',2,payload(a)))
    assert co.get(r.command.action_id)['status']=='SUCCEEDED'
    co.create(req('verify',Op.VERIFY_SUBMISSION,parent=r.command.action_id)); b=claim(co,'verify','mock-worker-b');co.start(msg(co,b,'START',1))
    obs={'origin':'MOCK','page_key':'mock.submission.confirmation','signals':['MOCK-RECEIPT-0001','MOCK-CS-01','Winter 2027/28']}
    co.complete(msg(co,b,'RESULT',2,payload(b,'SUCCEEDED',obs)))
    assert co.get(r.command.action_id)['status']=='CONFIRMED'
    co.create(req('again'));co.issue_test_approval('again')
    with pytest.raises(Rejected,match='UNRESOLVED_OR_DUPLICATE_EFFECT'): claim(co,'again')
    with pytest.raises(Rejected): co.complete(msg(co,b,'RESULT',2,payload(b,'SUCCEEDED',obs)))


def test_missing_revoked_expired_and_policy_mismatch_approval(env):
    schema,roles,dsn,co,worker,approver=env
    co.create(req())
    with pytest.raises(psycopg.errors.RaiseException,match='NOT_CLAIMABLE'):worker.claim('action-1')
    ref=approver.approve('action-1')
    # Offline owner fixture simulates revocation, expiry and policy drift; no
    # runtime role receives direct UPDATE authority.
    with psycopg.connect(DSN) as db:
        db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        db.execute('UPDATE mock_approvals SET revoked=TRUE WHERE approval_ref=%s',(ref,))
    with pytest.raises(psycopg.errors.RaiseException,match='APPROVAL_INVALID'):worker.claim('action-1')
    co.create(req('expired',account='mock-other'));ref2=approver.approve('expired')
    with psycopg.connect(DSN) as db:
        db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        db.execute("UPDATE mock_approvals SET expires_at=clock_timestamp()-interval '1 second' WHERE approval_ref=%s",(ref2,))
    with pytest.raises(psycopg.errors.RaiseException,match='APPROVAL_INVALID'):worker.claim('expired')
    co.create(req('changed',account='mock-third'));approver.approve('changed')
    with psycopg.connect(DSN) as db:
        db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        db.execute("UPDATE actions SET policy_version='new' WHERE action_id='changed'")
    with pytest.raises(psycopg.errors.RaiseException,match='POLICY_CHANGED'):worker.claim('changed')



def test_worker_signature_digest_sequence_lease_and_replay(co):
    _,_,a=prepare(co)
    good=msg(co,a,'START',1)
    with pytest.raises(Rejected,match='WORKER_AUTH_FAILED'): co.start(good.model_copy(update={'worker_id':'unknown'}))
    with pytest.raises(Rejected,match='WORKER_AUTH_FAILED'): co.start(good.model_copy(update={'signature':'f'*64}))
    bad=msg(co,a,'START',2)
    with pytest.raises(Rejected,match='SEQUENCE_INVALID'): co.start(bad)
    bad=co.auth.sign(**{**good.model_dump(exclude={'signature'}),'command_digest':'0'*64})
    with pytest.raises(Rejected,match='COMMAND_DIGEST_MISMATCH'): co.start(bad)
    bad=co.auth.sign(**{**good.model_dump(exclude={'signature'}),'lease_id':'wrong'})
    with pytest.raises(Rejected,match='STALE_LEASE_OR_FENCE'): co.start(bad)
    co.start(good)
    with pytest.raises(Rejected,match='SEQUENCE_INVALID'): co.start(good)
    co.heartbeat(msg(co,a,'HEARTBEAT',2))
    co.complete(msg(co,a,'RESULT',3,payload(a,'OUTCOME_UNKNOWN')))


def test_parent_account_and_browser_action_evidence_binding(co):
    r,_,a=prepare(co);co.start(msg(co,a,'START',1))
    p=payload(a);p['browser_action_id']='other'
    with pytest.raises(Rejected,match='EVIDENCE_INVALID'): co.complete(msg(co,a,'RESULT',2,p))
    co.complete(msg(co,a,'RESULT',2,payload(a,'OUTCOME_UNKNOWN')))
    with pytest.raises(Rejected,match='RECONCILIATION_PARENT_INVALID'):
        co.create(req('verify',Op.VERIFY_SUBMISSION,account='mock-other',parent=r.command.action_id))


def test_reconciliation_interruption_is_reclaimable(co):
    r,_,a=prepare(co);co.start(msg(co,a,'START',1));co.complete(msg(co,a,'RESULT',2,payload(a,'OUTCOME_UNKNOWN')))
    co.create(req('verify',Op.VERIFY_SUBMISSION,parent=r.command.action_id)); b=claim(co,'verify');co.start(msg(co,b,'START',1));expire(co,b);co.recover()
    assert co.get(r.command.action_id)['status']=='RECONCILING'
    assert co.get('verify')['status']=='APPROVED'
    b2=claim(co,'verify','mock-worker-b'); assert b2['fencing_token']>b['fencing_token']


def test_mode_and_mock_only_validation(env):
    _,roles,dsn,co,_,_=env
    with pytest.raises(ValueError): Coordinator(dsn['coord'],schema=co.schema,expected_role=roles['coord'],mode='production')
    with pytest.raises(Exception): ExecutionRequest(tenant_id='mock-t',provider='UNI_ASSIST_MY_ASSIST',account_id='mock-a',resource_id='MOCK-CS-01',command=Command(action_id='x',operation=Op.CHECKOUT))



def _race(dsn,schema,action,worker,barrier,queue):
    try:
        c=Coordinator(dsn,MockAuthenticator(KEYS),schema=schema)
        barrier.wait(timeout=10)
        result=c.claim(c.auth.sign_claim(worker,action,secrets.token_hex(16)))
        queue.put(('won', result['fencing_token']))
    except Exception as e: queue.put(('failed',str(e)))


def test_account_lock_across_processes(co):
    for name in ('a','b'):
        co.create(req(name));co.issue_test_approval(name)
    ctx=multiprocessing.get_context('spawn');barrier=ctx.Barrier(2);queue=ctx.Queue()
    procs=[ctx.Process(target=_race,args=(DSN,co.schema,name,worker,barrier,queue)) for name,worker in [('a','mock-worker-a'),('b','mock-worker-b')]]
    for p in procs:p.start()
    for p in procs:p.join(15);assert p.exitcode==0
    results=[queue.get(timeout=3) for _ in procs]
    assert sorted(x[0] for x in results)==['failed','won']
    assert 'ACCOUNT_LOCKED' in next(x[1] for x in results if x[0]=='failed')


def test_nonfinal_write_reconciles_with_correct_read_only_operation(co):
    r=req('upload',Op.UPLOAD_DOCUMENT);co.create(r);co.issue_test_approval('upload')
    a=claim(co,'upload');co.start(msg(co,a,'START',1));co.complete(msg(co,a,'RESULT',2,payload(a,'OUTCOME_UNKNOWN')))
    co.create(req('inventory',Op.INSPECT_DOCUMENTS,parent='upload'));b=claim(co,'inventory');co.start(msg(co,b,'START',1))
    obs={'origin':'MOCK','page_key':'mock.documents.inventory','signals':['certificate-present']}
    co.complete(msg(co,b,'RESULT',2,payload(b,'SUCCEEDED',obs)))
    assert co.get('upload')['status']=='CONFIRMED'


def test_changed_approval_command_and_revoke_after_claim(co):
    r,ref,a=prepare(co);co.revoke_test_approval(ref)
    with pytest.raises(Rejected,match='APPROVAL_OR_POLICY_INVALID'):co.start(msg(co,a,'START',1))
    with co._connection() as db:
        db.execute("UPDATE mock_approvals SET revoked=FALSE, command_digest=%s WHERE approval_ref=%s",('0'*64,ref))
    with pytest.raises(Rejected,match='APPROVAL_OR_POLICY_INVALID'):co.start(msg(co,a,'START',1))


def test_missing_receipt_never_means_not_performed(co):
    r,_,a=prepare(co);co.start(msg(co,a,'START',1));co.complete(msg(co,a,'RESULT',2,payload(a,'OUTCOME_UNKNOWN')))
    co.create(req('verify',Op.VERIFY_SUBMISSION,parent=r.command.action_id)); b=claim(co,'verify'); co.start(msg(co,b,'START',1))
    co.complete(msg(co,b,'RESULT',2,payload(b,'FAILED_SAFE')))
    assert co.get(r.command.action_id)['status']=='HUMAN_REVIEW'


def test_claim_auth_and_nonce_replay(env):
    schema,roles,dsn,co,worker,_=env
    co.create(req('read',Op.INSPECT_ACCOUNT))
    nonce=secrets.token_hex(16)
    # Another login cannot assume the registered worker or call the claim function.
    with psycopg.connect(dsn['coord']) as db:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute(sql.SQL('SELECT {}.mock_worker_claim(%s,%s,%s)').format(sql.Identifier(schema)),('read',30,nonce))
    worker.claim('read',nonce=nonce)
    with pytest.raises(psycopg.errors.RaiseException,match='CLAIM_REPLAY'):
        worker.claim('read',nonce=nonce)



def _read_other_process(dsn,schema,role,queue):
    c=Coordinator(dsn,schema=schema,expected_role=role)
    queue.put((c.get('persisted')['status'],len(c.events('persisted'))))


def test_coordinator_process_restart_reads_committed_action(env):
    schema,roles,dsn,co,_,_=env
    co.create(req('persisted',Op.INSPECT_ACCOUNT))
    ctx=multiprocessing.get_context('spawn');q=ctx.Queue()
    p=ctx.Process(target=_read_other_process,args=(dsn['coord'],schema,roles['coord'],q));p.start();p.join(15)
    assert p.exitcode==0 and q.get(timeout=2)==('APPROVED',3)



def _crash_after_start(dsn,schema,a):
    c=Coordinator(dsn,MockAuthenticator(KEYS),schema=schema)
    c.start(message(c.auth,a,'mock-worker-a','START',1))
    os._exit(0)


def test_process_death_after_effect_barrier_recovers_unknown(co):
    r,_,a=prepare(co)
    ctx=multiprocessing.get_context('spawn');p=ctx.Process(target=_crash_after_start,args=(DSN,co.schema,a));p.start();p.join(15)
    assert p.exitcode==0
    expire(co,a); restarted=coordinator(co.schema);restarted.recover()
    assert restarted.get(r.command.action_id)['status']=='OUTCOME_UNKNOWN'


def _create_duplicate(dsn,schema,role,barrier,q):
    try:
        c=Coordinator(dsn,schema=schema,expected_role=role)
        barrier.wait(timeout=10); q.put(c.create(req('same')))
    except Exception as e:q.put('ERROR:'+str(e))


def test_concurrent_duplicate_creates_one_logical_action(env):
    schema,roles,dsn,co,_,_=env
    ctx=multiprocessing.get_context('spawn');barrier=ctx.Barrier(2);q=ctx.Queue()
    ps=[ctx.Process(target=_create_duplicate,args=(dsn['coord'],schema,roles['coord'],barrier,q)) for _ in range(2)]
    for p in ps:p.start()
    for p in ps:p.join(15); assert p.exitcode==0
    assert [q.get(timeout=2),q.get(timeout=2)]==['APPROVAL_REQUIRED','APPROVAL_REQUIRED']
    assert len(co.events('same'))==3
    with co._connection() as db:assert db.execute("SELECT count(*) AS n FROM actions WHERE action_id='same'").fetchone()['n']==1



def test_observation_payload_cannot_persist_arbitrary_data(co):
    _,_,a=prepare(co);co.start(msg(co,a,'START',1))
    p=payload(a,'SUCCEEDED',{'origin':'MOCK','page_key':'mock.documents.inventory','signals':['private data']})
    with pytest.raises(Rejected,match='EVIDENCE_INVALID'):co.complete(msg(co,a,'RESULT',2,p))


def test_full_durable_demo_uses_real_chromium_and_mock_portal(co):
    import subprocess, sys
    result=subprocess.run([sys.executable,'-m','demo.durable_execution'],capture_output=True,text=True,env=os.environ,timeout=40)
    assert result.returncode==0, result.stderr
    assert 'database rejects finalisation before death evidence' in result.stdout and 'mutation blocked' in result.stdout


def test_worker_cancellation_before_and_after_effect(co):
    _,_,a=prepare(co)
    assert co.cancel(msg(co,a,'CANCEL',1))['status']=='CANCELLED'
    co.create(req('later'));co.issue_test_approval('later');b=claim(co,'later');co.start(msg(co,b,'START',1))
    assert co.cancel(msg(co,b,'CANCEL',2))['status']=='OUTCOME_UNKNOWN'


def test_interrupted_reconciliation_can_be_cancelled_and_released(co):
    r,_,a=prepare(co);co.start(msg(co,a,'START',1));co.complete(msg(co,a,'RESULT',2,payload(a,'OUTCOME_UNKNOWN')))
    co.create(req('verify',Op.VERIFY_SUBMISSION,parent=r.command.action_id));b=claim(co,'verify');co.start(msg(co,b,'START',1))
    assert co.cancel(msg(co,b,'CANCEL',2))['status']=='APPROVED'
    assert co.get(r.command.action_id)['status']=='RECONCILING'
    assert claim(co,'verify','mock-worker-b')['fencing_token']>b['fencing_token']


def test_startup_performs_recovery_on_expired_effect(co):
    _,_,a=prepare(co);co.start(msg(co,a,'START',1));expire(co,a)
    next_process=coordinator(co.schema)
    assert next_process.startup()==['action-1']
    assert next_process.get('action-1')['status']=='OUTCOME_UNKNOWN'


def test_invalid_transition_and_unknown_operation_fail_closed(co):
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        ExecutionRequest(tenant_id='mock-tenant',account_id='mock-account',resource_id='MOCK-CS-01',command={'action_id':'x','operation':'UNREGISTERED'})
    co.create(req('read',Op.INSPECT_ACCOUNT))
    with co._connection() as db:
        with pytest.raises(Rejected,match='INVALID_TRANSITION'):
            co._transition(db,'read','APPROVED','CONFIRMED','forbidden')
    assert co.get('read')['status']=='APPROVED'


def test_fixture_fee_and_document_are_required_and_digest_bound(env):
    from pydantic import ValidationError
    _,_,_,co,_,_=env
    r=req('fee'); co.create(r); row=co.get('fee')
    assert row['facts_json']['amount']=='75.00' and row['facts_json']['currency']=='EUR'
    assert row['facts_json']['document_sha256']==r.document_sha256
    with pytest.raises(ValidationError):
        ExecutionRequest.model_validate({**r.model_dump(mode='json'), 'amount':'76.00'})
    with pytest.raises(ValidationError):
        ExecutionRequest.model_validate({**r.model_dump(mode='json'), 'document_sha256':'0'*64})
    with pytest.raises(ValidationError):
        ExecutionRequest.model_validate({**r.model_dump(mode='json'), 'amount':None})



def test_migrations_are_versioned_and_idempotent(env):
    from pathlib import Path
    from nansen.integrations.coordinator.restricted import migrate_offline
    schema,roles,_,co,_,_=env
    with pytest.raises(RuntimeError,match='runtime migrations disabled'):co.migrate()
    with co._connection() as db:
        before=[r['version'] for r in db.execute('SELECT version FROM schema_migrations ORDER BY version').fetchall()]
    migrate_offline(DSN,schema,roles['owner'])
    with co._connection() as db:
        after=[r['version'] for r in db.execute('SELECT version FROM schema_migrations ORDER BY version').fetchall()]
    expected=sorted(p.stem for p in (Path(__file__).parents[1]/'nansen/integrations/coordinator/migrations').glob('[0-9][0-9][0-9]_*.sql'))
    assert before==after==expected
