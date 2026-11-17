-- SECURITY DEFINER must never resolve an attacker-controlled temp relation
-- before the owner's fixed schema. pg_temp must be explicitly last.
DO $$
BEGIN
  EXECUTE format('ALTER FUNCTION %I.accept_mock_termination(text) SET search_path = pg_catalog, %I, pg_temp', current_schema(), current_schema());
END $$;
