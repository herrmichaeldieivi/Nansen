"""Restricted mock coordinator; no direct protected-table writes or live mode.

Only creation, observation and revocation are ported. Worker launch, result,
termination recovery and reconciliation are NOT implemented here.
"""
from .restricted import RestrictedCoordinator

class Rejected(Exception):
    pass

class Coordinator:
    def __init__(self, dsn, authenticator=None, *, schema='nansen_mock_execution',
                 mode='mock', lease_seconds=30, approval_validator=None, evidence_verifier=None,
                 migrate_on_startup=False, expected_role=None):
        if mode!='mock': raise ValueError('production mode disabled')
        if migrate_on_startup: raise ValueError('runtime migrations disabled; use migrate_offline')
        if not expected_role: raise PermissionError('explicit restricted coordinator identity required')
        self._api=RestrictedCoordinator(dsn,schema,expected_role)
        self.dsn,self.schema,self.expected_role=dsn,schema,expected_role

    def _connection(self): return self._api._connection()
    def startup(self): return self._api.startup()
    def migrate(self): raise RuntimeError('runtime migrations disabled; use restricted.migrate_offline')
    def create(self,request): return self._api.create(request)
    def revoke(self,lease_id): return self._api.revoke(lease_id)
    def release_execution(self,lease_id): return self._api.release_execution(lease_id)
    def get(self,action_id):
        with self._connection() as db:
            return db.execute('SELECT * FROM actions WHERE action_id=%s',(action_id,)).fetchone()
    def events(self,action_id):
        with self._connection() as db:
            return db.execute('SELECT * FROM execution_events WHERE action_id=%s ORDER BY event_id',(action_id,)).fetchall()
