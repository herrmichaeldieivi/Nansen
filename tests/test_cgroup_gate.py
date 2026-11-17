"""Real Linux cgroup + PostgreSQL gate tests; MOCK only, privileged local setup."""
import multiprocessing
import os
import secrets
import subprocess
import time
import uuid
import pytest
pytest.importorskip('psycopg')
pytest.importorskip('playwright.async_api')
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from nansen.integrations.coordinator.store import Coordinator,Rejected
from nansen.integrations.coordinator.trust import MockAuthenticator
from nansen.integrations.coordinator.containment.cgroup import MockCgroupBoundary,verify_empty
from nansen.integrations.coordinator.containment import registry
from nansen.integrations.coordinator.containment.authority import grant_mock_roles, MockVerifier
from nansen.integrations.coordinator.containment.supervisor import ContainmentError
from nansen.integrations.myassist_mock.execution import Op
from tests.test_durable_execution import KEYS,req,msg,payload,expire
from tests.test_worker_containment import portal,namespace_available
from tests.test_restricted_lifecycle_312 import env,req as strict_req,setup_owner_launch_fixture

DSN=os.getenv('NANSEN_TEST_POSTGRES_DSN')

def cgroup_available():
    if not namespace_available(): return False
    try:
        b=MockCgroupBoundary();b.close();return True
    except (OSError,subprocess.SubprocessError,ContainmentError): return False

pytestmark=pytest.mark.skipif(not DSN or not cgroup_available(),reason='needs PostgreSQL, root-assisted cgroup v2, PID namespaces and Chromium')

@pytest.fixture
def co():
    uid=uuid.uuid4().hex
    schema='test_gate_'+uid
    coord_role='coord_'+uid; verifier_role='verify_'+uid
    admin=Coordinator(DSN,MockAuthenticator(KEYS),schema=schema);admin.migrate()
    with psycopg.connect(DSN,autocommit=True) as db:
        for role in (coord_role,verifier_role):
            db.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB').format(sql.Identifier(role)))
    grant_mock_roles(DSN,schema,coord_role,verifier_role)
    c=Coordinator(make_conninfo(DSN,user=coord_role),MockAuthenticator(KEYS),schema=schema,migrate_on_startup=False)
    c._test_verifier_dsn=make_conninfo(DSN,user=verifier_role); c._test_verifier_role=verifier_role
    yield c
    with psycopg.connect(DSN,autocommit=True) as db:
        db.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
        for role in (coord_role,verifier_role):db.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(role)))

def claim(c,action,worker='mock-worker-a'):
    return c.claim(c.auth.sign_claim(worker,action,secrets.token_hex(16)))

def ready_action(c):
    c.create(req());c.issue_test_approval('action-1');return claim(c,'action-1')

def _verify_worker(dsn,schema,role,lease_id,q):
    verifier=MockVerifier(dsn,schema,role)
    try:q.put(('ok',registry.verify_and_record(verifier,lease_id)))
    except Exception as e:q.put(('error',str(e)))

def independently_verify(c,lease_id):
    ctx=multiprocessing.get_context('spawn');q=ctx.Queue();p=ctx.Process(target=_verify_worker,args=(c._test_verifier_dsn,c.schema,c._test_verifier_role,lease_id,q))
    p.start();p.join(12);assert p.exitcode==0
    return q.get(timeout=2)


