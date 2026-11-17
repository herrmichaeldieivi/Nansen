"""Distinct mock approval/worker DB identities. Never a live-provider service.

No worker can execute until a separately trusted launcher establishes a launch
attestation. Role checks detect common privilege drift; secure DB authentication
and separate OS process/secret isolation are deployment requirements.
"""
import secrets
from psycopg import connect,sql
from psycopg.rows import dict_row
from .restricted import PROTECTED

class RestrictedService:
    allowed_functions=()
    def __init__(self, dsn, schema, expected_role):
        if not expected_role: raise ValueError('explicit service role required')
        self.dsn,self.schema,self.expected_role=dsn,schema,expected_role

    def _connection(self):
        db=connect(self.dsn,row_factory=dict_row)
        try:
            r=db.execute('''SELECT session_user AS login,current_user AS role,r.*,
                pg_get_userbyid(n.nspowner) AS owner FROM pg_roles r CROSS JOIN pg_namespace n
                WHERE r.rolname=current_user AND n.nspname=%s''',(self.schema,)).fetchone()
            if (not r or r['login']!=self.expected_role or r['role']!=self.expected_role or r['role']==r['owner']
                or not r['rolcanlogin'] or any(r[x] for x in ('rolsuper','rolcreaterole','rolcreatedb','rolreplication','rolbypassrls','rolinherit'))):
                raise PermissionError('unexpected or privileged service identity')
            if db.execute('SELECT 1 FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles WHERE rolname=current_user)').fetchone():
                raise PermissionError('service role must not have role memberships')
            owner=db.execute('SELECT * FROM pg_roles WHERE rolname=%s',(r['owner'],)).fetchone()
            if (not owner or any(owner[x] for x in ('rolcanlogin','rolsuper','rolcreaterole','rolcreatedb','rolreplication','rolbypassrls','rolinherit'))
                or db.execute('SELECT 1 FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles WHERE rolname=%s)',(r['owner'],)).fetchone()):
                raise PermissionError('schema owner identity is not restricted')
            if db.execute('''SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE n.nspname=%s AND pg_get_userbyid(c.relowner)<>%s
                UNION ALL SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                WHERE n.nspname=%s AND pg_get_userbyid(p.proowner)<>%s LIMIT 1''',(self.schema,r['owner'],self.schema,r['owner'])).fetchone():
                raise PermissionError('schema object owner mismatch')
            if db.execute("SELECT has_schema_privilege(current_user,%s,'CREATE') AS allowed",(self.schema,)).fetchone()['allowed']:
                raise PermissionError('service cannot create schema objects')
            for table in PROTECTED:
                qualified=sql.Identifier(self.schema,table).as_string(db)
                for privilege in ('INSERT','UPDATE','DELETE','TRUNCATE'):
                    if db.execute('SELECT has_table_privilege(current_user,%s,%s) AS allowed',(qualified,privilege)).fetchone()['allowed']:
                        raise PermissionError('service has protected table write privileges')
                for privilege in ('INSERT','UPDATE'):
                    if db.execute('SELECT has_any_column_privilege(current_user,%s,%s) AS allowed',(qualified,privilege)).fetchone()['allowed']:
                        raise PermissionError('service has protected column write privileges')
            allowed={db.execute('SELECT to_regprocedure(%s)::oid AS oid',(sql.Identifier(self.schema).as_string(db)+'.'+sig,)).fetchone()['oid'] for sig in self.allowed_functions}
            actual_oids=db.execute('''SELECT p.oid FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                WHERE n.nspname=%s AND has_function_privilege(current_user,p.oid,'EXECUTE')''',(self.schema,)).fetchall()
            if any(x['oid'] not in allowed for x in actual_oids):
                raise PermissionError('unexpected service function authority')
            db.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(self.schema)))
            return db
        except BaseException:
            db.close();raise

class MockApprovalAuthority(RestrictedService):
    """Synthetic fixture only, not a student-controlled approval authority."""
    allowed_functions=('mock_approval_issue(text,integer)',)
    def approve(self,action_id,ttl=300):
        with self._connection() as db:
            return db.execute('SELECT mock_approval_issue(%s,%s) AS approval',(action_id,ttl)).fetchone()['approval']

class MockWorkerAuthority(RestrictedService):
    """Worker database login supplies the identity; caller provides no identity."""
    allowed_functions=('mock_worker_claim(text,integer,text)','mock_worker_start(text,bigint)')
    def claim(self,action_id,ttl=30,nonce=None):
        if nonce is None: nonce=secrets.token_hex(16)
        with self._connection() as db:
            return db.execute('SELECT * FROM mock_worker_claim(%s,%s,%s)',(action_id,ttl,nonce)).fetchone()
    def start(self,lease_id,fence):
        """Fails without a separately established trusted launch attestation."""
        with self._connection() as db:
            return db.execute('SELECT mock_worker_start(%s,%s) AS status',(lease_id,fence)).fetchone()['status']
