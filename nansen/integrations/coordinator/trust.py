"""Explicit MOCK trust; keys and fixture approvals are not production identity."""
import hashlib
import hmac
import re
from .contracts import Claim, SignedMessage, canonical

class MockAuthenticator:
    def __init__(self, keys: dict[str, bytes]):
        if not keys or any(not k.startswith('mock-worker-') or len(v) < 32 for k,v in keys.items()):
            raise ValueError('mock workers require explicit test keys of at least 32 bytes')
        self._keys = dict(keys)
    def knows(self, worker_id):
        return worker_id in self._keys
    def sign_claim(self, worker_id, action_id, nonce):
        data = {'worker_id': worker_id, 'action_id': action_id, 'nonce': nonce}
        sig = hmac.new(self._keys[worker_id], canonical(data), hashlib.sha256).hexdigest()
        return Claim(**data, signature=sig)
    def verify_claim(self, claim):
        key = self._keys.get(claim.worker_id)
        if key is None: return False
        expected = hmac.new(key, canonical(claim.model_dump(exclude={'signature'})), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, claim.signature)
    def sign(self, **data):
        key = self._keys[data['worker_id']]
        sig = hmac.new(key, canonical(data), hashlib.sha256).hexdigest()
        return SignedMessage(**data, signature=sig)
    def verify(self, message):
        key = self._keys.get(message.worker_id)
        if key is None:
            return False
        expected = hmac.new(key, canonical(message.model_dump(mode='json', exclude={'signature'})), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, message.signature)

class MockEvidenceVerifier:
    """Only a test identity and strict fixture observation can pass; never live evidence."""
    def verify(self, action, message):
        p = message.payload
        if set(p) != {'origin','state','code','browser_action_id','browser_operation','browser_command_digest','observation'}:
            return False
        if not isinstance(p.get('code'), str) or not re.fullmatch(r'[A-Z_]{1,80}', p['code']):
            return False
        if p.get('origin') != 'MOCK' or action['provider'] != 'MOCK_MY_ASSIST':
            return False
        if p.get('state') not in ('SUCCEEDED','FAILED_SAFE','OUTCOME_UNKNOWN','AWAITING_STUDENT'):
            return False
        if p.get('browser_action_id') != action['action_id'] or p.get('browser_operation') != action['operation']:
            return False
        if p.get('browser_command_digest') != hashlib.sha256(canonical(action['command_json'])).hexdigest():
            return False
        obs = p.get('observation')
        if obs is None: return True
        pages = {'mock.account.dashboard','mock.course.search','mock.application.form',
                 'mock.documents.inventory','mock.checkout','mock.submission.confirmation'}
        safe = {'None','MOCK-CS-01','MOCK-CS-02','synthetic-name-present','name-empty',
                'certificate-present','certificate-absent','EUR 75.00','simulated-combined-finalisation',
                'BSc','MSc','Winter 2027/28','MOCK-RECEIPT-0001'}
        return (isinstance(obs, dict) and set(obs) == {'origin','page_key','signals'}
                and obs.get('origin') == 'MOCK' and obs.get('page_key') in pages
                and isinstance(obs.get('signals'), list) and len(obs['signals']) <= 10
                and all(isinstance(x,str) and x in safe for x in obs['signals']))

class TestApprovalValidator:
    __test__ = False
    def validate(self, conn, action, reference):
        if not reference: return False
        row = conn.execute('SELECT * FROM mock_approvals WHERE approval_ref=%s FOR UPDATE', (reference,)).fetchone()
        if not row: return False
        fields = ('action_id','command_digest','tenant_id','provider','account_id','operation','resource_id','policy_version')
        return (not row['revoked'] and all(row[k] == action[k] for k in fields)
                and conn.execute('SELECT %s > clock_timestamp() AS valid', (row['expires_at'],)).fetchone()['valid'])
