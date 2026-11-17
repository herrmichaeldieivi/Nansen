"""Adversarial PostgreSQL role tests for the partial DB-owned mock gate.

No real OS termination or authoritative reconciliation is asserted here. The
schema owner is only used to construct test fixtures and never by the runtime.
"""
import concurrent.futures
import os
import secrets
import uuid
import pytest
psycopg=pytest.importorskip('psycopg')
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from nansen.integrations.coordinator.restricted import migrate_offline, RestrictedCoordinator, PROTECTED
from nansen.integrations.coordinator.containment.authority import grant_mock_roles
from nansen.integrations.coordinator.services import MockWorkerAuthority,MockApprovalAuthority
from nansen.integrations.coordinator.contracts import ExecutionRequest
from nansen.integrations.myassist_mock.execution import Command,Op

DSN=os.getenv('NANSEN_TEST_POSTGRES_DSN')
pytestmark=pytest.mark.skipif(not DSN,reason='requires disposable PostgreSQL')

@pytest.fixture
def roles():
    uid=uuid.uuid4().hex
    schema='locked_'+uid;owner='owner_'+uid;coord='coord_'+uid;verifier='verify_'+uid
    worker='worker_'+uid;launcher='launcher_'+uid;reconciler='reconciler_'+uid;approver='approver_'+uid
    with psycopg.connect(DSN,autocommit=True) as c:
        c.execute(sql.SQL('CREATE ROLE {} NOLOGIN NOINHERIT').format(sql.Identifier(owner)))
        for r in (coord,verifier,worker,launcher,reconciler,approver):
            c.execute(sql.SQL('CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS').format(sql.Identifier(r)))
    try:
        migrate_offline(DSN,schema,owner)
        grant_mock_roles(DSN,schema,coord,verifier,worker_role=worker,launcher_role=launcher,reconciler_role=reconciler,approver_role=approver)
        api=RestrictedCoordinator(make_conninfo(DSN,user=coord),schema,coord)
        api._test_worker=MockWorkerAuthority(make_conninfo(DSN,user=worker),schema,worker)
        api._test_approver=MockApprovalAuthority(make_conninfo(DSN,user=approver),schema,approver)
        yield schema,owner,coord,verifier,api
    finally:
        with psycopg.connect(DSN,autocommit=True) as c:
            c.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(schema)))
            for r in (coord,verifier,worker,launcher,reconciler,approver,owner):c.execute(sql.SQL('DROP ROLE IF EXISTS {}').format(sql.Identifier(r)))


def request(name, operation=Op.SELECT_COURSE):
    cmd=Command(action_id=name,operation=operation,**({'course_ref':'MOCK-CS-01'} if operation==Op.SELECT_COURSE else {}))
    return ExecutionRequest(tenant_id='mock-tenant',account_id='mock-account',resource_id='MOCK-CS-01',command=cmd)


def fixture_approve(api, action):
    # Distinct mock approval role; not a real student approval.
    return api._test_approver.approve(action)


def test_runtime_refuses_admin_or_wrong_login_and_role_memberships(roles):
    schema,owner,coord,verifier,api=roles
    with pytest.raises(PermissionError):RestrictedCoordinator(DSN,schema,coord)._connection()
    with pytest.raises(PermissionError):RestrictedCoordinator(make_conninfo(DSN,user=verifier),schema,coord)._connection()
    with psycopg.connect(DSN,autocommit=True) as c:
        extra='extra_'+uuid.uuid4().hex
        c.execute(sql.SQL('CREATE ROLE {} NOLOGIN').format(sql.Identifier(extra)))
        c.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier(extra),sql.Identifier(coord)))
    try:
        with pytest.raises(PermissionError,match='memberships'):api._connection()
    finally:
        with psycopg.connect(DSN,autocommit=True) as c:
            c.execute(sql.SQL('REVOKE {} FROM {}').format(sql.Identifier(extra),sql.Identifier(coord)))
            c.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(extra)))


def test_untrusted_coordinator_cannot_modify_any_protected_table(roles):
    schema,_,coord,_,api=roles
    assert api.create(request('pending'))=='APPROVAL_REQUIRED'
    dsn=make_conninfo(DSN,user=coord)
    for table in PROTECTED:
        with psycopg.connect(DSN) as admin:
            column=admin.execute('''SELECT column_name FROM information_schema.columns
                WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position LIMIT 1''',(schema,table)).fetchone()[0]
        for statement in ('UPDATE','DELETE','INSERT','TRUNCATE'):
            with psycopg.connect(dsn) as db:
                if statement=='UPDATE':q=sql.SQL('UPDATE {}.{} SET {}={} WHERE false').format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(column),sql.Identifier(column))
                elif statement=='DELETE':q=sql.SQL('DELETE FROM {}.{} WHERE false').format(sql.Identifier(schema),sql.Identifier(table))
                elif statement=='INSERT':q=sql.SQL('INSERT INTO {}.{} DEFAULT VALUES').format(sql.Identifier(schema),sql.Identifier(table))
                else:q=sql.SQL('TRUNCATE {}.{}').format(sql.Identifier(schema),sql.Identifier(table))
                with pytest.raises(psycopg.errors.InsufficientPrivilege):db.execute(q)


