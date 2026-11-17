-- Mock DB-role boundary: only the schema owner (via the SECURITY DEFINER
-- function) may promote a boundary to EMPTY_VERIFIED. OS verification remains
-- the responsibility of the separately trusted verifier process.
CREATE OR REPLACE FUNCTION guard_boundary_transition() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE schema_owner TEXT;
BEGIN
  IF NEW.lease_id IS DISTINCT FROM OLD.lease_id OR NEW.boundary_id IS DISTINCT FROM OLD.boundary_id
     OR NEW.boot_id IS DISTINCT FROM OLD.boot_id OR NEW.cgroup_path IS DISTINCT FROM OLD.cgroup_path
     OR NEW.cgroup_inode IS DISTINCT FROM OLD.cgroup_inode THEN
    RAISE EXCEPTION 'containment identity is immutable';
  END IF;
  IF NEW.state IS DISTINCT FROM OLD.state AND NOT (
     (OLD.state='PREPARED' AND NEW.state IN ('ACTIVE','TERMINATION_PENDING')) OR
     (OLD.state='ACTIVE' AND NEW.state='TERMINATION_PENDING') OR
     (OLD.state='TERMINATION_PENDING' AND NEW.state='EMPTY_VERIFIED')
  ) THEN RAISE EXCEPTION 'invalid containment state transition'; END IF;
  SELECT pg_get_userbyid(nspowner) INTO schema_owner FROM pg_catalog.pg_namespace WHERE nspname=TG_TABLE_SCHEMA;
  IF NEW.state='EMPTY_VERIFIED' AND OLD.state<>'EMPTY_VERIFIED' AND current_user<>schema_owner THEN
    RAISE EXCEPTION 'independent verifier authority required' USING ERRCODE='42501';
  END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION accept_mock_termination(p_lease TEXT) RETURNS TEXT
LANGUAGE plpgsql SECURITY DEFINER SET search_path FROM CURRENT AS $$
DECLARE b containment_boundaries%ROWTYPE;
BEGIN
  SELECT * INTO b FROM containment_boundaries WHERE lease_id=p_lease FOR UPDATE;
  IF NOT FOUND OR b.state <> 'TERMINATION_PENDING' THEN
    RAISE EXCEPTION 'termination not pending';
  END IF;
  INSERT INTO termination_evidence(lease_id,boundary_id,verifier_id,source,boot_id,cgroup_inode)
  VALUES(b.lease_id,b.boundary_id,session_user,'cgroup.events:populated=0',b.boot_id,b.cgroup_inode);
  UPDATE containment_boundaries SET state='EMPTY_VERIFIED' WHERE lease_id=p_lease;
  RETURN b.boundary_id;
END $$;
REVOKE ALL ON FUNCTION accept_mock_termination(TEXT) FROM PUBLIC;
