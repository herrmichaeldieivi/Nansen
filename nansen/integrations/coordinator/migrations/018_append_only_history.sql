-- Offline owner can still administer the schema, but runtime code cannot
-- rewrite or truncate recorded events and evidence through ordinary SQL.
CREATE FUNCTION mock_deny_history_rewrite() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
 RAISE EXCEPTION 'MOCK_HISTORY_APPEND_ONLY' USING ERRCODE='23514';
END $$;
CREATE TRIGGER execution_events_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON execution_events
 FOR EACH STATEMENT EXECUTE FUNCTION mock_deny_history_rewrite();
CREATE TRIGGER evidence_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON evidence
 FOR EACH STATEMENT EXECUTE FUNCTION mock_deny_history_rewrite();
CREATE TRIGGER termination_evidence_no_truncate BEFORE TRUNCATE ON termination_evidence
 FOR EACH STATEMENT EXECUTE FUNCTION mock_deny_history_rewrite();
REVOKE ALL ON FUNCTION mock_deny_history_rewrite() FROM PUBLIC;
