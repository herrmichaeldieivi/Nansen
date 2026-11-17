-- Mock worker identity is the DB login. A client nonce is not an identity and
-- is used only for replay detection. Unsuccessful claims roll back their nonce.
DROP FUNCTION mock_worker_claim(text,integer);
CREATE FUNCTION mock_worker_claim(p_action text,p_ttl integer,p_nonce text)
RETURNS TABLE(lease_id text,fencing_token bigint)
LANGUAGE plpgsql SECURITY DEFINER SET search_path FROM CURRENT AS $$
DECLARE wid text; lid text; f bigint; stored text;
BEGIN
 SELECT wp.worker_id INTO wid FROM worker_principals wp JOIN pg_catalog.pg_roles r ON r.oid=wp.role_oid
 WHERE r.rolname=session_user AND wp.role_name=session_user;
 IF wid IS NULL THEN RAISE EXCEPTION 'UNKNOWN_WORKER_IDENTITY' USING ERRCODE='42501'; END IF;
 IF p_nonce IS NULL OR p_nonce !~ '^[a-f0-9]{32,64}$' THEN RAISE EXCEPTION 'INVALID_CLAIM_NONCE'; END IF;
 INSERT INTO claim_nonces(worker_id,nonce) VALUES(wid,p_nonce) ON CONFLICT DO NOTHING RETURNING nonce INTO stored;
 IF stored IS NULL THEN RAISE EXCEPTION 'CLAIM_REPLAY'; END IF;
 lid:='mock-lease-'||replace(gen_random_uuid()::text,'-','');
 f:=mock_db_claim_action(p_action,wid,lid,p_ttl);
 RETURN QUERY SELECT lid,f;
END $$;
REVOKE ALL ON FUNCTION mock_worker_claim(text,integer,text) FROM PUBLIC;
DO $$ DECLARE s text:=current_schema(); BEGIN
 EXECUTE format('ALTER FUNCTION %I.mock_worker_claim(text,integer,text) SET search_path = pg_catalog,%I,pg_temp',s,s);
END $$;
