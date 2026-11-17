"""Restricted mock lifecycle work in progress: no claim of actual worker execution."""
import os,uuid
import pytest
psycopg=pytest.importorskip('psycopg')
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from nansen.integrations.coordinator.restricted import migrate_offline
from nansen.integrations.coordinator.store import Coordinator
from nansen.integrations.coordinator.services import MockWorkerAuthority,MockApprovalAuthority
from nansen.integrations.coordinator.containment.authority import grant_mock_roles
from nansen.integrations.coordinator.contracts import ExecutionRequest
from nansen.integrations.myassist_mock.execution import Command,Op

DSN=os.getenv('NANSEN_TEST_POSTGRES_DSN')
pytestmark=pytest.mark.skipif(not DSN,reason='requires disposable mock PostgreSQL')

@pytest.fixture
def env():
    if not DSN: pytest.skip('requires disposable mock PostgreSQL')
    u=uuid.uuid4().hex; schema='life_'+u
    roles={k:k+'_'+u for k in ('owner','coord','verify','worker','launch','reconcile','approve')}
    with psycopg.connect(DSN,autocommit=True) as c:
        c.execute(sql.SQL('CREATE ROLE {} NOLOGIN NOINHERIT').format(sql.Identifier(roles['owner'])))
        for k in roles:
            if k!='owner':c.execute(sql.SQL('CREATE ROLE {} LOGIN NOINHERIT').format(sql.Identifier(roles[k])))
    try:
        migrate_offline(DSN,schema,roles['owner'])
        grant_mock_roles(DSN,schema,roles['coord'],roles['verify'],worker_role=roles['worker'],launcher_role=roles['launch'],reconciler_role=roles['reconcile'],approver_role=roles['approve'])
        d={k:make_conninfo(DSN,user=v) for k,v in roles.items() if k!='owner'}
        co=Coordinator(d['coord'],schema=schema,expected_role=roles['coord'])
        worker=MockWorkerAuthority(d['worker'],schema,roles['worker'])
        approver=MockApprovalAuthority(d['approve'],schema,roles['approve'])
        yield schema,roles,d,co,worker,approver
    finally:
        with psycopg.connect(DSN,autocommit=True) as c:
            c.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(schema)))
            for r in roles.values():c.execute(sql.SQL('DROP ROLE IF EXISTS {}').format(sql.Identifier(r)))


def req(action='a',operation=Op.SELECT_COURSE):
    return ExecutionRequest(tenant_id='mock-t',account_id='mock-a',resource_id='MOCK-CS-01',command=Command(action_id=action,operation=operation,course_ref='MOCK-CS-01' if operation==Op.SELECT_COURSE else None))


def test_separate_approval_and_worker_identity_derived_from_database(env):
    schema,roles,dsn,co,worker,approver=env
    co.startup();assert co.create(req())=='APPROVAL_REQUIRED'
    with psycopg.connect(dsn['coord']) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(sql.SQL('SELECT {}.mock_approval_issue(%s,%s)').format(sql.Identifier(schema)),('a',60))
    approver.approve('a');lease=worker.claim('a');assert lease['fencing_token']==1
    assert lease['lease_id'].startswith('mock-lease-')
    with psycopg.connect(DSN,row_factory=dict_row) as c:
        c.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        row=c.execute('SELECT * FROM leases WHERE lease_id=%s',(lease['lease_id'],)).fetchone()
        principal=c.execute('SELECT worker_id FROM worker_principals').fetchone()['worker_id']
        assert row['worker_id']==principal
        assert c.execute("SELECT gate_state FROM mutation_gates WHERE account_id='mock-a'").fetchone()['gate_state']=='BLOCKED'
    # Neither coordinator nor worker can call the old spoofable function.
    for key in ('coord','worker'):
        with psycopg.connect(dsn[key]) as c:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(sql.SQL('SELECT {}.mock_db_claim_action(%s,%s,%s,%s)').format(sql.Identifier(schema)),('a','mock-worker-fake','mock-lease-'+'0'*32,30))


