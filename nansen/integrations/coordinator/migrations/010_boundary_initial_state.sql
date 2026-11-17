-- A coordinator may only register a prepared boundary, not insert one already
-- active or verified. This does not authenticate that the intended worker was
-- launched inside it; that requires a separate trusted launcher.
CREATE OR REPLACE FUNCTION guard_boundary_initial_state() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.state <> 'PREPARED' THEN
    RAISE EXCEPTION 'boundary must start PREPARED';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_boundary_initial_state ON containment_boundaries;
CREATE TRIGGER guard_boundary_initial_state BEFORE INSERT ON containment_boundaries
FOR EACH ROW EXECUTE FUNCTION guard_boundary_initial_state();
