BEGIN;
CREATE SCHEMA eaief_catalog;
REVOKE ALL ON SCHEMA eaief_catalog FROM PUBLIC;
GRANT USAGE ON SCHEMA eaief_catalog TO eaief_store_client;
-- A separately administered source supplies records, attestations and current authority.
CREATE TABLE eaief_catalog.source_evidence(
    tenant name NOT NULL, source_key text NOT NULL, entity_id text NOT NULL,
    revision bigint NOT NULL CHECK(revision>0), source_digest char(64) NOT NULL,
    body jsonb NOT NULL, attested boolean NOT NULL, authorized boolean NOT NULL, locator text NOT NULL,
    PRIMARY KEY(tenant,source_key,entity_id,revision,source_digest),
    FOREIGN KEY(tenant,source_key) REFERENCES eaief_store.tenant_source(tenant,source_key)
);
CREATE TABLE eaief_catalog.captured(
    tenant name NOT NULL DEFAULT session_user, source_key text NOT NULL, entity_id text NOT NULL,
    ordinal bigint NOT NULL CHECK(ordinal>0), revision bigint NOT NULL CHECK(revision>0),
    source_digest char(64) NOT NULL, body jsonb NOT NULL, locator text NOT NULL,
    PRIMARY KEY(tenant,source_key,entity_id,ordinal),
    UNIQUE(tenant,source_key,entity_id,revision,source_digest),
    FOREIGN KEY(tenant,source_key) REFERENCES eaief_store.tenant_source(tenant,source_key)
);
ALTER TABLE eaief_catalog.source_evidence ENABLE ROW LEVEL SECURITY;
ALTER TABLE eaief_catalog.source_evidence FORCE ROW LEVEL SECURITY;
ALTER TABLE eaief_catalog.captured ENABLE ROW LEVEL SECURITY;
ALTER TABLE eaief_catalog.captured FORCE ROW LEVEL SECURITY;
CREATE POLICY active_source ON eaief_catalog.source_evidence FOR SELECT TO eaief_store_client
    USING(tenant=session_user AND EXISTS(SELECT FROM eaief_store.tenant_source s WHERE
           s.tenant=source_evidence.tenant AND s.source_key=source_evidence.source_key AND s.active));
CREATE POLICY source_catalog ON eaief_catalog.captured TO eaief_store_client
    USING(tenant=session_user AND EXISTS(SELECT FROM eaief_store.tenant_source s WHERE
           s.tenant=captured.tenant AND s.source_key=captured.source_key AND s.active));
GRANT SELECT ON eaief_catalog.source_evidence,eaief_catalog.captured TO eaief_store_client;
GRANT INSERT(source_key,entity_id,ordinal,revision,source_digest,body,locator) ON eaief_catalog.captured TO eaief_store_client;
COMMIT;