def test_revocation_is_durable_and_never_releases_without_proof(env):
    schema,roles,dsn,co,worker,approver=env
    co.create(req());approver.approve('a');lease=worker.claim('a')
    assert co.revoke(lease['lease_id'])=='LEASED'
    restarted=Coordinator(dsn['coord'],schema=schema,expected_role=roles['coord']);restarted.startup()
    with restarted._connection() as c:
        assert c.execute('SELECT status FROM leases WHERE lease_id=%s',(lease['lease_id'],)).fetchone()['status']=='REVOKED'
        assert c.execute('SELECT execution_state,lease_id FROM account_locks WHERE account_id=%s',('mock-a',)).fetchone()=={'execution_state':'TERMINATION_PENDING','lease_id':lease['lease_id']}
        assert c.execute('SELECT gate_state FROM mutation_gates WHERE account_id=%s',('mock-a',)).fetchone()['gate_state']=='BLOCKED'
    co.create(req('other'));approver.approve('other')
    with pytest.raises(psycopg.errors.CheckViolation,match='MUTATION_GATE_BLOCKED'):worker.claim('other')


def test_create_sql_rejects_caller_controlled_digest_and_unregistered_fields(env):
    schema,_,dsn,co,worker,approver=env
    co.create(req())
    with psycopg.connect(dsn['coord']) as c:
        c.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        from psycopg.types.json import Jsonb
        bad=req('evil').model_dump(mode='json');bad['command']['private_data']='example'
        with pytest.raises(psycopg.errors.RaiseException,match='INVALID_MOCK_REQUEST'):
            c.execute('SELECT mock_coordinator_create(%s)',(Jsonb(bad),))
    with psycopg.connect(dsn['coord']) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(sql.SQL('SELECT {}.mock_db_create_action(%s,%s,%s,%s,%s,%s::jsonb,%s,%s::jsonb)').format(sql.Identifier(schema)),('b','mock-t','mock-a','MOCK-CS-01','INSPECT_ACCOUNT','{}','0'*64,'{}'))


def setup_owner_launch_fixture(schema,lease):
    """Synthetic row fixture only; no actual worker/cgroup is launched."""
    with psycopg.connect(DSN,row_factory=dict_row) as c:
        c.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        wid=c.execute('SELECT worker_id FROM leases WHERE lease_id=%s',(lease,)).fetchone()['worker_id']
        c.execute("INSERT INTO containment_boundaries(lease_id,boundary_id,state,boot_id,cgroup_path,cgroup_inode) VALUES(%s,'fixture-boundary','PREPARED','fixture-boot','fixture-path',123)",(lease,))
        c.execute("UPDATE containment_boundaries SET state='ACTIVE' WHERE lease_id=%s",(lease,))
        c.execute("INSERT INTO containment_launch_attestations(lease_id,boundary_id,boot_id,cgroup_path,cgroup_inode,pid_namespace_inode,host_pid,process_start_ticks,worker_id) VALUES(%s,'fixture-boundary','fixture-boot','fixture-path',123,456,789,111,%s)",(lease,wid))


def test_worker_start_requires_trusted_launch_and_current_fence(env):
    schema,roles,dsn,co,worker,approver=env
    co.create(req());approver.approve('a');lease=worker.claim('a')
    with pytest.raises(psycopg.errors.RaiseException,match='TRUSTED_LAUNCH_REQUIRED'):
        worker.start(lease['lease_id'],lease['fencing_token'])
    setup_owner_launch_fixture(schema,lease['lease_id'])
    with pytest.raises(psycopg.errors.RaiseException,match='STALE_LEASE_OR_FENCE'):
        worker.start(lease['lease_id'],lease['fencing_token']+1)
    assert worker.start(lease['lease_id'],lease['fencing_token'])=='EXECUTING'
    assert co.revoke(lease['lease_id'])=='OUTCOME_UNKNOWN'
    with co._connection() as c:
        assert c.execute('SELECT lease_id FROM account_locks WHERE account_id=%s',('mock-a',)).fetchone()['lease_id']==lease['lease_id']
        assert c.execute('SELECT gate_state FROM mutation_gates WHERE account_id=%s',('mock-a',)).fetchone()['gate_state']=='BLOCKED'
    with pytest.raises(psycopg.errors.RaiseException,match='STALE_LEASE_OR_FENCE'):
        worker.start(lease['lease_id'],lease['fencing_token'])