def test_real_cgroup_expiry_database_gate_and_readonly_quarantine(co):
    a=ready_action(co)
    with pytest.raises(Rejected,match='CONTAINMENT_NOT_ACTIVE'):co.start(msg(co,a,'START',1))
    with portal() as (app,url):
        b=MockCgroupBoundary();s=None
        try:
            registry.register(co,a['lease_id'],b.identity)
            s=registry.launch_registered(co,a['lease_id'],b,url,delay=10)
            co.start(msg(co,a,'START',1));s.start()
            assert not verify_empty(b.identity) and len((b.path/'cgroup.procs').read_text().splitlines())>=3
            # While the environment is live, SQL and normal completion/cancel cannot release.
            with pytest.raises(psycopg.errors.CheckViolation):
                with co._connection() as db: db.execute('UPDATE account_locks SET lease_id=NULL WHERE lease_id=%s',(a['lease_id'],))
            with pytest.raises(Rejected,match='USE_SUPERVISOR_TERMINATION'):co.cancel(msg(co,a,'CANCEL',2))
            expire(co,a);assert co.recover()==[]
            with co._connection() as db:
                row=db.execute('SELECT * FROM account_locks WHERE lease_id=%s',(a['lease_id'],)).fetchone()
                assert row['execution_state']=='TERMINATION_PENDING'
            co.create(req('other'));co.issue_test_approval('other')
            with pytest.raises(Rejected,match='ACCOUNT_LOCKED'):claim(co,'other','mock-worker-b')
            registry.request_termination(co,a['lease_id'])
            with pytest.raises(ContainmentError): registry.verify_and_record(MockVerifier(co._test_verifier_dsn,co.schema,co._test_verifier_role),a['lease_id'])
            b.kill();s.process.wait(timeout=10)
            assert independently_verify(co,a['lease_id'])[0]=='ok'
            assert co.recover()==['action-1']
            assert co.get('action-1')['status']=='OUTCOME_UNKNOWN'
            with co._connection() as db:
                assert db.execute("SELECT execution_state FROM account_locks WHERE account_id='mock-account'").fetchone()['execution_state']=='QUARANTINED_UNKNOWN'
            with pytest.raises(Rejected,match='UNRESOLVED_OR_DUPLICATE_EFFECT'):claim(co,'other','mock-worker-b')
            co.create(req('verify',Op.VERIFY_SUBMISSION,parent='action-1'))
            read=claim(co,'verify','mock-worker-b')
            with co._connection() as db:
                assert db.execute('SELECT execution_state FROM account_locks WHERE lease_id=%s',(read['lease_id'],)).fetchone()['execution_state']=='RECONCILIATION_ONLY'
            assert all(x.course is None for x in app.state.mock_sessions.values())
        finally:
            if s:
                if s.process.poll() is None:b.kill();s.process.wait(timeout=10)
                s.close()
            b.close()


def test_unregistered_and_unknown_boundary_never_release(env):
    schema,roles,dsn,co,worker,approver=env
    co.create(strict_req());approver.approve('a');lease=worker.claim('a')
    co.revoke(lease['lease_id'])
    with pytest.raises(psycopg.errors.CheckViolation,match='TERMINATION_EVIDENCE_REQUIRED'):
        co.release_execution(lease['lease_id'])
    with co._connection() as db:
        assert db.execute('SELECT lease_id FROM account_locks WHERE lease_id=%s',(lease['lease_id'],)).fetchone()
        assert db.execute("SELECT gate_state FROM mutation_gates WHERE account_id='mock-a'").fetchone()['gate_state']=='BLOCKED'

def _kill_then_wait(identity,url,q,signal_parent):
    from pathlib import Path
    b=object.__new__(MockCgroupBoundary);b.path=Path(identity.path);b.identity=identity
    s=b.launch(url,delay=20);s.start()
    q.put('BROWSER_READY')
    signal_parent.wait(timeout=15)
    b.kill();q.put('KILL_ISSUED')
    time.sleep(30)  # parent intentionally kills this supervisor before recording evidence


