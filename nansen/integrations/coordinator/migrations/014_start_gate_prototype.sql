-- Mock start barrier. These rows are not a trustworthy OS attestation: no
-- runtime role can insert them yet. Only offline test fixtures can create them.
-- A production launcher/broker and authenticated admission protocol are not
-- implemented, so this must not be used to execute a real job.
CREATE TABLE containment_launch_attestations (
 lease_id text PRIMARY KEY REFERENCES containment_boundaries(lease_id),
 boundary_id text NOT NULL UNIQUE,
 boot_id text NOT NULL,
 cgroup_path text NOT NULL,
 cgroup_inode bigint NOT NULL CHECK(cgroup_inode>0),
 pid_namespace_inode bigint NOT NULL CHECK(pid_namespace_inode>0),
 host_pid bigint NOT NULL CHECK(host_pid>0),
 process_start_ticks bigint NOT NULL CHECK(process_start_ticks>0),
 worker_id text NOT NULL,
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE FUNCTION mock_worker_start(p_lease text,p_fence bigint) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path FROM CURRENT AS $$
DECLARE wid text; a actions%ROWTYPE; l account_locks%ROWTYPE; w leases%ROWTYPE;
        b containment_boundaries%ROWTYPE; att containment_launch_attestations%ROWTYPE;
BEGIN
 SELECT wp.worker_id INTO wid FROM worker_principals wp JOIN pg_catalog.pg_roles r ON r.oid=wp.role_oid
   WHERE r.rolname=session_user AND wp.role_name=session_user;
 IF wid IS NULL THEN RAISE EXCEPTION 'UNKNOWN_WORKER_IDENTITY' USING ERRCODE='42501'; END IF;
 SELECT * INTO a FROM actions WHERE lease_id=p_lease FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'STALE_LEASE_OR_FENCE'; END IF;
 SELECT * INTO l FROM account_locks WHERE tenant_id=a.tenant_id AND provider=a.provider AND account_id=a.account_id FOR UPDATE;
 SELECT * INTO w FROM leases WHERE lease_id=p_lease FOR UPDATE;
 SELECT * INTO b FROM containment_boundaries WHERE lease_id=p_lease FOR UPDATE;
 SELECT * INTO att FROM containment_launch_attestations WHERE lease_id=p_lease;
 IF w.lease_id IS NULL OR l.lease_id IS DISTINCT FROM p_lease OR w.action_id IS DISTINCT FROM a.action_id
    OR a.worker_id IS DISTINCT FROM wid OR w.worker_id IS DISTINCT FROM wid OR l.worker_id IS DISTINCT FROM wid
    OR a.fencing_token IS DISTINCT FROM p_fence OR w.fencing_token IS DISTINCT FROM p_fence OR l.fencing_token IS DISTINCT FROM p_fence
    OR a.status<>'LEASED' OR w.status<>'ACTIVE' OR l.execution_state<>'ACTIVE_EXECUTION'
    OR w.expires_at<=clock_timestamp() OR l.expires_at IS NULL OR l.expires_at<=clock_timestamp()
 THEN RAISE EXCEPTION 'STALE_LEASE_OR_FENCE'; END IF;
 IF a.operation_class<>'READ_ONLY' AND NOT EXISTS (SELECT 1 FROM mutation_gates g WHERE g.tenant_id=a.tenant_id
   AND g.provider=a.provider AND g.account_id=a.account_id AND g.gate_state='BLOCKED' AND g.blocked_action_id=a.action_id)
 THEN RAISE EXCEPTION 'MUTATION_GATE_INVALID'; END IF;
 IF b.state IS DISTINCT FROM 'ACTIVE' OR att.lease_id IS NULL OR att.worker_id IS DISTINCT FROM wid
    OR att.boundary_id IS DISTINCT FROM b.boundary_id OR att.boot_id IS DISTINCT FROM b.boot_id
    OR att.cgroup_path IS DISTINCT FROM b.cgroup_path OR att.cgroup_inode IS DISTINCT FROM b.cgroup_inode
 THEN RAISE EXCEPTION 'TRUSTED_LAUNCH_REQUIRED'; END IF;
 IF a.policy_version<>'mock-policy-1' OR (a.operation_class<>'READ_ONLY' AND NOT EXISTS (
    SELECT 1 FROM mock_approvals m WHERE m.approval_ref=a.approval_ref AND m.action_id=a.action_id
       AND m.command_digest=a.command_digest AND m.tenant_id=a.tenant_id AND m.provider=a.provider
       AND m.account_id=a.account_id AND m.operation=a.operation AND m.resource_id=a.resource_id
       AND m.policy_version=a.policy_version AND NOT m.revoked AND m.expires_at>clock_timestamp()))
 THEN RAISE EXCEPTION 'APPROVAL_OR_POLICY_INVALID'; END IF;
 UPDATE actions SET status='EXECUTING',effect_started_at=CASE WHEN operation_class<>'READ_ONLY' THEN clock_timestamp() ELSE NULL END WHERE action_id=a.action_id;
 UPDATE attempts SET effect_started_at=CASE WHEN a.operation_class<>'READ_ONLY' THEN clock_timestamp() ELSE NULL END WHERE lease_id=p_lease;
 INSERT INTO execution_events(action_id,event_type,previous_status,new_status,worker_id,fencing_token,reason)
 VALUES(a.action_id,'execution.started','LEASED','EXECUTING',wid,p_fence,'database-checked mock start barrier');
 RETURN 'EXECUTING';
END $$;
REVOKE ALL ON FUNCTION mock_worker_start(text,bigint) FROM PUBLIC;
DO $$ DECLARE s text:=current_schema(); BEGIN
 EXECUTE format('ALTER FUNCTION %I.mock_worker_start(text,bigint) SET search_path = pg_catalog,%I,pg_temp',s,s);
END $$;