def test_expired_worker_lease_never_passes_start_barrier(env):
    schema,_,_,co,worker,approver=env
    co.create(req());approver.approve('a');lease=worker.claim('a');setup_owner_launch_fixture(schema,lease['lease_id'])
    with psycopg.connect(DSN) as c:
        c.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        c.execute("UPDATE leases SET expires_at=clock_timestamp()-interval '1 second' WHERE lease_id=%s",(lease['lease_id'],))
    with pytest.raises(psycopg.errors.RaiseException,match='STALE_LEASE_OR_FENCE'):
        worker.start(lease['lease_id'],lease['fencing_token'])
    assert co.revoke(lease['lease_id'])=='LEASED'  # no effect barrier crossed


def test_approval_revocation_between_claim_and_start_is_denied(env):
    schema,_,_,co,worker,approver=env
    co.create(req());ref=approver.approve('a');lease=worker.claim('a');setup_owner_launch_fixture(schema,lease['lease_id'])
    with psycopg.connect(DSN) as c:
        c.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        c.execute('UPDATE mock_approvals SET revoked=TRUE WHERE approval_ref=%s',(ref,))
    with pytest.raises(psycopg.errors.RaiseException,match='APPROVAL_OR_POLICY_INVALID'):
        worker.start(lease['lease_id'],lease['fencing_token'])


def test_watchdog_fresh_instance_discovers_expired_db_work_and_holds(env):
    from nansen.integrations.coordinator.containment.watchdog import MockDurableWatchdog
    schema,roles,dsn,co,worker,approver=env
    co.create(req());approver.approve('a');lease=worker.claim('a');setup_owner_launch_fixture(schema,lease['lease_id'])
    assert worker.start(lease['lease_id'],lease['fencing_token'])=='EXECUTING'
    with psycopg.connect(DSN) as c:
        c.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        c.execute("UPDATE leases SET expires_at=clock_timestamp()-interval '1 second' WHERE lease_id=%s",(lease['lease_id'],))
    restarted=Coordinator(dsn['coord'],schema=schema,expected_role=roles['coord'])
    assert MockDurableWatchdog(restarted).run_once()=={lease['lease_id']:'HOLD_TERMINATION_SERVICE_NOT_IMPLEMENTED'}
    assert restarted.get('a')['status']=='OUTCOME_UNKNOWN'
    with restarted._connection() as c:
        assert c.execute('SELECT lease_id FROM account_locks WHERE account_id=%s',('mock-a',)).fetchone()['lease_id']==lease['lease_id']
        assert not c.execute('SELECT 1 FROM termination_evidence WHERE lease_id=%s',(lease['lease_id'],)).fetchone()
    assert MockDurableWatchdog(Coordinator(dsn['coord'],schema=schema,expected_role=roles['coord'])).run_once()=={lease['lease_id']:'HOLD_TERMINATION_SERVICE_NOT_IMPLEMENTED'}


def test_direct_coordinator_registry_activation_is_removed(env):
    from nansen.integrations.coordinator.containment import registry
    from nansen.integrations.coordinator.containment.supervisor import ContainmentError
    _,_,_,co,worker,approver=env
    with pytest.raises(ContainmentError,match='TRUSTED_LAUNCHER_NOT_IMPLEMENTED'):registry.activate(co,'fake',None)
    with pytest.raises(ContainmentError,match='TRUSTED_LAUNCHER_NOT_IMPLEMENTED'):registry.register(co,'fake',None)


def test_worker_service_rejects_privilege_drift(env):
    schema,roles,dsn,co,worker,approver=env
    with psycopg.connect(DSN,autocommit=True) as c:
        c.execute(sql.SQL('GRANT UPDATE(status) ON {}.actions TO {}').format(sql.Identifier(schema),sql.Identifier(roles['worker'])))
    with pytest.raises(PermissionError,match='column write'):worker._connection()
    with psycopg.connect(DSN,autocommit=True) as c:
        c.execute(sql.SQL('REVOKE UPDATE(status) ON {}.actions FROM {}').format(sql.Identifier(schema),sql.Identifier(roles['worker'])))
        c.execute(sql.SQL('GRANT EXECUTE ON FUNCTION {}.accept_mock_termination(text) TO {}').format(sql.Identifier(schema),sql.Identifier(roles['worker'])))
    with pytest.raises(PermissionError,match='unexpected service function authority'):worker._connection()


