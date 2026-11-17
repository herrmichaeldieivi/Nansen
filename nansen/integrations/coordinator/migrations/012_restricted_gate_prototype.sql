-- MOCK ONLY. Fail-closed, database-owned mutation gate prototype.
-- The current Python Coordinator has NOT been ported to this API. No function
-- in this migration can reopen a blocked mutation gate. Human reconciliation
-- and a separately authenticated launcher/worker are not implemented.
ALTER TABLE account_locks ADD CONSTRAINT account_execution_state_valid
CHECK (execution_state IN ('IDLE','ACTIVE_EXECUTION','TERMINATION_PENDING',
 'QUARANTINED_UNKNOWN','RECONCILIATION_ONLY','CONFIRMED','NOT_PERFORMED','HUMAN_REVIEW'));

CREATE TABLE IF NOT EXISTS mutation_gates (
    tenant_id text NOT NULL,
    provider text NOT NULL CHECK (provider = 'MOCK_MY_ASSIST'),
    account_id text NOT NULL,
    gate_state text NOT NULL DEFAULT 'OPEN' CHECK (gate_state IN ('OPEN','BLOCKED')),
    blocked_action_id text REFERENCES actions(action_id),
    changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, provider, account_id),
    CHECK ((gate_state = 'OPEN' AND blocked_action_id IS NULL) OR
           (gate_state = 'BLOCKED' AND blocked_action_id IS NOT NULL))
);

-- An upgrade must not silently open gates for old writes. This deliberately
-- blocks even old confirmed writes until a separately designed review/rearm.
INSERT INTO mutation_gates(tenant_id,provider,account_id,gate_state,blocked_action_id)
SELECT DISTINCT ON (tenant_id,provider,account_id)
       tenant_id,provider,account_id,'BLOCKED',action_id
FROM actions WHERE operation_class <> 'READ_ONLY'
ORDER BY tenant_id,provider,account_id,created_at,action_id
ON CONFLICT (tenant_id,provider,account_id) DO NOTHING;

-- No code path, including the old Python claim, may issue a write lease when a
-- blocked gate belongs to a different action. Trigger runs as owner because
-- the runtime gets no UPDATE access to mutation_gates.
CREATE OR REPLACE FUNCTION mock_claim_gate_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path FROM CURRENT AS $$
DECLARE a actions%ROWTYPE; g mutation_gates%ROWTYPE;
BEGIN
    SELECT * INTO a FROM actions WHERE action_id=NEW.action_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'unknown action'; END IF;
    IF a.operation_class <> 'READ_ONLY' THEN
        SELECT * INTO g FROM mutation_gates
          WHERE tenant_id=a.tenant_id AND provider=a.provider AND account_id=a.account_id FOR UPDATE;
        IF NOT FOUND OR g.gate_state <> 'BLOCKED' OR g.blocked_action_id <> a.action_id THEN
            RAISE EXCEPTION 'MUTATION_GATE_BLOCKED_OR_UNRESERVED' USING ERRCODE='23514';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER mock_claim_gate_guard BEFORE INSERT ON leases FOR EACH ROW EXECUTE FUNCTION mock_claim_gate_guard();

