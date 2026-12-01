CREATE SCHEMA IF NOT EXISTS eaief_exec;
CREATE TABLE IF NOT EXISTS eaief_exec.actors(
    token_hash text PRIMARY KEY, tenant text NOT NULL, principal text NOT NULL, enabled boolean NOT NULL,
    UNIQUE(tenant,principal)
);
CREATE TABLE IF NOT EXISTS eaief_exec.targets(
    tenant text NOT NULL, id text NOT NULL, value integer NOT NULL CHECK(value>=0),
    revision integer NOT NULL CHECK(revision>0), epoch integer NOT NULL CHECK(epoch>0), fence integer NOT NULL CHECK(fence>0),
    executor text NOT NULL, approver text NOT NULL, approval_key bytea NOT NULL, plan_sha256 text NOT NULL,
    enabled boolean NOT NULL, PRIMARY KEY(tenant,id), CHECK(executor<>approver)
);
CREATE TABLE IF NOT EXISTS eaief_exec.withdrawals(
    tenant text NOT NULL, id text NOT NULL, approval_sha256 text NOT NULL, PRIMARY KEY(tenant,id,approval_sha256)
);
CREATE TABLE IF NOT EXISTS eaief_exec.receipts(
    tenant text NOT NULL, intent text NOT NULL, id text NOT NULL, operation text NOT NULL, actor text NOT NULL,
    request_sha256 text NOT NULL, approval_sha256 text NOT NULL, before_value integer NOT NULL, after_value integer NOT NULL,
    revision integer NOT NULL, compensates text, PRIMARY KEY(tenant,intent), UNIQUE(tenant,compensates)
);
