-- Application-level immutability; privileged table owners can still alter triggers.
CREATE OR REPLACE FUNCTION guard_lease_containment_flag() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.requires_containment IS DISTINCT FROM OLD.requires_containment THEN
    RAISE EXCEPTION 'containment requirement cannot be changed';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_lease_containment_flag ON leases;
CREATE TRIGGER guard_lease_containment_flag BEFORE UPDATE ON leases
FOR EACH ROW EXECUTE FUNCTION guard_lease_containment_flag();

CREATE OR REPLACE FUNCTION guard_termination_evidence_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'termination evidence is append only';
END $$;
DROP TRIGGER IF EXISTS guard_termination_evidence_append_only ON termination_evidence;
CREATE TRIGGER guard_termination_evidence_append_only BEFORE UPDATE OR DELETE ON termination_evidence
FOR EACH ROW EXECUTE FUNCTION guard_termination_evidence_append_only();

CREATE OR REPLACE FUNCTION guard_boundary_transition() RETURNS trigger LANGUAGE plpgsql AS $$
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
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_boundary_transition ON containment_boundaries;
CREATE TRIGGER guard_boundary_transition BEFORE UPDATE ON containment_boundaries
FOR EACH ROW EXECUTE FUNCTION guard_boundary_transition();