def test_supervisor_death_after_kill_before_db_record_recovered_independently(co):
    a=ready_action(co)
    with portal() as (app,url):
        b=MockCgroupBoundary();p=None
        try:
            registry.register(co,a['lease_id'],b.identity)
            ctx=multiprocessing.get_context('spawn');q=ctx.Queue();ev=ctx.Event()
            p=ctx.Process(target=_kill_then_wait,args=(b.identity,url,q,ev));p.start()
            assert q.get(timeout=15)=='BROWSER_READY'
            registry.activate(co,a['lease_id'],b.identity);co.start(msg(co,a,'START',1))
            expire(co,a);assert co.recover()==[]
            registry.request_termination(co,a['lease_id']);ev.set()
            assert q.get(timeout=15)=='KILL_ISSUED'
            p.kill();p.join(10);assert not p.is_alive()
            restarted=Coordinator(co.dsn,MockAuthenticator(KEYS),schema=co.schema,migrate_on_startup=False)
            assert restarted.startup()==[]
            assert restarted.get('action-1')['status']=='EXECUTING'
            end=time.monotonic()+10
            while not verify_empty(b.identity) and time.monotonic()<end:time.sleep(.05)
            assert independently_verify(co,a['lease_id'])[0]=='ok'
            assert restarted.recover()==['action-1']
            assert restarted.get('action-1')['status']=='OUTCOME_UNKNOWN'
            assert all(x.course is None for x in app.state.mock_sessions.values())
        finally:
            if p and p.is_alive():p.kill();p.join(10)
            if not verify_empty(b.identity):b.kill();time.sleep(.3)
            b.close()


def test_identity_reuse_and_mismatched_evidence_fail_closed(co):
    from dataclasses import replace
    a=ready_action(co);b=MockCgroupBoundary()
    try:
        assert not verify_empty(replace(b.identity,inode=b.identity.inode+1))
        assert not verify_empty(replace(b.identity,boot_id='different-boot'))
        registry.register(co,a['lease_id'],b.identity)
        with psycopg.connect(DSN,row_factory=psycopg.rows.dict_row) as db:
            db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(co.schema)))
            row=db.execute('SELECT * FROM containment_boundaries WHERE lease_id=%s',(a['lease_id'],)).fetchone()
            db.execute("INSERT INTO termination_evidence(lease_id,boundary_id,verifier_id,source,boot_id,cgroup_inode) VALUES(%s,%s,'test','fixture',%s,%s)",(a['lease_id'],'wrong-boundary',row['boot_id'],row['cgroup_inode']))
            db.execute("UPDATE containment_boundaries SET state='TERMINATION_PENDING' WHERE lease_id=%s",(a['lease_id'],))
            db.execute("UPDATE containment_boundaries SET state='EMPTY_VERIFIED' WHERE lease_id=%s",(a['lease_id'],))
        with pytest.raises(psycopg.errors.CheckViolation):
            with co._connection() as db:db.execute('UPDATE account_locks SET lease_id=NULL WHERE lease_id=%s',(a['lease_id'],))
    finally:b.close()


