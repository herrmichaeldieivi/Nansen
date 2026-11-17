-- Fix the registered fixture hash (real LF bytes) and restore the atomic
-- CREATED -> VALIDATED -> policy-routing audit history. Mock only.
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
    -- Creation, validation and routing happen atomically; these records make
    -- each logical state auditable without exposing an intermediate state.
    INSERT INTO execution_events(action_id,event_type,previous_status,new_status,reason) VALUES
      (p_action,'execution.created',NULL,'CREATED','database-owned mock creation'),
      (p_action,'execution.validated','CREATED','VALIDATED','bounded mock request validated'),
      (p_action,'execution.routed','VALIDATED',st,'database-owned mock policy routing');
    RETURN st;
END $$;

CREATE OR REPLACE FUNCTION mock_coordinator_create(p jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path FROM CURRENT AS $$
DECLARE cmd jsonb; op text; aid text; tenant text; account text; resource text;
        facts jsonb; dig text; interruption boolean; doc_hash constant text := '0db9afbdb69e0773553a05c5137911efd592a87139a32a81910d58fe84c06237';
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

DO $$ DECLARE s text:=current_schema(); BEGIN
 EXECUTE format('ALTER FUNCTION %I.mock_db_create_action(text,text,text,text,text,jsonb,text,jsonb) SET search_path = pg_catalog,%I,pg_temp',s,s);
 EXECUTE format('ALTER FUNCTION %I.mock_coordinator_create(jsonb) SET search_path = pg_catalog,%I,pg_temp',s,s);
END $$;
