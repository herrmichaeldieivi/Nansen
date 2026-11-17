-- Preserve the explicit policy-drift rejection while keeping claims DB-owned.
CREATE OR REPLACE FUNCTION mock_db_claim_action(p_action text,p_worker text,p_lease text,p_ttl integer)
RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER SET search_path FROM CURRENT AS $$
DECLARE a actions%ROWTYPE; l account_locks%ROWTYPE; g mutation_gates%ROWTYPE; tok bigint;
BEGIN
    IF p_worker !~ '^mock-worker-[A-Za-z0-9_-]{1,40}$' OR p_lease !~ '^mock-lease-[a-f0-9]{32}$'
       OR p_ttl < 1 OR p_ttl > 300 THEN RAISE EXCEPTION 'INVALID_MOCK_LEASE'; END IF;
    SELECT * INTO a FROM actions WHERE action_id=p_action FOR UPDATE;
    IF NOT FOUND OR a.status<>'APPROVED' THEN RAISE EXCEPTION 'NOT_CLAIMABLE'; END IF;
    IF a.policy_version<>'mock-policy-1' THEN RAISE EXCEPTION 'POLICY_CHANGED'; END IF;
    IF a.operation_class<>'READ_ONLY' AND NOT EXISTS (
      SELECT 1 FROM mock_approvals m WHERE m.approval_ref=a.approval_ref AND m.action_id=a.action_id
        AND m.command_digest=a.command_digest AND m.tenant_id=a.tenant_id AND m.provider=a.provider
        AND m.account_id=a.account_id AND m.operation=a.operation AND m.resource_id=a.resource_id
        AND m.policy_version=a.policy_version AND NOT m.revoked AND m.expires_at>clock_timestamp()
    ) THEN RAISE EXCEPTION 'APPROVAL_INVALID'; END IF;
    INSERT INTO mutation_gates(tenant_id,provider,account_id) VALUES(a.tenant_id,a.provider,a.account_id) ON CONFLICT DO NOTHING;
    SELECT * INTO g FROM mutation_gates WHERE tenant_id=a.tenant_id AND provider=a.provider AND account_id=a.account_id FOR UPDATE;
    IF a.operation_class<>'READ_ONLY' AND g.gate_state<>'OPEN' THEN
       RAISE EXCEPTION 'MUTATION_GATE_BLOCKED' USING ERRCODE='23514';
    END IF;
    INSERT INTO account_locks(tenant_id,provider,account_id) VALUES(a.tenant_id,a.provider,a.account_id) ON CONFLICT DO NOTHING;
    SELECT * INTO l FROM account_locks WHERE tenant_id=a.tenant_id AND provider=a.provider AND account_id=a.account_id FOR UPDATE;
    IF l.lease_id IS NOT NULL THEN RAISE EXCEPTION 'ACCOUNT_LOCKED'; END IF;
    tok:=l.fencing_token+1;
    IF a.operation_class<>'READ_ONLY' THEN
       UPDATE mutation_gates SET gate_state='BLOCKED',blocked_action_id=a.action_id,changed_at=clock_timestamp()
        WHERE tenant_id=a.tenant_id AND provider=a.provider AND account_id=a.account_id;
    END IF;
    UPDATE account_locks SET fencing_token=tok,lease_id=p_lease,worker_id=p_worker,
      execution_state='ACTIVE_EXECUTION',expires_at=clock_timestamp()+make_interval(secs=>p_ttl)
      WHERE tenant_id=a.tenant_id AND provider=a.provider AND account_id=a.account_id;
    INSERT INTO leases(lease_id,action_id,worker_id,fencing_token,expires_at,status,requires_containment)
      VALUES(p_lease,a.action_id,p_worker,tok,clock_timestamp()+make_interval(secs=>p_ttl),'ACTIVE',TRUE);
    UPDATE actions SET lease_id=p_lease,worker_id=p_worker,fencing_token=tok,attempt_number=attempt_number+1,status='LEASED'
      WHERE action_id=a.action_id;
    INSERT INTO attempts(action_id,attempt_number,lease_id,worker_id,fencing_token)
      VALUES(a.action_id,a.attempt_number+1,p_lease,p_worker,tok);
    INSERT INTO execution_events(action_id,event_type,previous_status,new_status,worker_id,fencing_token,reason)
      VALUES(a.action_id,'execution.leased','APPROVED','LEASED',p_worker,tok,'database-owned mock claim');
    RETURN tok;
END $$;

-- Functions are exposed explicitly by the offline provisioning tool only.
DO $$ DECLARE s text:=current_schema(); BEGIN
 EXECUTE format('ALTER FUNCTION %I.mock_db_claim_action(text,text,text,integer) SET search_path = pg_catalog,%I,pg_temp',s,s);
END $$;
