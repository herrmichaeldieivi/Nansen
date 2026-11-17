-- Mock-only: strict leases fail closed until separately recorded termination evidence.
ALTER TABLE leases ADD COLUMN IF NOT EXISTS requires_containment BOOLEAN NOT NULL DEFAULT TRUE;
CREATE TABLE IF NOT EXISTS containment_boundaries (
  lease_id TEXT PRIMARY KEY REFERENCES leases(lease_id),
  boundary_id TEXT NOT NULL UNIQUE,
  state TEXT NOT NULL CHECK(state IN ('PREPARED','ACTIVE','TERMINATION_PENDING','EMPTY_VERIFIED')),
  boot_id TEXT NOT NULL,
  cgroup_path TEXT NOT NULL,
  cgroup_inode BIGINT NOT NULL,
  registered_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS termination_evidence (
  lease_id TEXT PRIMARY KEY REFERENCES containment_boundaries(lease_id),
  boundary_id TEXT NOT NULL,
  verifier_id TEXT NOT NULL,
  source TEXT NOT NULL,
  boot_id TEXT NOT NULL,
  cgroup_inode BIGINT NOT NULL,
  observed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE OR REPLACE FUNCTION execution_lock_release_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE must_verify BOOLEAN;
BEGIN
  IF OLD.lease_id IS NOT NULL AND NEW.lease_id IS DISTINCT FROM OLD.lease_id THEN
    SELECT requires_containment INTO must_verify FROM leases WHERE lease_id=OLD.lease_id;
    IF must_verify IS NULL THEN RAISE EXCEPTION 'unknown old execution lease'; END IF;
    IF must_verify AND NOT EXISTS (
      SELECT 1 FROM containment_boundaries b JOIN termination_evidence e
      ON e.lease_id=b.lease_id AND e.boundary_id=b.boundary_id AND e.boot_id=b.boot_id AND e.cgroup_inode=b.cgroup_inode
      WHERE b.lease_id=OLD.lease_id AND b.state='EMPTY_VERIFIED'
    ) THEN
      RAISE EXCEPTION 'termination evidence required before lease release' USING ERRCODE='23514';
    END IF;
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS execution_lock_release_guard ON account_locks;
CREATE TRIGGER execution_lock_release_guard BEFORE UPDATE ON account_locks
FOR EACH ROW EXECUTE FUNCTION execution_lock_release_guard();