def test_offline_reprovision_revokes_removed_worker_authority(env):
    schema,roles,dsn,co,worker,approver=env
    new='newworker_'+uuid.uuid4().hex
    with psycopg.connect(DSN,autocommit=True) as c:
        c.execute(sql.SQL('CREATE ROLE {} LOGIN NOINHERIT').format(sql.Identifier(new)))
    try:
        grant_mock_roles(DSN,schema,roles['coord'],roles['verify'],worker_role=new,launcher_role=roles['launch'],reconciler_role=roles['reconcile'],approver_role=roles['approve'])
        with psycopg.connect(dsn['worker']) as c:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(sql.SQL('SELECT {}.mock_worker_claim(%s,%s,%s)').format(sql.Identifier(schema)),('a',30,'0'*32))
    finally:
        with psycopg.connect(DSN,autocommit=True) as c:
            c.execute(sql.SQL('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA {} FROM {}').format(sql.Identifier(schema),sql.Identifier(new)))
            c.execute(sql.SQL('REVOKE ALL ON SCHEMA {} FROM {}').format(sql.Identifier(schema),sql.Identifier(new)))
            c.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(new)))


def test_unfinished_termination_verifier_cannot_record_unsafe_path_proof(env):
    from nansen.integrations.coordinator.containment.authority import MockVerifier
    from nansen.integrations.coordinator.containment.supervisor import ContainmentError
    schema,roles,dsn,co,worker,approver=env
    verifier=MockVerifier(dsn['verify'],schema,roles['verify'])
    with pytest.raises(ContainmentError,match='TRUSTED_TERMINATION_VERIFIER_NOT_IMPLEMENTED'):
        verifier.verify_and_record('missing')
    with psycopg.connect(dsn['verify']) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(sql.SQL('SELECT {}.accept_mock_termination(%s)').format(sql.Identifier(schema)),('missing',))


def test_new_coordinator_process_discovers_revoked_work_from_database(env):
    import json,subprocess,sys
    from nansen.integrations.coordinator.containment.watchdog import MockDurableWatchdog
    schema,roles,dsn,co,worker,approver=env
    co.create(req());approver.approve('a');lease=worker.claim('a');setup_owner_launch_fixture(schema,lease['lease_id'])
    assert worker.start(lease['lease_id'],lease['fencing_token'])=='EXECUTING'
    co.revoke(lease['lease_id'])
    code='''import json,sys
from nansen.integrations.coordinator.store import Coordinator
from nansen.integrations.coordinator.containment.watchdog import MockDurableWatchdog
c=Coordinator(sys.argv[1],schema=sys.argv[2],expected_role=sys.argv[3]);c.startup()
print(json.dumps({'status':c.get('a')['status'],'holds':MockDurableWatchdog(c).run_once()}))
'''
    result=subprocess.run([sys.executable,'-c',code,dsn['coord'],schema,roles['coord']],text=True,capture_output=True,timeout=20,check=True)
    state=json.loads(result.stdout.strip())
    assert state['status']=='OUTCOME_UNKNOWN'
    assert state['holds']=={lease['lease_id']:'HOLD_TERMINATION_SERVICE_NOT_IMPLEMENTED'}
    # This is a coordinator subprocess restart, not a supervisor restart.


def test_roles_cannot_assume_worker_or_approval_identity(env):
    schema,roles,dsn,co,worker,approver=env
    for other in ('worker','approve','verify','launch','reconcile'):
        with psycopg.connect(dsn['coord']) as c:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(sql.SQL('SET ROLE {}').format(sql.Identifier(roles[other])))