def test_cgroup_kill_handles_concurrent_forks_without_survivors():
    from nansen.integrations.coordinator.containment.cgroup import _root
    b=MockCgroupBoundary();p=None
    try:
        _root('sh','-c','printf 64 > "$1/pids.max"','sh',b.path)
        script='printf "%s\\n" "$$" > "$1/cgroup.procs"; shift; uid="$1"; gid="$2"; shift 2; exec setpriv --reuid="$uid" --regid="$gid" --init-groups --no-new-privs "$@"'
        code="import subprocess,sys,time; print('FORKING',flush=True); procs=[]\nwhile True:\n procs=[p for p in procs if p.poll() is None]; procs.append(subprocess.Popen([sys.executable,'-c','import time;time.sleep(10)'])); time.sleep(.02)"
        p=subprocess.Popen(['sudo','-n','sh','-c',script,'sh',str(b.path),str(os.getuid()),str(os.getgid()),'python3','-c',code],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        assert p.stdout.readline().strip()=='FORKING'
        time.sleep(.2);assert len((b.path/'cgroup.procs').read_text().splitlines())>1
        b.kill();p.wait(timeout=10)
        deadline=time.monotonic()+5
        while not verify_empty(b.identity) and time.monotonic()<deadline:time.sleep(.05)
        assert verify_empty(b.identity)
    finally:
        if p and p.poll() is None:b.kill();p.wait(timeout=10)
        b.close()


def test_strict_containment_requirement_cannot_be_cleared(env):
    schema,roles,dsn,co,worker,approver=env
    co.create(strict_req());approver.approve('a');lease=worker.claim('a')
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with co._connection() as db:db.execute('UPDATE leases SET requires_containment=false WHERE lease_id=%s',(lease['lease_id'],))
    # Offline admin tests the independent schema trigger too, not as runtime.
    with pytest.raises(psycopg.errors.RaiseException,match='containment requirement cannot be changed'):
        with psycopg.connect(DSN) as db:
            db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
            db.execute('UPDATE leases SET requires_containment=false WHERE lease_id=%s',(lease['lease_id'],))

def test_staged_mock_result_survives_restart_and_requires_empty_boundary(co):
    a=ready_action(co)
    with portal() as (_,url):
        b=MockCgroupBoundary();s=None
        try:
            registry.register(co,a['lease_id'],b.identity)
            s=registry.launch_registered(co,a['lease_id'],b,url,delay=15)
            co.start(msg(co,a,'START',1));s.start()
            # Test-signed envelope represents an unknown outcome; it is not a real portal receipt.
            staged=co.complete(msg(co,a,'RESULT',2,payload(a,'OUTCOME_UNKNOWN')))
            assert staged['status']=='TERMINATION_PENDING'
            with pytest.raises(Rejected,match='TERMINATION_EVIDENCE_REQUIRED'):co.finalize_pending(a['lease_id'])
            restarted=Coordinator(co.dsn,MockAuthenticator(KEYS),schema=co.schema,migrate_on_startup=False)
            assert restarted.startup()==[]
            with co._connection() as db:assert db.execute('SELECT 1 FROM pending_results WHERE lease_id=%s',(a['lease_id'],)).fetchone()
            b.kill();s.process.wait(timeout=10)
            assert independently_verify(co,a['lease_id'])[0]=='ok'
            assert restarted.finalize_pending(a['lease_id'])['status']=='OUTCOME_UNKNOWN'
            with pytest.raises(Rejected,match='NO_PENDING_RESULT'):restarted.finalize_pending(a['lease_id'])
            with restarted._connection() as db:
                assert db.execute("SELECT execution_state FROM account_locks WHERE account_id='mock-account'").fetchone()['execution_state']=='QUARANTINED_UNKNOWN'
        finally:
            if s:
                if s.process.poll() is None:b.kill();s.process.wait(timeout=10)
                s.close()
            b.close()


def test_account_lock_row_and_fencing_counter_cannot_be_erased(env):
    schema,roles,dsn,co,worker,approver=env
    co.create(strict_req());approver.approve('a');lease=worker.claim('a')
    for statement in ('DELETE FROM account_locks WHERE lease_id=%s','UPDATE account_locks SET fencing_token=0 WHERE lease_id=%s'):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with co._connection() as db:db.execute(statement,(lease['lease_id'],))
    with pytest.raises(psycopg.errors.RaiseException,match='account lock rows cannot be deleted'):
        with psycopg.connect(DSN) as db:
            db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
            db.execute('DELETE FROM account_locks WHERE lease_id=%s',(lease['lease_id'],))
    with pytest.raises(psycopg.errors.RaiseException,match='fencing token cannot decrease'):
        with psycopg.connect(DSN) as db:
            db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
            db.execute('UPDATE account_locks SET fencing_token=0 WHERE lease_id=%s',(lease['lease_id'],))

def test_coordinator_cannot_forge_termination_or_impersonate_verifier(co):
    a=ready_action(co);b=MockCgroupBoundary()
    try:
        registry.register(co,a['lease_id'],b.identity);registry.request_termination(co,a['lease_id'])
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with co._connection() as db:
                db.execute("INSERT INTO termination_evidence(lease_id,boundary_id,verifier_id,source,boot_id,cgroup_inode) VALUES(%s,'x','x','x','x',1)",(a['lease_id'],))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with co._connection() as db:
                db.execute("UPDATE containment_boundaries SET state='EMPTY_VERIFIED' WHERE lease_id=%s",(a['lease_id'],))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with co._connection() as db:db.execute('SELECT accept_mock_termination(%s)',(a['lease_id'],))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with co._connection() as db:db.execute(sql.SQL('SET ROLE {}').format(sql.Identifier(co._test_verifier_role)))
        with pytest.raises(ContainmentError,match='verifier requires'):
            MockVerifier(co.dsn,co.schema,co._test_verifier_role).verify_and_record(a['lease_id'])
        with pytest.raises(ContainmentError,match='separate verifier identity'):
            registry.verify_and_record(co,a['lease_id'])
        assert independently_verify(co,a['lease_id'])[0]=='ok'
        assert co.recover()==['action-1']
    finally:b.close()


def test_durable_watchdog_discovers_lease_and_recovers_after_process_restart(co):
    from nansen.integrations.coordinator.containment.watchdog import MockDurableWatchdog
    a=ready_action(co)
    with portal() as (app,url):
        b=MockCgroupBoundary();p=None
        try:
            registry.register(co,a['lease_id'],b.identity)
            ctx=multiprocessing.get_context('spawn');q=ctx.Queue();ev=ctx.Event()
            p=ctx.Process(target=_kill_then_wait,args=(b.identity,url,q,ev));p.start()
            assert q.get(timeout=15)=='BROWSER_READY'
            registry.activate(co,a['lease_id'],b.identity);co.start(msg(co,a,'START',1))
            expire(co,a);p.kill();p.join(10)
            # Fresh objects do not know the old supervisor or pidfd. All discovery is durable.
            restarted=Coordinator(co.dsn,MockAuthenticator(KEYS),schema=co.schema,migrate_on_startup=False)
            verifier=MockVerifier(co._test_verifier_dsn,co.schema,co._test_verifier_role)
            watchdog=MockDurableWatchdog(restarted,verifier)
            deadline=time.monotonic()+10
            while time.monotonic()<deadline:
                result=watchdog.run_once()
                if result.get(a['lease_id'])=='PROOF_RECORDED':break
                time.sleep(.1)
            else:pytest.fail(f'watchdog did not recover: {result}')
            assert restarted.get('action-1')['status']=='OUTCOME_UNKNOWN'
            assert all(x.course is None for x in app.state.mock_sessions.values())
            co.create(req('other'));co.issue_test_approval('other')
            with pytest.raises(Rejected,match='UNRESOLVED_OR_DUPLICATE_EFFECT'):claim(co,'other','mock-worker-b')
        finally:
            if p and p.is_alive():p.kill();p.join(10)
            if not verify_empty(b.identity):b.kill();time.sleep(.3)
            b.close()


def test_durable_watchdog_fails_closed_without_identity(env):
    from nansen.integrations.coordinator.containment.watchdog import MockDurableWatchdog
    schema,roles,dsn,co,worker,approver=env
    co.create(strict_req());approver.approve('a');lease=worker.claim('a')
    with psycopg.connect(DSN) as db:
        db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        db.execute("UPDATE leases SET expires_at=clock_timestamp()-interval '1 second' WHERE lease_id=%s",(lease['lease_id'],))
    assert MockDurableWatchdog(co).run_once()[lease['lease_id']]=='HOLD_TERMINATION_SERVICE_NOT_IMPLEMENTED'
    with co._connection() as db:
        assert db.execute('SELECT execution_state FROM account_locks WHERE lease_id=%s',(lease['lease_id'],)).fetchone()['execution_state']=='TERMINATION_PENDING'
        assert not db.execute('SELECT 1 FROM termination_evidence WHERE lease_id=%s',(lease['lease_id'],)).fetchone()



def test_database_rejects_new_uncontained_leases(env):
    schema,roles,dsn,co,worker,approver=env
    # Read-only action avoids the separate mutation-gate trigger firing first.
    co.create(strict_req('a',Op.INSPECT_ACCOUNT))
    query="INSERT INTO leases(lease_id,action_id,worker_id,fencing_token,expires_at,status,requires_containment) VALUES('bad','a','worker',1,clock_timestamp(),'ACTIVE',FALSE)"
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with co._connection() as db:db.execute(query)
    # Migration trigger separately refuses it even to the offline owner.
    with pytest.raises(psycopg.errors.RaiseException,match='all execution leases require containment'):
        with psycopg.connect(DSN) as db:
            db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
            db.execute(query)

def test_watchdog_keeps_lock_if_verifier_unavailable(co):
    from nansen.integrations.coordinator.containment.watchdog import MockDurableWatchdog
    a=ready_action(co);b=MockCgroupBoundary()
    try:
        registry.register(co,a['lease_id'],b.identity);expire(co,a)
        # Correct type but invalid credentials: verification must not release.
        verifier=MockVerifier(co.dsn,co.schema,co._test_verifier_role)
        assert MockDurableWatchdog(co,verifier).run_once()[a['lease_id']]=='HOLD_REVIEW'
        with co._connection() as db:
            assert db.execute('SELECT execution_state FROM account_locks WHERE lease_id=%s',(a['lease_id'],)).fetchone()['execution_state']=='TERMINATION_PENDING'
            assert not db.execute('SELECT 1 FROM termination_evidence WHERE lease_id=%s',(a['lease_id'],)).fetchone()
    finally:b.close()


def test_watchdog_changed_identity_does_not_kill_or_release(co, monkeypatch):
    from nansen.integrations.coordinator.containment import watchdog as module
    a=ready_action(co);b=MockCgroupBoundary()
    try:
        registry.register(co,a['lease_id'],b.identity);expire(co,a)
        monkeypatch.setattr(module,'identity_matches',lambda _:False)
        def must_not_kill(_): raise AssertionError('attempted kill of an unknown boundary')
        monkeypatch.setattr(module,'kill_registered',must_not_kill)
        result=module.MockDurableWatchdog(co,MockVerifier(co._test_verifier_dsn,co.schema,co._test_verifier_role)).run_once()
        assert result[a['lease_id']]=='HOLD_IDENTITY_UNKNOWN'
        with co._connection() as db:
            assert db.execute('SELECT 1 FROM account_locks WHERE lease_id=%s',(a['lease_id'],)).fetchone()
            assert not db.execute('SELECT 1 FROM termination_evidence WHERE lease_id=%s',(a['lease_id'],)).fetchone()
    finally:b.close()


def test_watchdog_db_unavailable_fails_without_verification(env,monkeypatch):
    from nansen.integrations.coordinator.containment.watchdog import MockDurableWatchdog
    schema,roles,dsn,co,worker,approver=env
    co.create(strict_req());approver.approve('a');lease=worker.claim('a')
    def fail(): raise ConnectionError('database unavailable')
    # Actual first discovery operation is the failing dependency, not an unused method.
    with monkeypatch.context() as m:
        m.setattr(co,'_connection',fail)
        with pytest.raises(ConnectionError): MockDurableWatchdog(co).run_once()
    with co._connection() as db:
        assert db.execute('SELECT lease_id FROM account_locks WHERE lease_id=%s',(lease['lease_id'],)).fetchone()
        assert not db.execute('SELECT 1 FROM termination_evidence WHERE lease_id=%s',(lease['lease_id'],)).fetchone()
        assert db.execute("SELECT gate_state FROM mutation_gates WHERE account_id='mock-a'").fetchone()['gate_state']=='BLOCKED'
    # No actual worker was launched; this does not demonstrate outage-time killing.



def test_two_watchdogs_compete_to_finalize_staged_unknown(co):
    from concurrent.futures import ThreadPoolExecutor
    from nansen.integrations.coordinator.containment.watchdog import MockDurableWatchdog
    a=ready_action(co)
    with portal() as (_,url):
        b=MockCgroupBoundary();s=None
        try:
            registry.register(co,a['lease_id'],b.identity)
            s=registry.launch_registered(co,a['lease_id'],b,url,delay=15)
            co.start(msg(co,a,'START',1));s.start()
            assert co.complete(msg(co,a,'RESULT',2,payload(a,'OUTCOME_UNKNOWN')))['status']=='TERMINATION_PENDING'
            def run():
                v=MockVerifier(co._test_verifier_dsn,co.schema,co._test_verifier_role)
                return MockDurableWatchdog(co,v).run_once()
            with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(lambda _:run(),range(2)))
            # A losing pass may observe a competing state transition and hold.
            # No result is silently retried and the next pass repairs leftovers.
            for _ in range(10):
                if co.get('action-1')['status']=='OUTCOME_UNKNOWN':break
                time.sleep(.1);run()
            assert co.get('action-1')['status']=='OUTCOME_UNKNOWN',results
            with co._connection() as db:
                assert db.execute('SELECT count(*) AS n FROM termination_evidence WHERE lease_id=%s',(a['lease_id'],)).fetchone()['n']==1
                assert not db.execute('SELECT 1 FROM pending_results WHERE lease_id=%s',(a['lease_id'],)).fetchone()
                assert db.execute("SELECT execution_state FROM account_locks WHERE account_id='mock-account'").fetchone()['execution_state']=='QUARANTINED_UNKNOWN'
        finally:
            if s:
                if s.process.poll() is None:b.kill();s.process.wait(timeout=10)
                s.close()
            if not verify_empty(b.identity): b.kill();time.sleep(.2)
            b.close()


