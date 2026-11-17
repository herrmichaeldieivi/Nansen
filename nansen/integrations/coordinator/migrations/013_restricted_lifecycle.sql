-- Mock-only incremental lifecycle. No trusted launcher or reconciliation
-- implementation is provided here: execution must fail closed without ACTIVE.
CREATE TABLE worker_principals (
    role_oid oid PRIMARY KEY,
    role_name name NOT NULL UNIQUE,
    worker_id text NOT NULL UNIQUE CHECK (worker_id ~ '^mock-worker-[a-f0-9]{16}$')
);

-- The complete, bounded request is validated in SQL and its digest is computed
-- in the database. No caller-supplied worker identity or digest is trusted.
CREATE FUNCTION mock_coordinator_create(p jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path FROM CURRENT AS $$
DECLARE cmd jsonb; op text; aid text; tenant text; account text; resource text;
        facts jsonb; dig text; interruption boolean; doc_hash constant text := '88eeab1ac113bb2e12e809d07ed77a520bcbc080061a8d68e7e0130b521eb01c';
BEGIN
  IF jsonb_typeof(p) IS DISTINCT FROM 'object' OR octet_length(p::text)>2048 OR
     (p - ARRAY['tenant_id','provider','account_id','resource_id','command','parent_action_id','amount','currency','document_ref','document_sha256']) <> '{}'::jsonb OR
     p->>'provider' IS DISTINCT FROM 'MOCK_MY_ASSIST' OR p->>'parent_action_id' IS NOT NULL THEN
     RAISE EXCEPTION 'INVALID_MOCK_REQUEST'; END IF;
  cmd:=p->'command'; tenant:=p->>'tenant_id'; account:=p->>'account_id'; resource:=p->>'resource_id';
  op:=cmd->>'operation'; aid:=cmd->>'action_id';
  IF jsonb_typeof(cmd) IS DISTINCT FROM 'object' OR
     (cmd - ARRAY['action_id','operation','course_ref','interrupt_after_effect']) <> '{}'::jsonb OR
     jsonb_typeof(cmd->'interrupt_after_effect') IS DISTINCT FROM 'boolean' OR
     tenant IS NULL OR tenant !~ '^mock-[A-Za-z0-9_-]{1,50}$' OR
     account IS NULL OR account !~ '^mock-[A-Za-z0-9_-]{1,50}$' OR
     resource IS NULL OR resource NOT IN ('MOCK-CS-01','MOCK-CS-02') OR
     aid IS NULL OR aid !~ '^[A-Za-z0-9_-]{1,64}$' OR op IS NULL OR
     op NOT IN ('INSPECT_ACCOUNT','FIND_COURSES','INSPECT_FORM','INSPECT_DOCUMENTS','CHECKOUT','VERIFY_SUBMISSION','SELECT_COURSE','FILL_FORM','UPLOAD_DOCUMENT','STUDENT_FINALISE') THEN
     RAISE EXCEPTION 'INVALID_MOCK_REQUEST'; END IF;
  interruption:=(cmd->>'interrupt_after_effect')::boolean;
  IF (op='SELECT_COURSE' AND cmd->>'course_ref' IS DISTINCT FROM resource) OR
     (op<>'SELECT_COURSE' AND cmd->>'course_ref' IS NOT NULL) OR
     (interruption AND op NOT IN ('SELECT_COURSE','FILL_FORM','UPLOAD_DOCUMENT','STUDENT_FINALISE')) THEN
     RAISE EXCEPTION 'INVALID_MOCK_COMMAND'; END IF;
  IF op='STUDENT_FINALISE' THEN
     IF jsonb_typeof(p->'amount') IS DISTINCT FROM 'string' OR p->>'amount' IS DISTINCT FROM '75.00' OR p->>'currency' IS DISTINCT FROM 'EUR' THEN RAISE EXCEPTION 'INVALID_MOCK_FACTS'; END IF;
  ELSIF p->>'amount' IS NOT NULL OR p->>'currency' IS NOT NULL THEN RAISE EXCEPTION 'INVALID_MOCK_FACTS'; END IF;
  IF op IN ('UPLOAD_DOCUMENT','STUDENT_FINALISE') THEN
     IF p->>'document_ref' IS DISTINCT FROM 'mock-certificate' OR p->>'document_sha256' IS DISTINCT FROM doc_hash THEN RAISE EXCEPTION 'INVALID_MOCK_FACTS'; END IF;
  ELSIF p->>'document_ref' IS NOT NULL OR p->>'document_sha256' IS NOT NULL THEN RAISE EXCEPTION 'INVALID_MOCK_FACTS'; END IF;
  facts:=jsonb_build_object('amount',p->'amount','currency',p->'currency','document_ref',p->'document_ref','document_sha256',p->'document_sha256');
  dig:=encode(sha256(convert_to(p::text,'UTF8')),'hex');
  RETURN mock_db_create_action(aid,tenant,account,resource,op,cmd,dig,facts);
END $$;

-- Mock approval service only; student approval is NOT implemented. The role is
-- separate from coordinator, worker and termination verifier.
CREATE FUNCTION mock_approval_issue(p_action text,p_ttl integer) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path FROM CURRENT AS $$
DECLARE a actions%ROWTYPE; ref text;
BEGIN
 IF p_ttl IS NULL OR p_ttl<1 OR p_ttl>3600 THEN RAISE EXCEPTION 'INVALID_APPROVAL_TTL'; END IF;
 SELECT * INTO a FROM actions WHERE action_id=p_action FOR UPDATE;
 IF NOT FOUND OR a.status<>'APPROVAL_REQUIRED' OR a.provider<>'MOCK_MY_ASSIST' OR a.operation_class='READ_ONLY' THEN RAISE EXCEPTION 'APPROVAL_NOT_REQUIRED'; END IF;
 ref:='mock-approval-'||replace(gen_random_uuid()::text,'-','');
 INSERT INTO mock_approvals(approval_ref,action_id,command_digest,tenant_id,provider,account_id,operation,resource_id,policy_version,approver,expires_at)
 VALUES(ref,a.action_id,a.command_digest,a.tenant_id,a.provider,a.account_id,a.operation,a.resource_id,a.policy_version,session_user,clock_timestamp()+make_interval(secs=>p_ttl));
 UPDATE actions SET approval_ref=ref,status='APPROVED' WHERE action_id=a.action_id;
 INSERT INTO execution_events(action_id,event_type,previous_status,new_status,reason)
 VALUES(a.action_id,'execution.approved','APPROVAL_REQUIRED','APPROVED','independent mock approval role');
 RETURN ref;
END $$;

-- A LOGIN maps to precisely one worker id in owner-provisioned worker_principals.
-- No caller supplies a worker identity, fence, or lease identifier to this API.
CREATE FUNCTION mock_worker_claim(p_action text,p_ttl integer) RETURNS TABLE(lease_id text,fencing_token bigint)
LANGUAGE plpgsql SECURITY DEFINER SET search_path FROM CURRENT AS $$
DECLARE wid text; lid text; f bigint;
BEGIN
 SELECT wp.worker_id INTO wid FROM worker_principals wp JOIN pg_catalog.pg_roles r ON r.oid=wp.role_oid WHERE r.rolname=session_user AND wp.role_name=session_user;
 IF wid IS NULL THEN RAISE EXCEPTION 'UNKNOWN_WORKER_IDENTITY' USING ERRCODE='42501'; END IF;
 lid:='mock-lease-'||replace(gen_random_uuid()::text,'-','');
 f:=mock_db_claim_action(p_action,wid,lid,p_ttl);
 RETURN QUERY SELECT lid,f;
END $$;

-- Request can only revoke, never supply evidence or release an execution slot.
CREATE FUNCTION mock_coordinator_revoke(p_lease text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path FROM CURRENT AS $$
DECLARE a actions%ROWTYPE; l account_locks%ROWTYPE; w leases%ROWTYPE; b containment_boundaries%ROWTYPE; next_status text;
BEGIN
 SELECT * INTO a FROM actions WHERE lease_id=p_lease FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'UNKNOWN_LEASE'; END IF;
 SELECT * INTO l FROM account_locks WHERE tenant_id=a.tenant_id AND provider=a.provider AND account_id=a.account_id FOR UPDATE;
 SELECT * INTO w FROM leases WHERE lease_id=p_lease FOR UPDATE;
 IF l.lease_id IS DISTINCT FROM p_lease OR w.lease_id IS NULL OR w.action_id IS DISTINCT FROM a.action_id
    OR l.fencing_token IS DISTINCT FROM w.fencing_token OR a.fencing_token IS DISTINCT FROM w.fencing_token
    OR w.status NOT IN ('ACTIVE','REVOKED') THEN RAISE EXCEPTION 'STALE_LEASE_OR_FENCE'; END IF;
 SELECT * INTO b FROM containment_boundaries WHERE lease_id=p_lease FOR UPDATE;
 IF b.state='EMPTY_VERIFIED' THEN RAISE EXCEPTION 'TERMINATION_ALREADY_VERIFIED'; END IF;
 IF w.status='REVOKED' THEN RETURN a.status; END IF;
 UPDATE leases SET status='REVOKED' WHERE lease_id=p_lease;
 IF b.state IN ('PREPARED','ACTIVE') THEN UPDATE containment_boundaries SET state='TERMINATION_PENDING' WHERE lease_id=p_lease; END IF;
 UPDATE account_locks SET execution_state='TERMINATION_PENDING' WHERE tenant_id=a.tenant_id AND provider=a.provider AND account_id=a.account_id;
 next_status:=CASE WHEN a.operation_class<>'READ_ONLY' AND a.effect_started_at IS NOT NULL THEN 'OUTCOME_UNKNOWN' ELSE a.status END;
 IF next_status<>a.status THEN UPDATE actions SET status=next_status WHERE action_id=a.action_id; END IF;
 INSERT INTO execution_events(action_id,event_type,previous_status,new_status,reason)
 VALUES(a.action_id,'execution.termination_requested',a.status,next_status,'coordinator revoked; no release');
 RETURN next_status;
END $$;

REVOKE ALL ON FUNCTION mock_coordinator_create(jsonb),mock_approval_issue(text,integer),mock_worker_claim(text,integer),mock_coordinator_revoke(text) FROM PUBLIC;
DO $$ DECLARE s text := current_schema(); BEGIN
 EXECUTE format('ALTER FUNCTION %I.mock_coordinator_create(jsonb) SET search_path = pg_catalog,%I,pg_temp',s,s);
 EXECUTE format('ALTER FUNCTION %I.mock_approval_issue(text,integer) SET search_path = pg_catalog,%I,pg_temp',s,s);
 EXECUTE format('ALTER FUNCTION %I.mock_worker_claim(text,integer) SET search_path = pg_catalog,%I,pg_temp',s,s);
 EXECUTE format('ALTER FUNCTION %I.mock_coordinator_revoke(text) SET search_path = pg_catalog,%I,pg_temp',s,s);
END $$;