def test_privilege_escape_against_real_coordinator_login(roles):
    schema,_,coord,verifier,api=roles
    assert api.create(request('old'))=='APPROVAL_REQUIRED';fixture_approve(api,'old')
    issued=api._test_worker.claim('old');lease=issued['lease_id']
    assert issued['fencing_token']==1
    # Simulate an uncertain operation and a termination evidence fixture using
    # the offline owner. No OS death claim is made by this test.
    with psycopg.connect(DSN) as db:
        db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        db.execute("INSERT INTO containment_boundaries(lease_id,boundary_id,state,boot_id,cgroup_path,cgroup_inode) VALUES(%s,'boundary','PREPARED','boot','fixture',1)",(lease,))
        db.execute("UPDATE containment_boundaries SET state='TERMINATION_PENDING' WHERE lease_id=%s",(lease,))
        db.execute('SELECT accept_mock_termination(%s)',(lease,))
        db.execute("INSERT INTO evidence(evidence_id,action_id,lease_id,sequence,origin,digest) VALUES('fixture-evidence','old',%s,1,'MOCK','fixture')",(lease,))
        db.execute("UPDATE actions SET status='OUTCOME_UNKNOWN',effect_started_at=clock_timestamp() WHERE action_id='old'")
        db.execute("UPDATE account_locks SET lease_id=NULL,worker_id=NULL,expires_at=NULL,execution_state='QUARANTINED_UNKNOWN' WHERE lease_id=%s",(lease,))
    assert api.create(request('new'))=='APPROVAL_REQUIRED';fixture_approve(api,'new')
    dsn=make_conninfo(DSN,user=coord)
    attacks=[
      ("UPDATE actions SET status='FAILED' WHERE action_id='old'",()),
      ("UPDATE actions SET status='SUCCEEDED' WHERE action_id='old'",()),
      ("UPDATE actions SET status='NOT_PERFORMED' WHERE action_id='old'",()),
      ("UPDATE actions SET status='CONFIRMED' WHERE action_id='old'",()),
      ("UPDATE actions SET effect_started_at=NULL WHERE action_id='old'",()),
      ("UPDATE actions SET command_digest=%s WHERE action_id='old'",('0'*64,)),
      ('DELETE FROM termination_evidence WHERE lease_id=%s',(lease,)),
      ("DELETE FROM evidence WHERE evidence_id='fixture-evidence'",()),
      ("DELETE FROM execution_events WHERE action_id='old'",()),
      ("INSERT INTO evidence(evidence_id,action_id,lease_id,sequence,origin,digest) VALUES('forged','old',%s,1,'MOCK','x')",(lease,)),
      ("UPDATE mutation_gates SET gate_state='OPEN',blocked_action_id=NULL WHERE account_id='mock-account'",()),
      ("UPDATE account_locks SET execution_state='IDLE' WHERE account_id='mock-account'",()),
      ("UPDATE containment_boundaries SET state='ACTIVE' WHERE lease_id=%s",(lease,)),
      ("INSERT INTO containment_boundaries(lease_id,boundary_id,state,boot_id,cgroup_path,cgroup_inode) VALUES(%s,'fake','ACTIVE','x','x',1)",(lease,)),
      ('SELECT accept_mock_termination(%s)',(lease,)),
    ]
    for query,params in attacks:
        with psycopg.connect(dsn) as db:
            db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
            with pytest.raises(psycopg.errors.InsufficientPrivilege):db.execute(query,params)
    with psycopg.connect(dsn) as db:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute(sql.SQL('SET ROLE {}').format(sql.Identifier(verifier)))
    with pytest.raises(psycopg.errors.CheckViolation,match='MUTATION_GATE_BLOCKED'):
        api._test_worker.claim('new')
    with psycopg.connect(DSN,row_factory=dict_row) as db:
        db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
        assert db.execute("SELECT status FROM actions WHERE action_id='old'").fetchone()['status']=='OUTCOME_UNKNOWN'
        assert db.execute("SELECT gate_state FROM mutation_gates WHERE account_id='mock-account'").fetchone()['gate_state']=='BLOCKED'
        assert db.execute('SELECT 1 FROM termination_evidence WHERE lease_id=%s',(lease,)).fetchone()
        assert db.execute("SELECT 1 FROM evidence WHERE evidence_id='fixture-evidence'").fetchone()
        assert db.execute("SELECT 1 FROM execution_events WHERE action_id='old'").fetchone()