def test_coordinator_cannot_insert_already_verified_boundary(env):
    schema,roles,dsn,co,worker,approver=env
    co.create(strict_req());approver.approve('a');lease=worker.claim('a')
    q="INSERT INTO containment_boundaries(lease_id,boundary_id,state,boot_id,cgroup_path,cgroup_inode) VALUES(%s,'b','EMPTY_VERIFIED','x','x',1)"
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with co._connection() as db:db.execute(q,(lease['lease_id'],))
    with pytest.raises(psycopg.errors.RaiseException,match='boundary must start PREPARED'):
        with psycopg.connect(DSN) as db:
            db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
            db.execute(q,(lease['lease_id'],))

def test_database_must_reject_coordinator_erasing_unknown_outcome(env):
    # Synthetic owner-seeded launch row is only a SQL-state test, not OS proof.
    schema,roles,dsn,co,worker,approver=env
    co.create(strict_req());approver.approve('a');lease=worker.claim('a')
    setup_owner_launch_fixture(schema,lease['lease_id']);worker.start(lease['lease_id'],lease['fencing_token']);co.revoke(lease['lease_id'])
    assert co.get('a')['status']=='OUTCOME_UNKNOWN'
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with co._connection() as db:db.execute("UPDATE actions SET status='FAILED' WHERE action_id='a'")
    with co._connection() as db:
        assert db.execute("SELECT gate_state FROM mutation_gates WHERE account_id='mock-a'").fetchone()['gate_state']=='BLOCKED'

def test_verifier_security_definer_uses_fixed_search_path(env):
    schema,roles,dsn,co,worker,approver=env
    with psycopg.connect(dsn['verify'],row_factory=psycopg.rows.dict_row) as db:
        row=db.execute('''SELECT p.proconfig FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname=%s AND p.proname='accept_mock_termination' ''',(schema,)).fetchone()
        assert row['proconfig']==[f'search_path=pg_catalog, {schema}, pg_temp']
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute(sql.SQL('SELECT {}.accept_mock_termination(%s)').format(sql.Identifier(schema)),('missing',))