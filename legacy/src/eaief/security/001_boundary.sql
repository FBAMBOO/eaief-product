-- Local authenticated source sessions can observe their own permits, never issue them.
BEGIN;
CREATE SCHEMA eaief_security;
REVOKE ALL ON SCHEMA eaief_security FROM PUBLIC;
GRANT USAGE ON SCHEMA eaief_security TO eaief_store_client;
CREATE TABLE eaief_security.permit (
    tenant name NOT NULL,
    boundary text NOT NULL CHECK (boundary IN ('source','egress')),
    source_key text NOT NULL,
    item_id text NOT NULL,
    revision bigint NOT NULL CHECK (revision>0), epoch bigint NOT NULL CHECK (epoch>0),
    purpose text NOT NULL, fields text[] NOT NULL,
    enabled boolean NOT NULL, expires_at timestamptz NOT NULL,
    PRIMARY KEY (tenant,boundary),
    FOREIGN KEY (tenant,source_key) REFERENCES eaief_store.tenant_source(tenant,source_key)
);
CREATE TABLE eaief_security.intent (
    tenant name NOT NULL DEFAULT session_user, trace char(64) NOT NULL,
    binding char(64) NOT NULL, requested_epoch bigint,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant,trace)
);
CREATE TABLE eaief_security.decision (
    tenant name NOT NULL DEFAULT session_user, trace char(64) NOT NULL,
    phase text NOT NULL CHECK (phase IN ('source','egress','result')),
    disposition text NOT NULL CHECK (disposition IN ('allow','deny','sent','unknown')),
    authority_epoch bigint,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant,trace,phase),
    FOREIGN KEY (tenant,trace) REFERENCES eaief_security.intent(tenant,trace)
);
CREATE TABLE eaief_security.replay (
    tenant name NOT NULL DEFAULT session_user, trace char(64) NOT NULL,
    binding char(64) NOT NULL, disposition text NOT NULL CHECK(disposition IN ('duplicate','conflict')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY(tenant,trace) REFERENCES eaief_security.intent(tenant,trace)
);
ALTER TABLE eaief_security.permit ENABLE ROW LEVEL SECURITY;
ALTER TABLE eaief_security.permit FORCE ROW LEVEL SECURITY;
ALTER TABLE eaief_security.intent ENABLE ROW LEVEL SECURITY;
ALTER TABLE eaief_security.intent FORCE ROW LEVEL SECURITY;
ALTER TABLE eaief_security.decision ENABLE ROW LEVEL SECURITY;
ALTER TABLE eaief_security.decision FORCE ROW LEVEL SECURITY;
ALTER TABLE eaief_security.replay ENABLE ROW LEVEL SECURITY;
ALTER TABLE eaief_security.replay FORCE ROW LEVEL SECURITY;
CREATE POLICY own_permit ON eaief_security.permit FOR SELECT TO eaief_store_client USING(tenant=session_user);
CREATE POLICY own_intent ON eaief_security.intent TO eaief_store_client USING(tenant=session_user) WITH CHECK(tenant=session_user);
CREATE POLICY own_decision ON eaief_security.decision TO eaief_store_client USING(tenant=session_user) WITH CHECK(tenant=session_user);
CREATE POLICY own_replay ON eaief_security.replay TO eaief_store_client USING(tenant=session_user) WITH CHECK(tenant=session_user);
GRANT SELECT ON eaief_security.permit,eaief_security.intent,eaief_security.decision TO eaief_store_client;
GRANT INSERT(trace,binding,requested_epoch) ON eaief_security.intent TO eaief_store_client;
GRANT INSERT(trace,phase,disposition,authority_epoch) ON eaief_security.decision TO eaief_store_client;
GRANT INSERT(trace,binding,disposition) ON eaief_security.replay TO eaief_store_client;

-- Restrict the locking statement to the authenticated tenant; callers receive no grant-table UPDATE privilege.
CREATE FUNCTION eaief_security.current_rules()
RETURNS TABLE(boundary text, source_key text, item_id text, revision bigint, epoch bigint,
              purpose text, fields text[], enabled boolean, expires_at timestamptz)
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT p.boundary,p.source_key,p.item_id,p.revision,p.epoch,p.purpose,p.fields,
           (p.enabled AND s.active),p.expires_at
    FROM eaief_security.permit p JOIN eaief_store.tenant_source s USING(tenant,source_key)
    WHERE p.tenant=session_user ORDER BY p.boundary FOR SHARE OF p,s
$$;
REVOKE ALL ON FUNCTION eaief_security.current_rules() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eaief_security.current_rules() TO eaief_store_client;
COMMIT;
