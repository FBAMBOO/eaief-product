-- Dedicated, non-owner role, mapped to explicit native sources by each provisioned owner.
CREATE ROLE eaief_source_registrar NOLOGIN NOBYPASSRLS;
CREATE SCHEMA eaief_source_workspace;
GRANT USAGE ON SCHEMA eaief_source_workspace, eaief_store TO eaief_source_registrar;
CREATE TABLE eaief_source_workspace.bindings(
    login name NOT NULL, tenant name NOT NULL, actor text NOT NULL, source_key text NOT NULL,
    auth_ref text NOT NULL, revision bigint NOT NULL DEFAULT 1,
    state text NOT NULL DEFAULT 'candidate' CHECK (state IN ('candidate','active','suspended','revoked')),
    cursor_value bigint, deleted bigint, PRIMARY KEY(tenant,source_key),
    FOREIGN KEY(tenant,source_key) REFERENCES eaief_store.tenant_source(tenant,source_key)
);
ALTER TABLE eaief_source_workspace.bindings ENABLE ROW LEVEL SECURITY;
ALTER TABLE eaief_source_workspace.bindings FORCE ROW LEVEL SECURITY;
CREATE POLICY own_binding ON eaief_source_workspace.bindings TO eaief_source_registrar
    USING (login=session_user) WITH CHECK (login=session_user);
GRANT SELECT,UPDATE(revision,state,cursor_value,deleted) ON eaief_source_workspace.bindings TO eaief_source_registrar;
CREATE POLICY registrar_scope ON eaief_store.tenant_source TO eaief_source_registrar USING (
    EXISTS(SELECT FROM eaief_source_workspace.bindings b WHERE b.login=session_user
      AND (b.tenant,b.source_key)=(tenant_source.tenant,tenant_source.source_key)));
GRANT SELECT,UPDATE(active) ON eaief_store.tenant_source TO eaief_source_registrar;