def test_two_mutations_cannot_race_through_database_gate(roles):
    schema,_,_,_,api=roles
    for name in ('one','two'):
        api.create(request(name));fixture_approve(api,name)
    def claim(name):
        try:return ('won',api._test_worker.claim(name))
        except psycopg.Error as e:return ('rejected',str(e))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(claim,('one','two')))
    assert sorted(r[0] for r in results)==['rejected','won']
    assert 'MUTATION_GATE_BLOCKED' in next(r[1] for r in results if r[0]=='rejected')


def test_runtime_detects_column_level_write_grants(roles):
    schema,_,coord,_,api=roles
    with psycopg.connect(DSN,autocommit=True) as db:
        db.execute(sql.SQL('GRANT UPDATE(status) ON {}.actions TO {}').format(sql.Identifier(schema),sql.Identifier(coord)))
    try:
        with pytest.raises(PermissionError,match='column write'):api._connection()
    finally:
        with psycopg.connect(DSN,autocommit=True) as db:
            db.execute(sql.SQL('REVOKE UPDATE(status) ON {}.actions FROM {}').format(sql.Identifier(schema),sql.Identifier(coord)))


def test_grant_provisioner_removes_stale_column_privileges(roles):
    schema,_,coord,verifier,api=roles
    with psycopg.connect(DSN,autocommit=True) as db:
        db.execute(sql.SQL('GRANT UPDATE(status) ON {}.actions TO {}').format(sql.Identifier(schema),sql.Identifier(coord)))
    grant_mock_roles(DSN,schema,coord,verifier)
    assert api.create(request('revalidated'))=='APPROVAL_REQUIRED'
    with psycopg.connect(make_conninfo(DSN,user=coord)) as db:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute(sql.SQL("UPDATE {}.actions SET status='FAILED' WHERE false").format(sql.Identifier(schema)))


def test_coordinator_runtime_migrations_and_privileged_login_are_fail_closed(roles):
    from nansen.integrations.coordinator.store import Coordinator
    from nansen.integrations.coordinator.trust import MockAuthenticator
    schema,_,coord,_,_=roles
    auth=MockAuthenticator({'mock-worker-a':b'a'*32})
    with pytest.raises(ValueError,match='runtime migrations disabled'):
        Coordinator(DSN,auth,schema=schema,migrate_on_startup=True)
    with pytest.raises(PermissionError,match='explicit restricted'):
        Coordinator(DSN,auth,schema=schema)
    privileged=Coordinator(DSN,auth,schema=schema,expected_role=coord)
    with pytest.raises(PermissionError):privileged._connection()
    runtime=Coordinator(make_conninfo(DSN,user=coord),auth,schema=schema,expected_role=coord)
    with pytest.raises(RuntimeError,match='runtime migrations disabled'):runtime.migrate()
    runtime.startup()
    assert runtime.create(request('supported'))=='APPROVAL_REQUIRED'
    with runtime._connection() as db:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("UPDATE actions SET status='FAILED' WHERE false")


def test_additional_worker_launcher_reconciler_roles_are_distinct_and_unprivileged(roles):
    schema,_,coord,verifier,_=roles
    extra=['worker_'+uuid.uuid4().hex,'launcher_'+uuid.uuid4().hex,'reconciler_'+uuid.uuid4().hex]
    with psycopg.connect(DSN,autocommit=True) as db:
        for r in extra:db.execute(sql.SQL('CREATE ROLE {} LOGIN NOINHERIT').format(sql.Identifier(r)))
    try:
        grant_mock_roles(DSN,schema,coord,verifier,worker_role=extra[0],launcher_role=extra[1],reconciler_role=extra[2])
        for r in extra:
            with psycopg.connect(make_conninfo(DSN,user=r)) as db:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    db.execute(sql.SQL("UPDATE {}.actions SET status='CONFIRMED' WHERE false").format(sql.Identifier(schema)))
                db.rollback()
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    db.execute(sql.SQL('SELECT {}.accept_mock_termination(%s)').format(sql.Identifier(schema)),('missing',))
        with pytest.raises(ValueError,match='identities must differ'):
            grant_mock_roles(DSN,schema,coord,verifier,worker_role=coord,launcher_role=extra[1],reconciler_role=extra[2])
    finally:
        with psycopg.connect(DSN,autocommit=True) as db:
            for r in extra:
                db.execute(sql.SQL('REVOKE ALL ON SCHEMA {} FROM {}').format(sql.Identifier(schema),sql.Identifier(r)))
                db.execute(sql.SQL('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA {} FROM {}').format(sql.Identifier(schema),sql.Identifier(r)))
                db.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(r)))


