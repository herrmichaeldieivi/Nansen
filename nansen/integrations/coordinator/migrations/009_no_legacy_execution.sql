-- Existing active legacy leases cannot be silently converted: operator must
-- investigate and close them before applying this migration.
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM account_locks l JOIN leases w ON w.lease_id=l.lease_id
             WHERE w.requires_containment=FALSE) THEN
    RAISE EXCEPTION 'active legacy mock lease requires manual investigation before migration';
  END IF;
END $$;
CREATE OR REPLACE FUNCTION require_containment_on_new_lease() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.requires_containment IS NOT TRUE THEN
    RAISE EXCEPTION 'all execution leases require containment';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS require_containment_on_new_lease ON leases;
CREATE TRIGGER require_containment_on_new_lease BEFORE INSERT ON leases
FOR EACH ROW EXECUTE FUNCTION require_containment_on_new_lease();
