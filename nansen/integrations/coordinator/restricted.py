"""Fail-closed mock DB authority prototype. NOT the durable worker bridge.

Create, observation, revoke and proof-consuming execution-slot release are
implemented. A write claim closes the mutation gate; no function reopens it.
There is no runtime trusted launcher, verifier or reconciler. Mock use only.
"""
from pathlib import Path
from psycopg import connect, sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from .contracts import ExecutionRequest

PROTECTED=('actions','account_locks','leases','attempts','execution_events','evidence',
           'mock_approvals','claim_nonces','pending_results','containment_boundaries',
           'termination_evidence','mutation_gates','worker_principals','containment_launch_attestations')


def migrate_offline(admin_dsn, schema, owner_role):
    """Provision only: admin must be able to create schema and SET ROLE owner.

    Never call this from a runtime process or supply this DSN to one.
    """
    with connect(admin_dsn,row_factory=dict_row) as c:
        owner=c.execute('SELECT * FROM pg_roles WHERE rolname=%s',(owner_role,)).fetchone()
        if (not owner or owner['rolcanlogin'] or owner['rolsuper'] or owner['rolcreaterole'] or
            owner['rolcreatedb'] or owner['rolreplication'] or owner['rolbypassrls'] or owner['rolinherit']):
            raise ValueError('schema owner must be restricted NOLOGIN NOINHERIT')
        if c.execute('SELECT 1 FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles WHERE rolname=%s)',(owner_role,)).fetchone():
            raise ValueError('schema owner must have no role memberships')
        c.execute(sql.SQL('CREATE SCHEMA IF NOT EXISTS {} AUTHORIZATION {}').format(sql.Identifier(schema),sql.Identifier(owner_role)))
        actual=c.execute('SELECT pg_get_userbyid(nspowner) AS owner FROM pg_namespace WHERE nspname=%s',(schema,)).fetchone()
        if actual['owner']!=owner_role: raise ValueError('schema owner mismatch')
        c.execute(sql.SQL('SET LOCAL ROLE {}').format(sql.Identifier(owner_role)))
        c.execute(sql.SQL('SET LOCAL search_path TO {}').format(sql.Identifier(schema)))
        c.execute('CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp())')
        c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',('mock-exec-migrations:'+schema,))
        for path in sorted((Path(__file__).parent/'migrations').glob('[0-9][0-9][0-9]_*.sql')):
            if not c.execute('SELECT 1 FROM schema_migrations WHERE version=%s',(path.stem,)).fetchone():
                c.execute(path.read_text(),prepare=False)
                c.execute('INSERT INTO schema_migrations(version) VALUES (%s)',(path.stem,))