def test_upgrade_conservatively_blocks_existing_write_accounts():
    from pathlib import Path
    uid=uuid.uuid4().hex; schema='upgrade_'+uid; owner='owner_'+uid
    with psycopg.connect(DSN,autocommit=True) as db:
        db.execute(sql.SQL('CREATE ROLE {} NOLOGIN NOINHERIT').format(sql.Identifier(owner)))
        db.execute(sql.SQL('CREATE SCHEMA {} AUTHORIZATION {}').format(sql.Identifier(schema),sql.Identifier(owner)))
    try:
        with psycopg.connect(DSN) as db:
            db.execute(sql.SQL('SET LOCAL ROLE {}').format(sql.Identifier(owner)))
            db.execute(sql.SQL('SET LOCAL search_path TO {}').format(sql.Identifier(schema)))
            db.execute('CREATE TABLE schema_migrations(version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp())')
            paths=sorted(Path('nansen/integrations/coordinator/migrations').glob('[0-9][0-9][0-9]_*.sql'))
            for p in paths:
                if p.name.startswith('012_'): break
                db.execute(p.read_text(),prepare=False)
                db.execute('INSERT INTO schema_migrations(version) VALUES(%s)',(p.stem,))
            db.execute('''INSERT INTO actions(action_id,tenant_id,provider,account_id,resource_id,operation,operation_class,
                command_json,command_digest,schema_version,policy_version,status)
                VALUES('historical','mock-tenant','MOCK_MY_ASSIST','mock-account','MOCK-CS-01','SELECT_COURSE',
                 'NON_IDEMPOTENT_WRITE','{}','fixture','mock-command-1','mock-policy-1','OUTCOME_UNKNOWN')''')
        migrate_offline(DSN,schema,owner)
        migrate_offline(DSN,schema,owner)  # idempotent migration ledger
        with psycopg.connect(DSN,row_factory=dict_row) as db:
            db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
            gate=db.execute("SELECT * FROM mutation_gates WHERE account_id='mock-account'").fetchone()
            assert gate['gate_state']=='BLOCKED' and gate['blocked_action_id']=='historical'
    finally:
        with psycopg.connect(DSN,autocommit=True) as db:
            db.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
            db.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(owner)))


def test_db_claim_refuses_expired_revoked_or_mismatched_approval(roles):
    schema,_,_,_,api=roles
    for name,modification in (
        ('expired',"expires_at=clock_timestamp()-interval '1 second'"),
        ('revoked','revoked=TRUE'),
        ('altered',"command_digest='"+'0'*64+"'"),
    ):
        # Same account is fine because every rejected transaction rolls back.
        api.create(request(name));fixture_approve(api,name)
        with psycopg.connect(DSN) as db:
            db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(schema)))
            db.execute(sql.SQL('UPDATE mock_approvals SET '+modification+' WHERE action_id=%s'),(name,))
        with pytest.raises(psycopg.errors.RaiseException,match='APPROVAL_INVALID'):
            api._test_worker.claim(name)


def test_restricted_creation_is_idempotent_and_rejects_changed_content(roles):
    _,_,_,_,api=roles
    r=request('same');assert api.create(r)=='APPROVAL_REQUIRED'
    assert api.create(r)=='APPROVAL_REQUIRED'
    changed=ExecutionRequest(tenant_id='mock-tenant',account_id='mock-other',resource_id='MOCK-CS-01',command=r.command)
    with pytest.raises(psycopg.errors.RaiseException,match='IDEMPOTENCY_CONFLICT'):api.create(changed)


def test_owner_drift_and_unexpected_function_grants_fail_closed(roles):
    schema,_,coord,verifier,api=roles
    with psycopg.connect(DSN,autocommit=True) as db:
        db.execute(sql.SQL('GRANT EXECUTE ON FUNCTION {}.accept_mock_termination(text) TO {}').format(sql.Identifier(schema),sql.Identifier(coord)))
    with pytest.raises(PermissionError,match='unexpected coordinator function authority'):api.startup()
    grant_mock_roles(DSN,schema,coord,verifier)
    with psycopg.connect(DSN,autocommit=True) as db:
        db.execute(sql.SQL('ALTER FUNCTION {}.mock_db_claim_action(text,text,text,integer) OWNER TO {}').format(sql.Identifier(schema),sql.Identifier('user')))
    with pytest.raises(PermissionError,match='schema object owner mismatch'):api.startup()
    with pytest.raises(ValueError,match='all schema relations and functions must be owned'):grant_mock_roles(DSN,schema,coord,verifier)
