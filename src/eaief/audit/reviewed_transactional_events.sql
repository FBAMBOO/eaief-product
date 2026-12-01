-- Requires the W02 local PG authority. Apply once to an isolated, approved database.
BEGIN;
CREATE SCHEMA eaief_audit;
REVOKE ALL ON SCHEMA eaief_audit FROM PUBLIC;
CREATE ROLE eaief_audit_dispatch NOLOGIN NOBYPASSRLS NOSUPERUSER;
GRANT USAGE ON SCHEMA eaief_audit TO eaief_store_client, eaief_audit_dispatch;
CREATE TABLE eaief_audit.worker_tenant (
    login name PRIMARY KEY,
    tenant name NOT NULL
);
CREATE TABLE eaief_audit.marker (
    tenant name NOT NULL DEFAULT session_user,
    event_id text NOT NULL CHECK (length(event_id) > 0),
    source_key text NOT NULL,
    body jsonb NOT NULL,
    digest text NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (tenant,event_id),
    FOREIGN KEY (tenant,source_key) REFERENCES eaief_store.tenant_source(tenant,source_key)
);
CREATE TABLE eaief_audit.outbox (
    tenant name NOT NULL,
    event_id text NOT NULL,
    event_digest text NOT NULL,
    state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','unknown','acknowledged')),
    receipt_signature text,
    PRIMARY KEY(tenant,event_id),
    FOREIGN KEY(tenant,event_id) REFERENCES eaief_audit.marker(tenant,event_id),
    CHECK ((state='acknowledged') = (receipt_signature IS NOT NULL))
);
CREATE FUNCTION eaief_audit.enqueue() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    INSERT INTO eaief_audit.outbox(tenant,event_id,event_digest) VALUES(NEW.tenant,NEW.event_id,NEW.digest);
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION eaief_audit.enqueue() FROM PUBLIC;
CREATE TRIGGER enqueue_marker AFTER INSERT ON eaief_audit.marker
    FOR EACH ROW EXECUTE FUNCTION eaief_audit.enqueue();
ALTER TABLE eaief_audit.marker ENABLE ROW LEVEL SECURITY;
ALTER TABLE eaief_audit.marker FORCE ROW LEVEL SECURITY;
CREATE POLICY own_marker ON eaief_audit.marker TO eaief_store_client
    USING (tenant=session_user AND EXISTS (
        SELECT 1 FROM eaief_store.tenant_source s WHERE s.tenant=marker.tenant AND s.source_key=marker.source_key AND s.active
    ));
GRANT SELECT ON eaief_audit.marker TO eaief_store_client;
GRANT INSERT(event_id,source_key,body,digest) ON eaief_audit.marker TO eaief_store_client;
ALTER TABLE eaief_audit.worker_tenant ENABLE ROW LEVEL SECURITY;
ALTER TABLE eaief_audit.worker_tenant FORCE ROW LEVEL SECURITY;
CREATE POLICY own_assignment ON eaief_audit.worker_tenant FOR SELECT TO eaief_audit_dispatch USING(login=session_user);
GRANT SELECT ON eaief_audit.worker_tenant TO eaief_audit_dispatch;
ALTER TABLE eaief_audit.outbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE eaief_audit.outbox FORCE ROW LEVEL SECURITY;
CREATE POLICY assigned_outbox ON eaief_audit.outbox TO eaief_audit_dispatch
    USING (tenant=(SELECT tenant FROM eaief_audit.worker_tenant WHERE login=session_user));
-- The trigger owner needs to create an intent even when that dedicated owner cannot bypass RLS.
CREATE POLICY trigger_only ON eaief_audit.outbox FOR INSERT
    WITH CHECK (tenant=session_user);
CREATE POLICY source_witness ON eaief_audit.outbox FOR SELECT USING (tenant=session_user);
CREATE FUNCTION eaief_audit.has_intent(requested_id text, expected_digest text) RETURNS boolean
    LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS(SELECT 1 FROM eaief_audit.outbox
                  WHERE tenant=session_user AND event_id=requested_id AND event_digest=expected_digest);
$$;
REVOKE ALL ON FUNCTION eaief_audit.has_intent(text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eaief_audit.has_intent(text,text) TO eaief_store_client;
GRANT SELECT,UPDATE(state,receipt_signature) ON eaief_audit.outbox TO eaief_audit_dispatch;
CREATE FUNCTION eaief_audit.keep_acknowledgment() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.state='acknowledged' AND (NEW.state,NEW.receipt_signature) IS DISTINCT FROM
       (OLD.state,OLD.receipt_signature) THEN RAISE EXCEPTION 'Acknowledgment is terminal'; END IF;
    IF OLD.state='unknown' AND NEW.state='pending' THEN RAISE EXCEPTION 'Unknown effect cannot be reset'; END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER keep_terminal BEFORE UPDATE ON eaief_audit.outbox
    FOR EACH ROW EXECUTE FUNCTION eaief_audit.keep_acknowledgment();
COMMIT;
