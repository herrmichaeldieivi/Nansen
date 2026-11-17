"""Provision and use separate MOCK PostgreSQL coordinator/verifier identities.

The owner/migration credential is a root of trust and must never be held by the
coordinator or worker. This test facility is not a deployment IAM solution.
"""
from psycopg import connect,sql
from psycopg.rows import dict_row
from .cgroup import CgroupIdentity,verify_empty
from .supervisor import ContainmentError


def grant_mock_roles(admin_dsn, schema, coordinator_role, verifier_role, *, worker_role=None, launcher_role=None, reconciler_role=None, approver_role=None, additional_worker_roles=()):
    """Provision locked-down experimental roles for a disposable schema.

    This removes the previous broad coordinator DML grants. The old Coordinator
    methods have not yet been ported to the database-owned API and will fail
    under this role. The owner must be a dedicated NOLOGIN, unprivileged role.
    This helper is for fresh disposable schemas, not a production IAM system.
    """
    optional=(worker_role,launcher_role,reconciler_role)
    if any(optional) and not all(optional): raise ValueError('all additional mock roles required together')
    if additional_worker_roles and not worker_role: raise ValueError('primary worker role required')
    workers=([worker_role]+list(additional_worker_roles)) if worker_role else []
    identities=[coordinator_role,verifier_role]+(workers+[launcher_role,reconciler_role] if all(optional) else [])+([approver_role] if approver_role else [])
    if len(set(identities)) != len(identities): raise ValueError('identities must differ')
    with connect(admin_dsn,row_factory=dict_row) as db:
        owner=db.execute('SELECT pg_get_userbyid(nspowner) AS owner FROM pg_namespace WHERE nspname=%s',(schema,)).fetchone()
        if not owner: raise ValueError('unknown schema')
        root=db.execute('SELECT * FROM pg_roles WHERE rolname=%s',(owner['owner'],)).fetchone()
        if root['rolcanlogin'] or root['rolsuper'] or root['rolcreaterole'] or root['rolcreatedb'] or root['rolreplication'] or root['rolbypassrls'] or root['rolinherit']:
            raise ValueError('schema owner must be a restricted NOLOGIN NOINHERIT role')
        if db.execute('SELECT 1 FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles WHERE rolname=%s)',(owner['owner'],)).fetchone():
            raise ValueError('schema owner must have no role memberships')
        foreign_object=db.execute('''SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname=%s AND pg_get_userbyid(c.relowner)<>%s
            UNION ALL SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE n.nspname=%s AND pg_get_userbyid(p.proowner)<>%s LIMIT 1''',
            (schema,owner['owner'],schema,owner['owner'])).fetchone()
        if foreign_object: raise ValueError('all schema relations and functions must be owned by the restricted schema owner')
        for name in identities:
            role=db.execute('SELECT * FROM pg_roles WHERE rolname=%s',(name,)).fetchone()
            if (not role or role['rolsuper'] or role['rolcreaterole'] or role['rolcreatedb']
                or role['rolreplication'] or role['rolbypassrls'] or role['rolinherit']
                or not role['rolcanlogin'] or name==owner['owner']):
                raise ValueError('runtime identity must be restricted LOGIN NOINHERIT')
            if db.execute('SELECT 1 FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles WHERE rolname=%s)',(name,)).fetchone():
                raise ValueError('runtime role must have no role memberships')
        # Disposable schema only: discover *all* old ACL grantees, including
        # column grants. Otherwise a removed worker could retain authority.
        previous=db.execute('''WITH acl AS (
          SELECT n.nspacl AS rights FROM pg_namespace n WHERE n.nspname=%s
          UNION ALL SELECT c.relacl FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s
          UNION ALL SELECT a.attacl FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s
          UNION ALL SELECT p.proacl FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname=%s)
          SELECT DISTINCT r.rolname FROM acl CROSS JOIN LATERAL aclexplode(acl.rights) x
          JOIN pg_roles r ON r.oid=x.grantee WHERE r.rolname<>%s''',
          (schema,schema,schema,schema,owner['owner'])).fetchall()
        all_targets=set(identities)|{r['rolname'] for r in previous}
        S=sql.Identifier(schema);C=sql.Identifier(coordinator_role);V=sql.Identifier(verifier_role)
        targets=sql.SQL(', ').join([sql.SQL('PUBLIC')]+[sql.Identifier(name) for name in sorted(all_targets)])
        db.execute(sql.SQL('REVOKE ALL ON SCHEMA {} FROM {}').format(S,targets))
        db.execute(sql.SQL('REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}').format(S,targets))
        # Table-level REVOKE does not remove pre-existing column grants.
        columns=db.execute('''SELECT table_name,column_name FROM information_schema.columns
                              WHERE table_schema=%s''',(schema,)).fetchall()
        for col in columns:
            db.execute(sql.SQL('REVOKE ALL ({}) ON TABLE {}.{} FROM {}').format(
                sql.Identifier(col['column_name']),S,sql.Identifier(col['table_name']),targets))
        db.execute(sql.SQL('REVOKE ALL ON ALL SEQUENCES IN SCHEMA {} FROM {}').format(S,targets))
        db.execute(sql.SQL('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA {} FROM {}').format(S,targets))
        db.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(S,sql.SQL(', ').join(sql.Identifier(name) for name in identities)))
        db.execute(sql.SQL('GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}').format(S,C))
        db.execute(sql.SQL('GRANT SELECT ON TABLE {}.containment_boundaries TO {}').format(S,V))
        db.execute(sql.SQL('GRANT EXECUTE ON FUNCTION {}.mock_coordinator_create(jsonb), {}.mock_coordinator_revoke(text), {}.mock_coordinator_release_execution(text) TO {}').format(S,S,S,C))
        for worker_role in workers:
            W=sql.Identifier(worker_role)
            db.execute(sql.SQL('GRANT EXECUTE ON FUNCTION {}.mock_worker_claim(text,integer,text), {}.mock_worker_start(text,bigint) TO {}').format(S,S,W))
            # Offline identity binding: immutable to every runtime role.
            db.execute(sql.SQL('INSERT INTO {}.worker_principals(role_oid,role_name,worker_id) SELECT oid,rolname,%s FROM pg_roles WHERE rolname=%s ON CONFLICT(role_oid) DO NOTHING').format(S),
                ('mock-worker-'+__import__('hashlib').sha256(worker_role.encode()).hexdigest()[:16],worker_role))
        if approver_role:
            db.execute(sql.SQL('GRANT EXECUTE ON FUNCTION {}.mock_approval_issue(text,integer) TO {}').format(S,sql.Identifier(approver_role)))
        # Termination attestation stays disabled until exact-environment
        # verification and no-reentry are implemented by an independent broker.

from ..services import RestrictedService

class MockVerifier(RestrictedService):
    """Fail-closed placeholder: path-only cgroup checks are not sufficient."""
    allowed_functions=()
    def verify_and_record(self, lease_id):
        with self._connection():
            raise ContainmentError('TRUSTED_TERMINATION_VERIFIER_NOT_IMPLEMENTED')
