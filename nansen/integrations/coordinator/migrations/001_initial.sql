CREATE TABLE IF NOT EXISTS actions (
 action_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, provider TEXT NOT NULL CHECK(provider='MOCK_MY_ASSIST'),
 account_id TEXT NOT NULL, resource_id TEXT NOT NULL, operation TEXT NOT NULL,
 operation_class TEXT NOT NULL, command_json JSONB NOT NULL, command_digest TEXT NOT NULL,
 schema_version TEXT NOT NULL, policy_version TEXT NOT NULL, approval_ref TEXT,
 status TEXT NOT NULL, parent_action_id TEXT REFERENCES actions(action_id),
 attempt_number INTEGER NOT NULL DEFAULT 0, lease_id TEXT, worker_id TEXT, fencing_token BIGINT,
 created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(), effect_started_at TIMESTAMPTZ,
 completed_at TIMESTAMPTZ, last_error TEXT
);
CREATE INDEX IF NOT EXISTS actions_account_idx ON actions(tenant_id,provider,account_id,status);
CREATE TABLE IF NOT EXISTS execution_events (
 event_id BIGSERIAL PRIMARY KEY, action_id TEXT NOT NULL REFERENCES actions(action_id),
 event_type TEXT NOT NULL, previous_status TEXT, new_status TEXT NOT NULL,
 worker_id TEXT, fencing_token BIGINT, reason TEXT, occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS account_locks (
 tenant_id TEXT NOT NULL, provider TEXT NOT NULL, account_id TEXT NOT NULL,
 fencing_token BIGINT NOT NULL DEFAULT 0, lease_id TEXT, worker_id TEXT, expires_at TIMESTAMPTZ,
 PRIMARY KEY(tenant_id,provider,account_id)
);
CREATE TABLE IF NOT EXISTS leases (
 lease_id TEXT PRIMARY KEY, action_id TEXT NOT NULL REFERENCES actions(action_id),
 worker_id TEXT NOT NULL, fencing_token BIGINT NOT NULL, issued_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
 expires_at TIMESTAMPTZ NOT NULL, heartbeat_at TIMESTAMPTZ, status TEXT NOT NULL, last_sequence BIGINT NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS attempts (
 action_id TEXT NOT NULL REFERENCES actions(action_id), attempt_number INTEGER NOT NULL,
 lease_id TEXT NOT NULL REFERENCES leases(lease_id), worker_id TEXT NOT NULL, fencing_token BIGINT NOT NULL,
 effect_started_at TIMESTAMPTZ, ended_at TIMESTAMPTZ, result TEXT,
 PRIMARY KEY(action_id,attempt_number)
);
CREATE TABLE IF NOT EXISTS evidence (
 evidence_id TEXT PRIMARY KEY, action_id TEXT NOT NULL REFERENCES actions(action_id),
 lease_id TEXT NOT NULL REFERENCES leases(lease_id), sequence BIGINT NOT NULL,
 origin TEXT NOT NULL CHECK(origin='MOCK'), digest TEXT NOT NULL, observation JSONB,
 UNIQUE(lease_id,sequence)
);
CREATE TABLE IF NOT EXISTS mock_approvals (
 approval_ref TEXT PRIMARY KEY, action_id TEXT NOT NULL REFERENCES actions(action_id),
 command_digest TEXT NOT NULL, tenant_id TEXT NOT NULL, provider TEXT NOT NULL, account_id TEXT NOT NULL,
 operation TEXT NOT NULL, resource_id TEXT NOT NULL, policy_version TEXT NOT NULL,
 approver TEXT NOT NULL, expires_at TIMESTAMPTZ NOT NULL, revoked BOOLEAN NOT NULL DEFAULT FALSE
);
CREATE TABLE IF NOT EXISTS claim_nonces (
 worker_id TEXT NOT NULL, nonce TEXT NOT NULL, PRIMARY KEY(worker_id,nonce)
);
