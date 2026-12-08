ALTER TABLE pg02.auth_sessions
    ADD COLUMN token_hash TEXT CHECK (token_hash ~ '^[0-9a-f]{64}$');

CREATE UNIQUE INDEX auth_sessions_token_hash_unique
    ON pg02.auth_sessions (token_hash) WHERE token_hash IS NOT NULL;

-- Existing session identifiers cannot be exchanged for a bearer credential.
CREATE OR REPLACE FUNCTION pg02.lookup_session(sid TEXT) RETURNS JSONB LANGUAGE sql SECURITY DEFINER
 SET search_path=pg_catalog AS $$
 SELECT (to_jsonb(s) - 'token_hash')||jsonb_build_object('display_name',p.display_name,'kind',p.kind,
 'principal_status',p.status,'credential_revoked',c.revoked,'user_status',u.status)
 FROM pg02.auth_sessions s JOIN pg02.principals p ON p.principal_id=s.principal_id AND p.owner_uuid=s.owner_uuid
 JOIN pg02.credentials c ON c.credential_id=s.credential_id AND c.owner_uuid=s.owner_uuid AND c.principal_id=s.principal_id
 JOIN core.users u ON u.id=s.owner_uuid AND u.public_id=s.user_id
 WHERE s.token_hash=$1; $$;