def test_missing_account_lease_expiry_fails_start_closed(env):
    schema,_,_,co,worker,approver=env
    co.create(req());approver.approve('a');lease=worker.claim('a');setup_owner_launch_fixture(schema,lease['lease_id'])
    with psycopg.connect(DSN) as c:
        c.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        c.execute('UPDATE account_locks SET expires_at=NULL WHERE lease_id=%s',(lease['lease_id'],))
    with pytest.raises(psycopg.errors.RaiseException,match='STALE_LEASE_OR_FENCE'):
        worker.start(lease['lease_id'],lease['fencing_token'])


def test_database_rejects_malformed_mock_fee_even_if_text_matches(env):
    import json
    schema,_,dsn,_,_,_=env
    raw={'tenant_id':'mock-t','provider':'MOCK_MY_ASSIST','account_id':'mock-a','resource_id':'MOCK-CS-01',
         'command':{'action_id':'bad-fee','operation':'STUDENT_FINALISE','course_ref':None,'interrupt_after_effect':False},
         'parent_action_id':None,'amount':75.00,'currency':'EUR','document_ref':'mock-certificate',
         'document_sha256':'0db9afbdb69e0773553a05c5137911efd592a87139a32a81910d58fe84c06237'}
    with psycopg.connect(dsn['coord']) as c:
        with pytest.raises(psycopg.errors.RaiseException,match='INVALID_MOCK_FACTS'):
            payload=json.dumps(raw).replace('\"amount\": 75.0','\"amount\": 75.00')
            c.execute(sql.SQL('SELECT {}.mock_coordinator_create(%s::jsonb)').format(sql.Identifier(schema)),(payload,))


def test_execution_slot_release_requires_proof_and_keeps_write_gate_closed(env):
    schema,_,_,co,worker,approver=env
    co.create(req());approver.approve('a');lease=worker.claim('a');setup_owner_launch_fixture(schema,lease['lease_id'])
    assert worker.start(lease['lease_id'],lease['fencing_token'])=='EXECUTING'
    assert co.revoke(lease['lease_id'])=='OUTCOME_UNKNOWN'
    with pytest.raises(psycopg.errors.CheckViolation,match='TERMINATION_EVIDENCE_REQUIRED'):
        co.release_execution(lease['lease_id'])
    # Offline fixture simulates evidence: this test does not verify OS death.
    with psycopg.connect(DSN) as c:
        c.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        c.execute('SELECT accept_mock_termination(%s)',(lease['lease_id'],))
    assert co.release_execution(lease['lease_id'])=='OUTCOME_UNKNOWN'
    assert co.release_execution(lease['lease_id'])=='ALREADY_RELEASED'
    with co._connection() as c:
        assert c.execute('SELECT lease_id FROM account_locks WHERE account_id=%s',('mock-a',)).fetchone()['lease_id'] is None
        assert c.execute('SELECT gate_state FROM mutation_gates WHERE account_id=%s',('mock-a',)).fetchone()['gate_state']=='BLOCKED'
    co.create(req('another'));approver.approve('another')
    with pytest.raises(psycopg.errors.CheckViolation,match='MUTATION_GATE_BLOCKED'):worker.claim('another')


def test_pre_effect_dead_lease_needs_fresh_approval_and_does_not_rearm(env):
    schema,_,_,co,worker,approver=env
    co.create(req());ref=approver.approve('a');lease=worker.claim('a')
    setup_owner_launch_fixture(schema,lease['lease_id'])
    assert co.revoke(lease['lease_id'])=='LEASED'
    with psycopg.connect(DSN) as c:
        c.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        c.execute('SELECT accept_mock_termination(%s)',(lease['lease_id'],))
    assert co.release_execution(lease['lease_id'])=='APPROVAL_REQUIRED'
    assert co.get('a')['approval_ref'] is None
    with co._connection() as c:
        assert c.execute('SELECT revoked FROM mock_approvals WHERE approval_ref=%s',(ref,)).fetchone()['revoked'] is True
        assert c.execute('SELECT gate_state FROM mutation_gates WHERE account_id=%s',('mock-a',)).fetchone()['gate_state']=='BLOCKED'
    approver.approve('a')
    with pytest.raises(psycopg.errors.CheckViolation,match='MUTATION_GATE_BLOCKED'):worker.claim('a')


