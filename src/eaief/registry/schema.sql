CREATE TABLE IF NOT EXISTS session_binding(
 token_sha TEXT PRIMARY KEY, tenant TEXT NOT NULL, actor TEXT NOT NULL, role TEXT NOT NULL,
 environment TEXT NOT NULL CHECK(environment='SIM'), expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS resource_grant(
 tenant TEXT, actor TEXT, operation TEXT, resource TEXT, expires INTEGER NOT NULL,
 PRIMARY KEY(tenant,actor,operation,resource));
CREATE TABLE IF NOT EXISTS ref_record(
 tenant TEXT, kind TEXT, id TEXT, revision INTEGER, body BLOB NOT NULL, revoked INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(tenant,kind,id,revision));
CREATE TABLE IF NOT EXISTS ref_reader(
 tenant TEXT, actor TEXT, kind TEXT, id TEXT, revision INTEGER, expires INTEGER NOT NULL,
 PRIMARY KEY(tenant,actor,kind,id,revision));
CREATE TABLE IF NOT EXISTS type_revision(
 tenant TEXT, kind TEXT, version TEXT, revision INTEGER, status TEXT NOT NULL, body BLOB NOT NULL,
 PRIMARY KEY(tenant,kind,version,revision));
CREATE TABLE IF NOT EXISTS object_revision(
 tenant TEXT, id TEXT, revision INTEGER, body BLOB NOT NULL, PRIMARY KEY(tenant,id,revision));
CREATE TABLE IF NOT EXISTS object_head(
 tenant TEXT, id TEXT, revision INTEGER NOT NULL, PRIMARY KEY(tenant,id));
CREATE TABLE IF NOT EXISTS legacy_original(
 tenant TEXT, id TEXT, revision INTEGER, raw BLOB NOT NULL, PRIMARY KEY(tenant,id,revision));
CREATE TABLE IF NOT EXISTS information_revision(
 tenant TEXT, id TEXT, revision INTEGER, body BLOB NOT NULL, PRIMARY KEY(tenant,id,revision));
CREATE TABLE IF NOT EXISTS migration_event(
 tenant TEXT NOT NULL, actor TEXT NOT NULL, id TEXT NOT NULL, before_revision INTEGER NOT NULL,
 after_revision INTEGER NOT NULL, target_type TEXT NOT NULL, event TEXT NOT NULL, refs BLOB NOT NULL,
 before_sha TEXT NOT NULL, after_sha TEXT NOT NULL, timestamp INTEGER NOT NULL DEFAULT(unixepoch()));
