"""Partial MOCK durable revocation discovery; NOT a termination service.

This process carries no verifier credentials. It discovers expired/revoked work
from PostgreSQL and requests revocation. No worker is killed or verified here;
there is no trusted broker/IPC yet, so every discovered lease remains held.
Do not use for a live provider or to infer that a worker has stopped.
"""
class MockDurableWatchdog:
    def __init__(self,coordinator):
        self.co=coordinator

    def run_once(self):
        """One durable pass; DB errors propagate and no proof is fabricated."""
        with self.co._connection() as db:
            rows=db.execute('''SELECT l.lease_id,w.status,w.expires_at<=clock_timestamp() AS expired
              FROM account_locks l JOIN leases w ON w.lease_id=l.lease_id
              WHERE w.status='REVOKED' OR (w.status='ACTIVE' AND w.expires_at<=clock_timestamp())''').fetchall()
        result={}
        for row in rows:
            try:
                if row['status']=='ACTIVE': self.co.revoke(row['lease_id'])
                result[row['lease_id']]='HOLD_TERMINATION_SERVICE_NOT_IMPLEMENTED'
            except Exception:
                result[row['lease_id']]='HOLD_REVIEW'
        return result