class RestrictedCoordinator:
    """Two-method experimental API with explicit restricted login validation."""
    def __init__(self, dsn, schema, expected_role):
        if not expected_role: raise ValueError('explicit coordinator login required')
        self.dsn,self.schema,self.expected_role=dsn,schema,expected_role

    def _connection(self):
        c=connect(self.dsn,row_factory=dict_row)
        try:
            row=c.execute('''SELECT session_user AS login,current_user AS role,r.rolsuper,r.rolcreaterole,
                r.rolcreatedb,r.rolreplication,r.rolbypassrls,r.rolinherit,r.rolcanlogin,
                pg_get_userbyid(n.nspowner) AS owner
                FROM pg_roles r CROSS JOIN pg_namespace n WHERE r.rolname=current_user AND n.nspname=%s''',(self.schema,)).fetchone()
            if (not row or row['login']!=self.expected_role or row['role']!=self.expected_role
                or row['role']==row['owner'] or any(row[x] for x in ('rolsuper','rolcreaterole','rolcreatedb','rolreplication','rolbypassrls','rolinherit'))
                or not row['rolcanlogin']): raise PermissionError('unexpected or privileged coordinator identity')
            owner=c.execute('SELECT * FROM pg_roles WHERE rolname=%s',(row['owner'],)).fetchone()
            if (not owner or any(owner[x] for x in ('rolcanlogin','rolsuper','rolcreaterole','rolcreatedb','rolreplication','rolbypassrls','rolinherit'))
                or c.execute('SELECT 1 FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles WHERE rolname=%s)',(row['owner'],)).fetchone()):
                raise PermissionError('schema owner identity is not restricted')
            foreign_object=c.execute('''SELECT 1 FROM pg_class cl JOIN pg_namespace n ON n.oid=cl.relnamespace
                WHERE n.nspname=%s AND pg_get_userbyid(cl.relowner)<>%s
                UNION ALL SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                WHERE n.nspname=%s AND pg_get_userbyid(p.proowner)<>%s LIMIT 1''',
                (self.schema,row['owner'],self.schema,row['owner'])).fetchone()
            if foreign_object: raise PermissionError('schema object owner mismatch')
            if c.execute('SELECT 1 FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles WHERE rolname=current_user)').fetchone():
                raise PermissionError('coordinator role must have no memberships')
            if c.execute('''SELECT 1 FROM pg_class cl JOIN pg_namespace n ON n.oid=cl.relnamespace
                WHERE n.nspname=%s AND pg_get_userbyid(cl.relowner)=current_user LIMIT 1''',(self.schema,)).fetchone():
                raise PermissionError('coordinator must not own schema relations')
            if c.execute("SELECT has_schema_privilege(current_user,%s,'CREATE') AS allowed",(self.schema,)).fetchone()['allowed']:
                raise PermissionError('coordinator must not create schema objects')
            if c.execute('''SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                WHERE n.nspname=%s AND pg_get_userbyid(p.proowner)=current_user LIMIT 1''',(self.schema,)).fetchone():
                raise PermissionError('coordinator must not own schema functions')
            for table in PROTECTED:
                qualified=sql.Identifier(self.schema,table).as_string(c)
                for privilege in ('INSERT','UPDATE','DELETE','TRUNCATE'):
                    if c.execute('SELECT has_table_privilege(current_user,%s,%s) AS allowed',(qualified,privilege)).fetchone()['allowed']:
                        raise PermissionError('coordinator has protected table write privileges')
                for privilege in ('INSERT','UPDATE'):
                    if c.execute('SELECT has_any_column_privilege(current_user,%s,%s) AS allowed',(qualified,privilege)).fetchone()['allowed']:
                        raise PermissionError('coordinator has protected column write privileges')
            unexpected=c.execute('''SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                WHERE n.nspname=%s AND has_function_privilege(current_user,p.oid,'EXECUTE')
                  AND p.oid NOT IN (
                    to_regprocedure(format('%%I.mock_coordinator_create(jsonb)',%s::text)),
                    to_regprocedure(format('%%I.mock_coordinator_revoke(text)',%s::text)),
                    to_regprocedure(format('%%I.mock_coordinator_release_execution(text)',%s::text)))
                LIMIT 1''',(self.schema,self.schema,self.schema,self.schema)).fetchone()
            if unexpected: raise PermissionError('unexpected coordinator function authority')
            fn=sql.Identifier(self.schema,'accept_mock_termination').as_string(c)+'(text)'
            if c.execute("SELECT has_function_privilege(current_user,%s,'EXECUTE') AS allowed",(fn,)).fetchone()['allowed']:
                raise PermissionError('coordinator must not have verifier authority')
            c.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(self.schema)))
            if not c.execute("SELECT 1 FROM schema_migrations WHERE version='019_claim_policy_diagnostic'").fetchone():
                raise PermissionError('required migrations missing')
            return c
        except BaseException:
            c.close();raise

    def startup(self):
        """Validate runtime identity/privileges only; no watchdog is started."""
        with self._connection():
            return None

    def create(self, request):
        r=request if isinstance(request,ExecutionRequest) else ExecutionRequest.model_validate(request)
        if r.parent_action_id: raise ValueError('reconciliation not implemented in restricted prototype')
        with self._connection() as c:
            return c.execute('SELECT mock_coordinator_create(%s) AS status',
                (Jsonb(r.model_dump(mode='json')),)).fetchone()['status']

    def revoke(self, lease_id):
        with self._connection() as c:
            return c.execute('SELECT mock_coordinator_revoke(%s) AS status',(lease_id,)).fetchone()['status']

    def release_execution(self,lease_id):
        """Release only with durable verifier evidence; mutation gate stays shut."""
        with self._connection() as c:
            return c.execute('SELECT mock_coordinator_release_execution(%s) AS status',(lease_id,)).fetchone()['status']
