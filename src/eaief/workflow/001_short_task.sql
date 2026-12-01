-- W03 short-path checkpoints. Every revision has one immutable audit marker and outbox intent.
BEGIN;
CREATE SCHEMA eaief_workflow;
REVOKE ALL ON SCHEMA eaief_workflow FROM PUBLIC;
GRANT USAGE ON SCHEMA eaief_workflow TO eaief_store_client;
CREATE TABLE eaief_workflow.permit (
    tenant name NOT NULL, task_id text NOT NULL, source_key text NOT NULL,
    revision bigint NOT NULL CHECK(revision > 0), payload jsonb NOT NULL,
    PRIMARY KEY(tenant,task_id,revision),
    FOREIGN KEY(tenant,source_key) REFERENCES eaief_store.tenant_source(tenant,source_key)
);
ALTER TABLE eaief_workflow.permit ENABLE ROW LEVEL SECURITY;
ALTER TABLE eaief_workflow.permit FORCE ROW LEVEL SECURITY;
CREATE POLICY read_permit ON eaief_workflow.permit FOR SELECT TO eaief_store_client
    USING(tenant=session_user AND EXISTS(SELECT 1 FROM eaief_store.tenant_source s
          WHERE s.tenant=session_user AND s.source_key=permit.source_key AND s.active));
GRANT SELECT ON eaief_workflow.permit TO eaief_store_client;
CREATE TABLE eaief_workflow.checkpoint (
    tenant name NOT NULL DEFAULT session_user,
    task_id text NOT NULL,
    revision bigint NOT NULL CHECK(revision > 0),
    command_id text NOT NULL,
    source_key text NOT NULL,
    request_sha256 text NOT NULL CHECK(request_sha256 ~ '^[0-9a-f]{64}$'),
    event_id text NOT NULL,
    state jsonb NOT NULL,
    PRIMARY KEY(tenant,task_id,revision),
    UNIQUE(tenant,command_id),
    FOREIGN KEY(tenant,event_id) REFERENCES eaief_audit.marker(tenant,event_id)
);
ALTER TABLE eaief_workflow.checkpoint ENABLE ROW LEVEL SECURITY;
ALTER TABLE eaief_workflow.checkpoint FORCE ROW LEVEL SECURITY;
CREATE POLICY own_checkpoint ON eaief_workflow.checkpoint TO eaief_store_client
    USING(tenant=session_user AND EXISTS(SELECT 1 FROM eaief_store.tenant_source s
          WHERE s.tenant=session_user AND s.source_key=checkpoint.source_key AND s.active));
GRANT SELECT ON eaief_workflow.checkpoint TO eaief_store_client;
GRANT INSERT(task_id,revision,command_id,source_key,request_sha256,event_id,state)
    ON eaief_workflow.checkpoint TO eaief_store_client;
CREATE FUNCTION eaief_workflow.receipt(marker_id text)
RETURNS TABLE(digest text, signature text)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT m.digest,o.receipt_signature FROM eaief_audit.marker m
    JOIN eaief_audit.outbox o USING(tenant,event_id)
    JOIN eaief_store.tenant_source s USING(tenant,source_key)
    WHERE m.tenant=session_user AND m.event_id=marker_id AND s.active
          AND m.digest=o.event_digest AND o.state='acknowledged'
$$;
REVOKE ALL ON FUNCTION eaief_workflow.receipt(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION eaief_workflow.receipt(text) TO eaief_store_client;
COMMIT;
