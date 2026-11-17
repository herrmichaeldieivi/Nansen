CREATE TABLE IF NOT EXISTS pending_results (
 lease_id TEXT PRIMARY KEY REFERENCES leases(lease_id),
 action_id TEXT NOT NULL REFERENCES actions(action_id),
 signed_message JSONB NOT NULL,
 received_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
