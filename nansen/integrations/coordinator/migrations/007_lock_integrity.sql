-- Keep the fencing counter durable; deleting an account row would reset it.
CREATE OR REPLACE FUNCTION guard_account_lock_fence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP='DELETE' THEN
    RAISE EXCEPTION 'account lock rows cannot be deleted';
  END IF;
  IF NEW.fencing_token < OLD.fencing_token THEN
    RAISE EXCEPTION 'fencing token cannot decrease';
  END IF;
  IF OLD.lease_id IS NOT DISTINCT FROM NEW.lease_id AND NEW.fencing_token IS DISTINCT FROM OLD.fencing_token THEN
    RAISE EXCEPTION 'fence cannot change without a new lease';
  END IF;
  IF NEW.lease_id IS NOT NULL AND NEW.lease_id IS DISTINCT FROM OLD.lease_id AND NEW.fencing_token <> OLD.fencing_token + 1 THEN
    RAISE EXCEPTION 'new lease must increment fence exactly once';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS guard_account_lock_fence ON account_locks;
CREATE TRIGGER guard_account_lock_fence BEFORE UPDATE OR DELETE ON account_locks
FOR EACH ROW EXECUTE FUNCTION guard_account_lock_fence();
