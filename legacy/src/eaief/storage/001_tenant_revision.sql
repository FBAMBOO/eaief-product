-- Apply once as the owner of a fresh, dedicated local database.
-- Provision trusted tenant logins separately. The shared client role cannot log in.
BEGIN;
CREATE ROLE eaief_store_client NOLOGIN NOSUPERUSER NOBYPASSRLS;
CREATE SCHEMA eaief_store;
REVOKE ALL ON SCHEMA eaief_store FROM PUBLIC;
GRANT USAGE ON SCHEMA eaief_store TO eaief_store_client;

CREATE TABLE eaief_store.tenant_source (
    tenant name NOT NULL,
    source_key text NOT NULL CHECK (length(source_key) > 0),
    active boolean NOT NULL,
    PRIMARY KEY (tenant, source_key)
);
CREATE TABLE eaief_store.item_revision (
    tenant name NOT NULL DEFAULT session_user,
    item_id text NOT NULL CHECK (length(item_id) > 0),
    revision bigint NOT NULL CHECK (revision > 0),
    source_key text NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (tenant, item_id, revision),
    FOREIGN KEY (tenant, source_key) REFERENCES eaief_store.tenant_source (tenant, source_key)
);
ALTER TABLE eaief_store.tenant_source ENABLE ROW LEVEL SECURITY;
ALTER TABLE eaief_store.tenant_source FORCE ROW LEVEL SECURITY;
CREATE POLICY active_source ON eaief_store.tenant_source FOR SELECT TO eaief_store_client
    USING (tenant = session_user AND active);
ALTER TABLE eaief_store.item_revision ENABLE ROW LEVEL SECURITY;
ALTER TABLE eaief_store.item_revision FORCE ROW LEVEL SECURITY;
CREATE POLICY own_authorized_source ON eaief_store.item_revision
    TO eaief_store_client
    USING (tenant = session_user AND EXISTS (
        SELECT 1 FROM eaief_store.tenant_source s WHERE s.tenant = item_revision.tenant
          AND s.source_key = item_revision.source_key AND s.active
    ));
GRANT SELECT ON eaief_store.tenant_source, eaief_store.item_revision TO eaief_store_client;
GRANT INSERT (item_id, revision, source_key, payload) ON eaief_store.item_revision TO eaief_store_client;
COMMIT;
