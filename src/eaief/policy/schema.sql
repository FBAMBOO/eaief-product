CREATE TABLE pep_tenant_role (db_role name PRIMARY KEY, tenant text NOT NULL);
ALTER TABLE pep_tenant_role ENABLE ROW LEVEL SECURITY;
ALTER TABLE pep_tenant_role FORCE ROW LEVEL SECURITY;
CREATE POLICY read_own_mapping ON pep_tenant_role FOR SELECT USING (db_role = current_user);

CREATE TABLE pep_source (
    tenant text NOT NULL, id text NOT NULL, revision bigint NOT NULL,
    approved_value integer NOT NULL, protected_value text NOT NULL,
    PRIMARY KEY (tenant, id, revision)
);
CREATE TABLE pep_grant (
    tenant text NOT NULL, subject text NOT NULL, boundary text NOT NULL CHECK (boundary IN ('source','egress')),
    purpose text NOT NULL, resource text NOT NULL, revision bigint NOT NULL, policy_epoch bigint NOT NULL,
    source_epoch bigint NOT NULL, allowed_fields text[] NOT NULL, audience text NOT NULL,
    enabled boolean NOT NULL, expires_at timestamptz NOT NULL, lockpad integer,
    PRIMARY KEY (tenant,subject,boundary)
);
CREATE TABLE pep_intent (
    tenant text NOT NULL, delivery_id text NOT NULL, binding text NOT NULL, disposition text NOT NULL,
    PRIMARY KEY (tenant,delivery_id)
);
CREATE TABLE pep_audit (
    tenant text NOT NULL, delivery_id text NOT NULL, boundary text NOT NULL, binding text NOT NULL, allowed boolean NOT NULL,
    PRIMARY KEY (tenant,delivery_id,boundary), FOREIGN KEY (tenant,delivery_id) REFERENCES pep_intent
);
CREATE TABLE pep_read (
    tenant text NOT NULL, delivery_id text NOT NULL, PRIMARY KEY (tenant,delivery_id),
    FOREIGN KEY (tenant,delivery_id) REFERENCES pep_intent
);
DO $$
DECLARE scoped regclass;
BEGIN
    FOREACH scoped IN ARRAY ARRAY['pep_source'::regclass,'pep_grant'::regclass,'pep_intent'::regclass,'pep_audit'::regclass,'pep_read'::regclass]
    LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', scoped);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', scoped);
        EXECUTE format('CREATE POLICY own_tenant ON %s USING (tenant IN (SELECT tenant FROM pep_tenant_role WHERE db_role=current_user))', scoped);
    END LOOP;
END $$;
