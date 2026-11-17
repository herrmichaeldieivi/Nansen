-- Mock-only constrained execution-slot release. This does not verify the OS
-- boundary; it consumes separately recorded verifier evidence. No verifier is
-- yet enabled in the runtime, so ordinary jobs remain fail-closed.
CREATE FUNCTION mock_coordinator_release_execution(p_lease text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path FROM CURRENT AS $$
DECLARE a actions%ROWTYPE; l account_locks%ROWTYPE; w leases%ROWTYPE; proof boolean; next_status text; gate mutation_gates%ROWTYPE;
BEGIN
 SELECT * INTO a FROM actions WHERE lease_id=p_lease FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'UNKNOWN_LEASE'; END IF;
 SELECT * INTO gate FROM mutation_gates WHERE tenant_id=a.tenant_id AND provider=a.provider AND account_id=a.account_id FOR UPDATE;
 SELECT * INTO l FROM account_locks WHERE tenant_id=a.tenant_id AND provider=a.provider AND account_id=a.account_id FOR UPDATE;
 SELECT * INTO w FROM leases WHERE lease_id=p_lease FOR UPDATE;
 SELECT EXISTS(SELECT 1 FROM containment_boundaries b JOIN termination_evidence e
    ON e.lease_id=b.lease_id AND e.boundary_id=b.boundary_id AND e.boot_id=b.boot_id AND e.cgroup_inode=b.cgroup_inode
    WHERE b.lease_id=p_lease AND b.state='EMPTY_VERIFIED') INTO proof;
 IF NOT proof THEN RAISE EXCEPTION 'TERMINATION_EVIDENCE_REQUIRED' USING ERRCODE='23514'; END IF;
 IF w.action_id IS DISTINCT FROM a.action_id THEN RAISE EXCEPTION 'STALE_LEASE_OR_FENCE'; END IF;
 IF w.status='EXPIRED' THEN RETURN 'ALREADY_RELEASED'; END IF;
 IF w.status<>'REVOKED' OR l.lease_id IS DISTINCT FROM p_lease OR
    a.fencing_token IS DISTINCT FROM w.fencing_token OR l.fencing_token IS DISTINCT FROM w.fencing_token
 THEN RAISE EXCEPTION 'STALE_LEASE_OR_FENCE'; END IF;
 IF a.operation_class<>'READ_ONLY' AND (gate.gate_state IS DISTINCT FROM 'BLOCKED' OR gate.blocked_action_id IS DISTINCT FROM a.action_id)
 THEN RAISE EXCEPTION 'MUTATION_GATE_INVALID'; END IF;
 IF a.operation_class<>'READ_ONLY' AND a.effect_started_at IS NOT NULL THEN
   next_status:='OUTCOME_UNKNOWN';
 ELSIF a.operation_class<>'READ_ONLY' THEN
   -- Do not silently extend an approval after a pre-effect expiration.
   next_status:='APPROVAL_REQUIRED';
   UPDATE mock_approvals SET revoked=TRUE WHERE approval_ref=a.approval_ref;
   UPDATE actions SET approval_ref=NULL WHERE action_id=a.action_id;
 ELSE next_status:='APPROVED'; END IF;
 IF a.status NOT IN ('LEASED','EXECUTING','OUTCOME_UNKNOWN') THEN RAISE EXCEPTION 'INVALID_ACTION_STATE'; END IF;
 UPDATE actions SET status=next_status WHERE action_id=a.action_id;
 UPDATE leases SET status='EXPIRED' WHERE lease_id=p_lease;
 UPDATE attempts SET ended_at=clock_timestamp(),result=next_status WHERE lease_id=p_lease;
 UPDATE account_locks SET lease_id=NULL,worker_id=NULL,expires_at=NULL,
   execution_state=CASE WHEN gate.gate_state='BLOCKED' THEN 'QUARANTINED_UNKNOWN' ELSE 'IDLE' END
   WHERE tenant_id=a.tenant_id AND provider=a.provider AND account_id=a.account_id;
 INSERT INTO execution_events(action_id,event_type,previous_status,new_status,reason)
  VALUES(a.action_id,'execution.slot_released',a.status,next_status,'termination evidence consumed; mutation gate unchanged');
 RETURN next_status;
END $$;
REVOKE ALL ON FUNCTION mock_coordinator_release_execution(text) FROM PUBLIC;
DO $$ DECLARE s text:=current_schema(); BEGIN
 EXECUTE format('ALTER FUNCTION %I.mock_coordinator_release_execution(text) SET search_path = pg_catalog,%I,pg_temp',s,s);
END $$;
