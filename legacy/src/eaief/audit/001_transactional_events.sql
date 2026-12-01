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

-- BEGIN MARKER RETENTION MIGRATION
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='eaief_audit_retention') THEN
        CREATE ROLE eaief_audit_retention NOLOGIN NOSUPERUSER NOBYPASSRLS;
    ELSIF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='eaief_audit_retention'
                  AND (rolcanlogin OR rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication)) THEN
        RAISE EXCEPTION 'Existing audit retention role has incompatible privileges';
    END IF;
END $$;
GRANT USAGE ON SCHEMA eaief_audit TO eaief_audit_retention;

CREATE TABLE eaief_audit.retention_policy (
    tenant name NOT NULL,
    source_key text NOT NULL,
    retain_seconds integer NOT NULL CHECK (retain_seconds > 0),
    PRIMARY KEY(tenant,source_key),
    FOREIGN KEY(tenant,source_key) REFERENCES eaief_store.tenant_source(tenant,source_key)
);
CREATE TABLE eaief_audit.retention_scope (
    login name NOT NULL,
    tenant name NOT NULL,
    source_key text NOT NULL,
    PRIMARY KEY(login,tenant,source_key),
    FOREIGN KEY(tenant,source_key) REFERENCES eaief_audit.retention_policy(tenant,source_key)
);
ALTER TABLE eaief_audit.marker ALTER COLUMN body DROP NOT NULL,
    ADD COLUMN payload_expires_at timestamptz,
    ADD COLUMN payload_deleted_at timestamptz,
    ADD CHECK (body IS NOT NULL OR (payload_deleted_at IS NOT NULL AND payload_expires_at IS NOT NULL
                                    AND payload_deleted_at >= payload_expires_at));

CREATE FUNCTION eaief_audit.marker_deadline() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
BEGIN
    IF NEW.body IS NULL THEN RAISE EXCEPTION 'An audit marker requires a payload'; END IF;
    SELECT statement_timestamp()+p.retain_seconds*interval '1 second' INTO NEW.payload_expires_at
    FROM eaief_audit.retention_policy p WHERE p.tenant=NEW.tenant AND p.source_key=NEW.source_key;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION eaief_audit.marker_deadline() FROM PUBLIC;
CREATE TRIGGER set_marker_deadline BEFORE INSERT ON eaief_audit.marker
    FOR EACH ROW EXECUTE FUNCTION eaief_audit.marker_deadline();

-- Source code still reads its own immutable digest when a record is retried.
-- Only the projected function exposes payloads; restored older rows without a deadline stay restricted.
REVOKE SELECT ON eaief_audit.marker FROM eaief_store_client;
GRANT SELECT(tenant,event_id,source_key,digest) ON eaief_audit.marker TO eaief_store_client;

CREATE FUNCTION eaief_audit.read_marker(request_id text)
RETURNS TABLE(event_digest text,payload jsonb,expires_at timestamptz,deleted_at timestamptz,readable boolean)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT m.digest,
      CASE WHEN m.payload_expires_at>statement_timestamp() AND m.payload_deleted_at IS NULL THEN m.body END,
      m.payload_expires_at,m.payload_deleted_at,
      coalesce(m.payload_expires_at>statement_timestamp() AND m.payload_deleted_at IS NULL,false)
    FROM eaief_audit.marker m JOIN eaief_store.tenant_source s USING(tenant,source_key)
    WHERE m.tenant=session_user AND m.event_id=request_id AND s.active
$$;
REVOKE ALL ON FUNCTION eaief_audit.read_marker(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eaief_audit.read_marker(text) TO eaief_store_client;

-- Only an independently established creation time may be bound to a legacy row.
-- Existing deadlines are immutable, including after retries or policy changes.
CREATE FUNCTION eaief_audit.bind_marker_deadline(target_tenant name,target_source text,request_id text,expected_digest text,created timestamptz)
RETURNS timestamptz LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE cutoff timestamptz; actual timestamptz;
BEGIN
    IF created IS NULL OR NOT isfinite(created) OR created>statement_timestamp() THEN RAISE EXCEPTION 'Invalid origin time'; END IF;
    SELECT created+p.retain_seconds*interval '1 second' INTO cutoff
    FROM eaief_audit.retention_policy p JOIN eaief_audit.retention_scope r USING(tenant,source_key)
    WHERE r.login=session_user AND p.tenant=target_tenant AND p.source_key=target_source;
    IF cutoff IS NULL THEN RAISE EXCEPTION 'Unavailable retention binding' USING ERRCODE='42501'; END IF;
    UPDATE eaief_audit.marker m SET payload_expires_at=coalesce(m.payload_expires_at,cutoff)
    WHERE m.tenant=target_tenant AND m.source_key=target_source AND m.event_id=request_id AND m.digest=expected_digest
          AND (m.payload_expires_at IS NULL OR m.payload_expires_at=cutoff)
    RETURNING m.payload_expires_at INTO actual;
    IF actual IS NULL THEN RAISE EXCEPTION 'Unavailable or different retention binding'; END IF;
    RETURN actual;
END $$;
REVOKE ALL ON FUNCTION eaief_audit.bind_marker_deadline(name,text,text,text,timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eaief_audit.bind_marker_deadline(name,text,text,text,timestamptz) TO eaief_audit_retention;

CREATE FUNCTION eaief_audit.dispose_marker(target_tenant name,target_source text,request_id text,expected_digest text)
RETURNS TABLE(disposition text,event_digest text,expires_at timestamptz,deleted_at timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE event eaief_audit.marker%ROWTYPE;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM eaief_audit.retention_scope
                   WHERE login=session_user AND tenant=target_tenant AND source_key=target_source) THEN
        RAISE EXCEPTION 'Unavailable retention scope' USING ERRCODE='42501';
    END IF;
    SELECT m.* INTO event FROM eaief_audit.marker m WHERE m.tenant=target_tenant AND m.source_key=target_source
            AND m.event_id=request_id AND m.digest=expected_digest FOR UPDATE;
    IF NOT FOUND THEN RETURN; END IF;
    IF event.payload_deleted_at IS NOT NULL THEN disposition:='deleted';
    ELSIF event.payload_expires_at IS NULL THEN disposition:='unbound';
    ELSIF event.payload_expires_at>clock_timestamp() THEN disposition:='retained';
    ELSIF NOT EXISTS (SELECT 1 FROM eaief_audit.outbox o WHERE o.tenant=event.tenant AND o.event_id=event.event_id
                AND o.event_digest=event.digest AND o.state='acknowledged' AND o.receipt_signature IS NOT NULL) THEN
        disposition:='awaiting_receipt';
    ELSE
        UPDATE eaief_audit.marker SET body=NULL,payload_deleted_at=clock_timestamp()
            WHERE tenant=event.tenant AND event_id=event.event_id RETURNING payload_deleted_at INTO event.payload_deleted_at;
        disposition:='deleted';
    END IF;
    event_digest:=event.digest; expires_at:=event.payload_expires_at; deleted_at:=event.payload_deleted_at;
    RETURN NEXT;
END $$;
REVOKE ALL ON FUNCTION eaief_audit.dispose_marker(name,text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eaief_audit.dispose_marker(name,text,text,text) TO eaief_audit_retention;
-- END MARKER RETENTION MIGRATION
COMMIT;