-- Narrow creation, no client-selected operation class, provider or state.
CREATE OR REPLACE FUNCTION mock_db_create_action(
    p_action text, p_tenant text, p_account text, p_resource text,
    p_operation text, p_command jsonb, p_digest text, p_facts jsonb
) RETURNS text LANGUAGE plpgsql SECURITY DEFINER SET search_path FROM CURRENT AS $$
DECLARE cls text; st text; old actions%ROWTYPE;
BEGIN
    IF p_action !~ '^[A-Za-z0-9_-]{1,100}$' OR p_tenant !~ '^mock-[A-Za-z0-9_-]{1,50}$'
       OR p_account !~ '^mock-[A-Za-z0-9_-]{1,50}$' OR p_resource NOT IN ('MOCK-CS-01','MOCK-CS-02')
       OR p_digest !~ '^[a-f0-9]{64}$' OR jsonb_typeof(p_command) <> 'object'
       OR p_command->>'action_id' IS DISTINCT FROM p_action
       OR p_command->>'operation' IS DISTINCT FROM p_operation
       OR jsonb_typeof(p_facts) <> 'object' THEN
       RAISE EXCEPTION 'INVALID_MOCK_REQUEST';
    END IF;
    cls := CASE WHEN p_operation IN ('INSPECT_ACCOUNT','FIND_COURSES','INSPECT_FORM','INSPECT_DOCUMENTS','CHECKOUT','VERIFY_SUBMISSION') THEN 'READ_ONLY'
                WHEN p_operation IN ('SELECT_COURSE','FILL_FORM','UPLOAD_DOCUMENT','STUDENT_FINALISE') THEN 'NON_IDEMPOTENT_WRITE'
                ELSE NULL END;
    IF cls IS NULL THEN RAISE EXCEPTION 'UNKNOWN_OPERATION'; END IF;
    st := CASE WHEN cls='READ_ONLY' THEN 'APPROVED' ELSE 'APPROVAL_REQUIRED' END;
    INSERT INTO actions(action_id,tenant_id,provider,account_id,resource_id,operation,operation_class,
       command_json,command_digest,schema_version,policy_version,status,facts_json)
    VALUES(p_action,p_tenant,'MOCK_MY_ASSIST',p_account,p_resource,p_operation,cls,
       p_command,p_digest,'mock-command-1','mock-policy-1',st,p_facts)
    ON CONFLICT(action_id) DO NOTHING;
    IF NOT FOUND THEN
       SELECT * INTO old FROM actions WHERE action_id=p_action;
       IF old.tenant_id<>p_tenant OR old.account_id<>p_account OR old.resource_id<>p_resource
          OR old.operation<>p_operation OR old.command_digest<>p_digest
          OR old.command_json<>p_command OR old.facts_json<>p_facts THEN
          RAISE EXCEPTION 'IDEMPOTENCY_CONFLICT';
       END IF;
       RETURN old.status;
    END IF;
    INSERT INTO execution_events(action_id,event_type,previous_status,new_status,reason)
      VALUES(p_action,'execution.created',NULL,st,'database-owned mock creation');
    RETURN st;
END $$;

-- This function only reserves a lease. It does NOT activate a boundary or run a
-- worker. Write gates remain BLOCKED indefinitely: no rearm is provided.
CREATE OR REPLACE FUNCTION mock_db_claim_action(p_action text,p_worker text,p_lease text,p_ttl integer)
RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER SET search_path FROM CURRENT AS $$
DECLARE a actions%ROWTYPE; l account_locks%ROWTYPE; g mutation_gates%ROWTYPE; tok bigint;
BEGIN
    IF p_worker !~ '^mock-worker-[A-Za-z0-9_-]{1,40}$' OR p_lease !~ '^mock-lease-[a-f0-9]{32}$'
       OR p_ttl < 1 OR p_ttl > 300 THEN RAISE EXCEPTION 'INVALID_MOCK_LEASE'; END IF;
    SELECT * INTO a FROM actions WHERE action_id=p_action FOR UPDATE;
    IF NOT FOUND OR a.status<>'APPROVED' OR a.policy_version<>'mock-policy-1' THEN RAISE EXCEPTION 'NOT_CLAIMABLE'; END IF;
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
REVOKE ALL ON FUNCTION mock_db_create_action(text,text,text,text,text,jsonb,text,jsonb) FROM PUBLIC;
REVOKE ALL ON FUNCTION mock_db_claim_action(text,text,text,integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION mock_claim_gate_guard() FROM PUBLIC;
-- Explicitly put pg_temp last for all SECURITY DEFINER functions in this change.
DO $$ DECLARE s text := current_schema(); BEGIN
 EXECUTE format('ALTER FUNCTION %I.mock_claim_gate_guard() SET search_path = pg_catalog,%I,pg_temp',s,s);
 EXECUTE format('ALTER FUNCTION %I.mock_db_create_action(text,text,text,text,text,jsonb,text,jsonb) SET search_path = pg_catalog,%I,pg_temp',s,s);
 EXECUTE format('ALTER FUNCTION %I.mock_db_claim_action(text,text,text,integer) SET search_path = pg_catalog,%I,pg_temp',s,s);
END $$;