def test_worker_claim_nonce_cannot_be_replayed(env):
    schema,roles,dsn,co,worker,approver=env
    co.create(req());approver.approve('a');nonce='a'*32
    issued=worker.claim('a',nonce=nonce)
    assert issued['fencing_token']==1
    with pytest.raises(psycopg.errors.RaiseException,match='CLAIM_REPLAY'):
        worker.claim('a',nonce=nonce)
    # Invalid caller-provided nonce never establishes an execution lease.
    with pytest.raises(psycopg.errors.RaiseException,match='INVALID_CLAIM_NONCE'):
        worker.claim('a',nonce='bad')


def test_separate_worker_logins_race_for_same_account(env):
    """Two actual DB identities contend; the gate admits at most one lease."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    schema,roles,dsn,co,worker,approver=env
    role='worker2_'+uuid.uuid4().hex
    with psycopg.connect(DSN,autocommit=True) as c:
        c.execute(sql.SQL('CREATE ROLE {} LOGIN NOINHERIT').format(sql.Identifier(role)))
    try:
        grant_mock_roles(DSN,schema,roles['coord'],roles['verify'],worker_role=roles['worker'],
                         additional_worker_roles=(role,),launcher_role=roles['launch'],
                         reconciler_role=roles['reconcile'],approver_role=roles['approve'])
        second=MockWorkerAuthority(make_conninfo(DSN,user=role),schema,role)
        for name in ('a','b'):co.create(req(name));approver.approve(name)
        barrier=Barrier(2)
        def run(authority,action):
            barrier.wait(timeout=10)
            try:return ('claimed',authority.claim(action))
            except psycopg.Error as e:return ('rejected',str(e))
        with ThreadPoolExecutor(max_workers=2) as pool:
            first=pool.submit(run,worker,'a');other=pool.submit(run,second,'b')
            results=[first.result(timeout=20),other.result(timeout=20)]
        assert sorted(r[0] for r in results)==['claimed','rejected']
        assert 'MUTATION_GATE_BLOCKED' in next(r[1] for r in results if r[0]=='rejected')
        with psycopg.connect(DSN,row_factory=dict_row) as c:
            c.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
            assert c.execute("SELECT count(*) AS n FROM leases WHERE status='ACTIVE'").fetchone()['n']==1
            assert c.execute("SELECT gate_state FROM mutation_gates WHERE account_id='mock-a'").fetchone()['gate_state']=='BLOCKED'
    finally:
        # Remove grants before dropping the second role.
        grant_mock_roles(DSN,schema,roles['coord'],roles['verify'],worker_role=roles['worker'],
                         launcher_role=roles['launch'],reconciler_role=roles['reconcile'],approver_role=roles['approve'])
        with psycopg.connect(DSN,autocommit=True) as c:
            c.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(role)))


def test_mock_history_is_append_only_even_for_ordinary_owner_sql(env):
    schema,roles,dsn,co,_,_=env
    co.create(req())
    for table in ('execution_events','evidence','termination_evidence'):
        for command in ('UPDATE','DELETE','TRUNCATE'):
            # Termination evidence has its own row-level UPDATE/DELETE guard;
            # its empty table cannot trigger row-level checks without a fixture.
            if table=='termination_evidence' and command!='TRUNCATE':continue
            with psycopg.connect(DSN) as c:
                c.execute(sql.SQL('SET LOCAL ROLE {}').format(sql.Identifier(roles['owner'])))
                if command=='UPDATE': query=sql.SQL('UPDATE {}.{} SET {} = {}').format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier('action_id'),sql.Identifier('action_id'))
                elif command=='DELETE':query=sql.SQL('DELETE FROM {}.{}').format(sql.Identifier(schema),sql.Identifier(table))
                else:query=sql.SQL('TRUNCATE {}.{}').format(sql.Identifier(schema),sql.Identifier(table))
                with pytest.raises(psycopg.errors.CheckViolation,match='MOCK_HISTORY_APPEND_ONLY'):c.execute(query)
    assert [e['new_status'] for e in co.events('a')]==['CREATED','VALIDATED','APPROVAL_REQUIRED']
